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

    async def test_listener_recovery(self):
        async def hello(reader, writer):
            writer.write(b"ready")
            writer.close()

        server = await asyncio.start_server(hello, engine.LOCAL, 0)
        port = server.sockets[0].getsockname()[1]
        real_start = asyncio.start_server
        attempts = 0
        ready = asyncio.Event()
        async def retry(*args):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise OSError("temporarily busy")
            new = await real_start(*args)
            ready.set()
            return new

        with patch.object(asyncio, "start_server", retry):
            task = asyncio.create_task(engine.keep_listening(server, hello, port, .02))
            try:
                server.close()
                await asyncio.wait_for(ready.wait(), 3)
                reader, writer = await asyncio.open_connection(engine.LOCAL, port)
                self.assertEqual(await asyncio.wait_for(reader.read(5), 2), b"ready")
                writer.close()
                await writer.wait_closed()
                self.assertEqual(attempts, 2)
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def test_provider_changes_and_unavailable(self):
        a,b=list(self.pool.links.values())[-2:]
        cell=dict(connected=True,transport="USB",carrier="Ooredoo")
        def label():
            raw=json.dumps({"links":{"cell":cell}})
            return json.loads(self.pool.overview(raw))["links"]["cell"]["carrier"]
        tt=engine.provider_label("AS327934 SOCIETE NATIONALE DES TELECOMMUNICATIONS (Tunisie Telecom)")
        self.assertEqual(tt,"Tunisie Telecom (TT)")
        self.assertEqual(engine.provider_label("AS123 Ooredoo Tunisie"),"Ooredoo")
        with patch.object(engine,"lookup_provider",side_effect=[tt,"Orange Tunisie","Ooredoo",TimeoutError()]):
            await a.detect()
            await b.detect()
            self.assertEqual(label(),"")
            cell["adapter"]=a.row["name"]
            self.assertEqual(label(),tt)
            await a.detect()
            self.assertEqual(label(),"Ooredoo")
            await a.detect()
            self.assertEqual(label(),"Ooredoo")
            self.assertEqual(b.carrier(),"Orange Tunisie")
        self.pool.update([])
        self.assertEqual(label(),"")
        self.pool.update(rows())
        self.assertEqual(label(),"Ooredoo")
        restored=list(self.pool.links.values())[-2]
        with patch.object(engine.time,"time",return_value=restored.seen+86400):
            self.assertEqual(label(),"")
        with patch.object(engine,"lookup_provider",return_value=tt):
            await restored.detect()
            self.assertEqual(label(),tt)
        self.pool.ledger.db.execute("DROP TABLE providers")
        with patch.object(engine,"lookup_provider",return_value="Orange Tunisie"):
            await restored.detect()
            self.assertEqual(label(),"Orange Tunisie")

    async def test_closed_socket_on_still_serving_server(self):
        from unittest.mock import Mock
        stale, replacement = Mock(), Mock()
        stale.is_serving.return_value = True
        stale.sockets = [Mock()]
        stale.sockets[0].fileno.return_value = -1
        with patch.object(asyncio, "start_server", new=AsyncMock(return_value=replacement)) as bind:
            with patch.object(asyncio, "sleep", new=AsyncMock(side_effect=[None, asyncio.CancelledError()])):
                with self.assertRaises(asyncio.CancelledError):
                    await engine.keep_listening(stale, self.pool.dashboard, engine.UI)
            bind.assert_awaited_once_with(self.pool.dashboard, engine.LOCAL, engine.UI)
            stale.close.assert_called_once()
            replacement.close.assert_called_once()

    async def test_today_only_limit(self):
        ledger=self.pool.ledger
        b=ledger.phone("special")
        b.set_limit(2000)
        day=engine.datetime.date.today()
        with ledger.db:
            ledger.db.execute("INSERT INTO today_caps VALUES(?,?,?)",(b.key,day.isoformat(),7000000000))
        restored=engine.Budget(ledger,b.key)
        restored.charge(5000000000)
        self.assertEqual(engine.Budget(ledger,b.key).refresh(),2000000000)
        with patch.object(engine.datetime,"date") as clock:
            clock.today.return_value=day+engine.datetime.timedelta(days=1)
            self.assertEqual(restored.status()["limit"],2000000000)
            self.assertEqual(restored.used,0)
        restored.set_limit(0)
        self.assertEqual(engine.Budget(ledger,b.key).refresh(),0)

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

    async def test_same_adapter_switches_between_phone_and_wifi(self):
        row=rows()[0]
        router=self.pool.router
        hotspot=dict(row,kind="Phone",profile="Redmi 13C")
        self.pool.update([hotspot])
        path=router.control(dict(Mode="system"))["Paths"][0]
        grant=dict(Mode="reserve",Need=512,Key=path["Key"],Epoch=path["Epoch"])
        self.assertEqual(router.control(grant)["Grant"],65536)
        self.pool.update([dict(row,profile="Home")])
        self.assertEqual(router.control(dict(Mode="system"))["Paths"][0]["Key"],"")
        self.assertIsNone(self.pool.status()["links"][0]["quota"])
        self.assertEqual(router.control(grant)["Grant"],0)
        self.pool.update([hotspot])
        self.assertEqual(self.pool.status()["links"][0]["quota"]["used"],65536)

    async def test_shared_gateway_selection(self):
        a,b=rows()[:2]
        a.update(gateway="10.0.0.1/mac1",linkMbps=400)
        b.update(gateway="10.0.0.1/mac1",linkMbps=200)
        self.pool.update([a,b])
        def paths():
            return self.pool.router.control(dict(Mode="system"))["Paths"]
        self.assertEqual([p["Group"] for p in paths()],[a["name"]]*2)
        first,second=self.pool.links.values()
        self.assertIs(self.pool.choose(set()),first)
        self.assertIs(self.pool.choose({first}),second)
        first.connect=AsyncMock(side_effect=OSError())
        second.connect=AsyncMock(return_value="ok")
        self.assertEqual(await self.pool.dial(["addr"]),(second,"ok"))
        self.pool.update([a,dict(b,linkMbps=440)])
        self.assertEqual(paths()[0]["Group"],a["name"])
        self.pool.update([a,dict(b,linkMbps=500)])
        self.assertEqual(paths()[0]["Group"],b["name"])
        for gw in (None,"10.0.0.1/mac2","10.0.0.2/mac1"):
            self.pool.update([a,dict(b,gateway=gw)])
            self.assertTrue(all(not p["Group"] for p in paths()))
            self.assertTrue(all(not x["role"] for x in self.pool.status()["links"]))
        self.pool.update([a,dict(b,kind="Phone",linkMbps=999)])
        self.assertEqual(paths()[0]["Group"],b["name"])
        self.assertTrue(paths()[1]["Key"])
        self.assertEqual(paths()[0]["Key"],paths()[1]["Key"])
        primary,other=self.pool.links.values()
        self.assertIs(primary.budget,other.budget)
        primary.budget.charge(1000000)
        for mode in ("system","app"):
            self.assertEqual([x["Remaining"] for x in self.pool.router.control(dict(Mode=mode))["Paths"]],[0,0])
        with self.assertRaises(ConnectionError):
            self.pool.choose(set())
        for survivor in (a,dict(a,gateway=None),a):
            self.pool.update([survivor])
            self.assertFalse(paths()[0]["Group"])
            self.assertEqual(paths()[0]["Remaining"],0)
            with self.assertRaises(ConnectionError):
                self.pool.choose(set())
        self.pool.update([dict(a,gateway="new/router")])
        self.assertEqual(paths()[0]["Key"],"")
        self.pool.update([a,dict(b,kind="Phone")])
        self.pool.update([dict(a,profile="new network")])
        self.assertEqual(paths()[0]["Key"],"")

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

    async def test_retry_changes_path_and_respects_limits(self):
        a,b,c,d = self.pool.links.values()
        for link in (a,b,c,d):
            link.connect = AsyncMock(return_value="connected")
        self.pool.update(rows()[:2])
        self.pool.router.child = True
        with patch.object(self.pool.router,"fresh",return_value=True):
            self.assertEqual(await self.pool.dial(["addr"],a.row["id"]),(b,"connected"))
            b.connect.side_effect = OSError()
            self.assertEqual(await self.pool.dial(["addr"],a.row["id"]),(a,"connected"))
        self.pool.update(rows()[:1]+rows()[2:])
        for link in list(self.pool.links.values())[1:]:
            link.budget.charge(1000000)
        self.assertIs(self.pool.choose(set(),a.row["id"]),a)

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

    def test_retry_worker_token(self):
        tokens = []
        class Conn(self.factory("timeout")):
            def set_tunnel(self,host,port,headers):
                tokens.append(headers.get("X-Merge-Worker"))
            def getresponse(self):
                if len(tokens)==2:
                    raise TimeoutError()
                r = super().getresponse()
                r.will_close = len(tokens)==3
                return r
        with patch("download.http.client.HTTPSConnection",side_effect=lambda *a,**kw:Conn()):
            download("https://example.org/file",self.path,1,1024)
        self.assertEqual(self.path.read_bytes(),self.data)
        self.assertEqual(tokens[:3],[None,tokens[1],tokens[1]])
        self.assertNotEqual(tokens[3],tokens[1])
        self.assertRegex(tokens[1],"^[a-f0-9]{32}$")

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
