import asyncio
import hashlib
import io
import json
import re
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"merge"))
import engine
from download import download


def rows():
    return [dict(id=str(i),name=f"path-{i}", index=0, ip=f"127.0.0.{i}", kind=kind, rx=0, tx=0, quality={})
            for i,kind in enumerate(("Wi-Fi","Wi-Fi","USB","USB"),2)]


class Network(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.pool = engine.Pool(engine.Ledger(":memory:", 1000000))
        self.addCleanup(self.pool.ledger.db.close)
        self.pool.update(rows())

    async def test_shared_allowance(self):
        router=self.pool.router
        paths=router.control(dict(Mode="waiting"))["Paths"]
        a,b=list(self.pool.links.values())[-2:]
        r=paths[-2]
        request=dict(Mode="reserve",Need=1,Key=r["Key"],Epoch=r["Epoch"])
        self.assertEqual(router.control(request)["Grant"],65536)
        a.budget.charge(930000)
        self.assertEqual(router.control(request)["Grant"],4464)
        self.assertEqual(router.control(request)["Grant"],0)
        self.assertEqual(b.budget.refresh(),1000000)
        a.budget.set_limit(None)
        self.assertEqual(router.control(request)["Grant"],0)
        request["Epoch"]=router.control(dict(Mode="app"))["Paths"][-2]["Epoch"]
        self.assertEqual(router.control(request)["Grant"],65536)

    async def test_router_recovery(self):
        router=self.pool.router
        stat=dict(Name="path-2",IP="127.0.0.2",Active=1,BytesIn=20,BytesOut=3,State="up")
        data=dict(Mode="system",Stats=[stat],Session="one")
        router.control(data)
        self.assertEqual(self.pool.status()["links"][0]["state"],"In use")
        router.control(dict(Mode="waiting"))
        router.control(data)
        self.assertEqual(self.pool.total,[20,3])
        router.control(dict(data,Session="two"))
        self.assertEqual(self.pool.total,[40,6])
        router.control(dict(data,Stats=[]))
        self.assertEqual(self.pool.status()["links"][0]["active"],0)

    async def test_four_concurrent_tunnels(self):
        peers = set()
        ready = asyncio.Event()

        async def echo(r,w):
            peers.add(w.get_extra_info("peername")[0])
            if len(peers)==4:
                ready.set()
            try:
                await ready.wait()
                w.write(await r.readexactly(4096))
                await w.drain()
            finally:
                w.close()

        async def client(i):
            r,w = await asyncio.open_connection("127.0.0.1", port)
            try:
                w.write(b"CONNECT example.org:443 HTTP/1.1\r\nHost: example.org\r\n\r\n")
                self.assertIn(b"200", await r.readuntil(b"\r\n\r\n"))
                data = bytes([i])*4096
                w.write(data)
                self.assertEqual(await r.readexactly(len(data)),data)
            finally:
                w.close()
                await w.wait_closed()

        async with (await asyncio.start_server(echo,"127.0.0.1",0) as dest,
                    await asyncio.start_server(self.pool.proxy,"127.0.0.1",0) as proxy):
            port = proxy.sockets[0].getsockname()[1]
            with patch("engine.resolve",AsyncMock(return_value=[dest.sockets[0].getsockname()])):
                await asyncio.wait_for(asyncio.gather(*(client(i) for i in range(4))),8)
        self.assertEqual(peers,{x["ip"] for x in rows()})
        self.assertEqual(self.pool.total,[16384,16384])
        self.assertEqual([x.used for x in self.pool.ledger.phones.values()],[8192,8192])
        self.assertTrue(all(x.down==4096 and x.up==4096 for x in self.pool.links.values()))

    async def test_drop_rejoin(self):
        old = list(self.pool.links.values())
        self.pool.update(rows()[1:])
        self.assertNotIn(old[0],self.pool.links.values())
        self.pool.update(rows())
        self.assertNotIn(old[0],self.pool.links.values())
        self.assertIn(old[1],self.pool.links.values())
        self.pool.update([])
        with self.assertRaises(OSError):
            self.pool.choose(set())

    async def test_dial_retry(self):
        a,b,*_ = self.pool.links.values()
        a.connect = AsyncMock(side_effect=OSError())
        b.connect = AsyncMock(return_value="ok")
        self.assertEqual(await self.pool.dial(["addr"]),(b,"ok"))
        self.assertGreater(a.until,0)
        for x in self.pool.links.values():
            x.until=a.until
        self.assertIn(self.pool.choose(set()),self.pool.links.values())
        self.assertEqual(a.active,0)

    async def test_private(self):
        for host in ("127.0.0.1","10.1.2.3","169.254.169.254","224.1.2.3"):
            with self.assertRaises(ValueError):
                await engine.resolve(host)

    async def test_cap(self):
        for b in self.pool.ledger.phones.values():
            b.charge(999999)
            with self.assertRaises(OSError):
                b.charge(2)
            self.assertEqual(b.refresh(),0)
        for _ in range(20):
            self.assertFalse(self.pool.choose(set()).mobile)

    async def test_quota_api(self):
        a,b=list(self.pool.links.values())[-2:]
        async def change(mb,origin="http://127.0.0.1:48178"):
            r,w=await asyncio.open_connection("127.0.0.1",port)
            body=json.dumps(dict(key=a.budget.key,mb=mb)).encode()
            w.write((f"POST /api/quota HTTP/1.1\r\nHost: 127.0.0.1:48178\r\nOrigin: {origin}\r\n"
                     f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n").encode()+body)
            reply=await r.read()
            w.close()
            await w.wait_closed()
            return int(reply.split()[1])
        async with await asyncio.start_server(self.pool.dashboard,"127.0.0.1",0) as server:
            port=server.sockets[0].getsockname()[1]
            self.assertEqual(await change(0,"https://example.org"),400)
            self.assertEqual(await change(-1),400)
            self.assertEqual(await change(True),400)
            self.assertEqual(await change(0),200)
            self.assertFalse(self.pool.eligible(a))
            self.assertTrue(self.pool.eligible(b))
            self.assertEqual(await change(None),200)
            a.budget.charge(10000000)
            self.assertIsNone(a.budget.refresh())
            self.assertEqual(await change(12,engine.PRIMARY),200)
            self.pool.update([])
            self.pool.update(rows())
            self.assertEqual(self.pool.status()["links"][-2]["quota"]["remaining"],2000000)
            self.assertEqual(b.budget.refresh(),1000000)

    async def test_combined_page(self):
        async def get(path, origin=engine.PRIMARY, method="GET"):
            r,w=await asyncio.open_connection("127.0.0.1",port)
            w.write((f"{method} {path} HTTP/1.1\r\nHost: 127.0.0.1:48178\r\n"
                     f"Origin: {origin}\r\n\r\n").encode())
            reply=await r.read()
            w.close()
            await w.wait_closed()
            return reply
        async with await asyncio.start_server(self.pool.dashboard,"127.0.0.1",0) as server:
            port=server.sockets[0].getsockname()[1]
            with patch("engine.service_request",return_value=b'<div id="merge-panel">'):
                self.assertIn(b"Location: http://127.0.0.1:48177/",await get("/"))
            with patch("engine.service_request",side_effect=ConnectionError()):
                self.assertIn(b"view.js",await get("/"))
            allow=b"Access-Control-Allow-Origin: http://127.0.0.1:48177"
            self.assertIn(allow,await get("/api/status"))
            self.assertIn(allow,await get("/api/quota",method="OPTIONS"))
            self.assertNotIn(b"Access-Control-Allow-Origin",await get("/api/status","https://example.org"))
            self.assertIn(b"400 Bad Request",await get("/test/USB",method="POST"))


class FileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"out"
        self.data = bytes(range(253))*103

    def test_restart(self):
        key=hashlib.sha256(b"5").hexdigest()
        b = engine.Ledger(self.path,1000000).phone(key)
        b.charge(10)
        b.set_limit(None)
        b.db.close()
        b = engine.Ledger(self.path,1000000).phone(key)
        self.assertIsNone(b.limit)
        self.assertGreaterEqual(b.used,10)
        b.set_limit(0)
        b.db.close()
        ledger=engine.Ledger(self.path,5)
        pool=engine.Pool(ledger)
        pool.update(rows())
        s=pool.status()
        self.assertEqual(s["links"][-1]["quota"]["remaining"],0)
        self.assertGreaterEqual(s["links"][-1]["quota"]["used"],10)
        self.assertEqual(s["links"][-1]["state"],"Limit reached")
        ledger.db.close()

    def factory(self, fault=None):
        data = self.data
        barrier = threading.Barrier(4,timeout=5)
        class Response(io.BytesIO):
            def getheader(self,k,default=None):
                return self.headers.get(k,default)

        class Connection:
            first=True

            def request(self,method,url,headers):
                self.range = headers.get("Range")

            def close(self):
                pass

            def getresponse(self):
                if self.range is None:
                    r=Response()
                    r.status=200
                    r.headers={"Content-Length":str(len(data)),"ETag":'"v1"'}
                    return r
                if self.first and not fault:
                    self.first=False
                    barrier.wait()
                a,b=map(int,re.findall(r"\d+",self.range))
                r=Response(data[a:b+1])
                r.status=200 if fault=="ignored" else 206
                r.headers={"Content-Range":f"bytes {a}-{b}/{len(data)}",
                           "ETag":'"v2"' if fault=="changed" else '"v1"'}
                return r
        return Connection

    def test_parallel_hash(self):
        digest=hashlib.sha256(self.data).hexdigest()
        self.assertEqual(download("https://example.org/file",self.path,4,1024,digest,self.factory()),digest)
        self.assertEqual(self.path.read_bytes(),self.data)
        with self.assertRaises(FileExistsError):
            download("https://example.org/file",self.path)

    def test_refuse(self):
        for fault in ["ignored","changed","bad hash"]:
            with self.assertRaises(ValueError):
                download("https://example.org/file",self.path,4,1024,"0"*64,self.factory(fault))
            self.assertEqual(list(self.path.parent.iterdir()),[])

    def test_preflight(self):
        with self.assertRaises(ValueError):
            download("https://example.org/file",self.path,sha256="bad")
        cancel=threading.Event()
        cancel.set()
        with self.assertRaises(InterruptedError):
            download("https://example.org/file",self.path,cancel=cancel)
        self.assertFalse(self.path.exists())


if __name__=="__main__":
    unittest.main()
