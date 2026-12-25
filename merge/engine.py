"""Local HTTPS CONNECT scheduler. Python 3.11+, no third-party packages."""
import asyncio as aio
import contextlib
from collections import OrderedDict
import re
import datetime
import hashlib
import hmac
import http.client
import ipaddress
import json
import os
import ssl
from pathlib import Path
import socket
import sqlite3
from router import Router
import struct
import sys
import time
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
KEY_FILE = HERE.parent/"controller.key"
ENGINE_KEY = KEY_FILE.read_bytes() if KEY_FILE.exists() else b""
LOCAL = "127.0.0.1"
PROXY, UI = 48179, 48178
CHUNK = 32768
PRIMARY = "http://127.0.0.1:48177"
ORIGINS = (PRIMARY, "http://localhost:48177")


def service_request(path, test=False):
    """Call only fixed local service endpoints. No redirects, cookies or OS proxy."""
    client = http.client.HTTPConnection(LOCAL,48177,timeout=48 if test else 3)
    try:
        if test:
            client.request("POST",path,headers={"X-Network-Test":"manual","Origin":PRIMARY})
        else:
            client.request("GET",path)
        response = client.getresponse()
        if response.status != 200:
            raise ValueError()
        return response.read(524288)
    finally:
        client.close()


def dashboard_mode():
    try:
        body = service_request("/")
        if b'id="merge-panel"' in body:
            return "redirect"
        if b'id="cell-probe"' in body and (HERE/"overview.html").exists():
            return "overview"
    except (OSError, ValueError, http.client.HTTPException):
        pass
    return "standalone"


class Ledger:
    def __init__(self, path, default):
        self.db = sqlite3.connect(path)
        self.db.execute("CREATE TABLE IF NOT EXISTS quotas(phone TEXT PRIMARY KEY, cap INTEGER)")
        self.db.execute("CREATE TABLE IF NOT EXISTS today_caps(phone TEXT PRIMARY KEY, day TEXT, cap INTEGER)")
        self.db.execute("CREATE TABLE IF NOT EXISTS days(phone TEXT, day TEXT, n INTEGER, PRIMARY KEY(phone,day))")
        with contextlib.suppress(sqlite3.Error):
            self.db.execute("CREATE TABLE IF NOT EXISTS providers(phone TEXT PRIMARY KEY, name TEXT, seen INTEGER)")
        self.default = default
        self.phones = {}

    def phone(self, key):
        if key not in self.phones:
            self.phones[key] = Budget(self, key)
        return self.phones[key]


class Budget:
    """Reserve blocks before use. A crash can overcount but cannot erase spending."""
    def __init__(self, ledger, key):
        self.db = ledger.db
        self.key = key
        row = self.db.execute("SELECT cap FROM quotas WHERE phone=?", (key,)).fetchone()
        self.daily = row[0] if row else ledger.default
        self.day = None
        self.refresh()

    def refresh(self):
        day = datetime.date.today().isoformat()
        if self.day != day:
            override = self.db.execute("SELECT cap FROM today_caps WHERE phone=? AND day=?", (self.key,day)).fetchone()
            self.limit = override[0] if override else self.daily
            row = self.db.execute("SELECT n FROM days WHERE phone=? AND day=?", (self.key,day)).fetchone()
            self.reserved = row[0] if row else 0
            self.used = self.reserved
            self.day = day
        return None if self.limit is None else max(0, self.limit - self.used)

    def set_limit(self, mb):
        if mb is not None and (type(mb) is not int or not 0 <= mb <= 1000000):
            raise ValueError("Invalid quota")
        cap = None if mb is None else mb*1000000
        with self.db:
            self.db.execute("DELETE FROM today_caps WHERE phone=?", (self.key,))
            self.db.execute("INSERT OR REPLACE INTO quotas VALUES(?,?)", (self.key,cap))
        self.daily = self.limit = cap

    def status(self):
        return dict(key=self.key, remaining=self.refresh(), limit=self.limit, used=self.used, daily=self.daily)

    def charge(self, n):
        left = self.refresh()
        if left is not None and left < n:
            if left > 0:
                self.charge(left)
            raise ConnectionError("Mobile allowance reached")
        if self.used + n > self.reserved:
            reserve = self.used + max(n, 262144)
            if self.limit is not None:
                reserve = min(self.limit, reserve)
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO days VALUES(?,?,?)", (self.key,self.day,reserve))
            self.reserved = reserve
        self.used += n


def provider_label(org):
    asn, _, name = org.strip().partition(" ")
    if not asn.startswith("AS") or not asn[2:].isdigit() or not name.isprintable():
        return ""
    for fragment, label in (("tunisie telecom", "Tunisie Telecom (TT)"),
                            ("ooredoo", "Ooredoo"), ("tunisiana", "Ooredoo"),
                            ("orange tunisie", "Orange Tunisie"), ("orange tunisia", "Orange Tunisie")):
        if fragment in name.casefold():
            return label
    return name.strip()[:60]


def lookup_provider(row):
    """Query the tether's public network owner without using the default route."""
    host = "ipinfo.io"
    addr = socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)[0][4]
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(12 if row["kind"] == "Bluetooth" else 6)
        sock.setsockopt(socket.IPPROTO_IP, 31, struct.pack("!I", row["index"]))
        sock.bind((row["ip"], 0))
        sock.connect(addr)
        with ssl.create_default_context().wrap_socket(sock, server_hostname=host) as tls:
            tls.sendall(b"GET /org HTTP/1.1\r\nHost: ipinfo.io\r\nConnection: close\r\n\r\n")
            with http.client.HTTPResponse(tls) as response:
                response.begin()
                if response.status != 200:
                    return ""
                return provider_label(response.read(512).decode("utf-8"))


class Link:
    def __init__(self, row):
        self.row = row
        self.budget = None
        self.active = self.down = self.up = 0
        self.until = self.credit = 0
        self.rate = None
        self.physical = [None, None]
        self.speed = [0, 0]
        self.last = [0, 0]
        self.at = time.monotonic()
        self.provider = ""
        self.last_provider = ""
        self.seen = 0
        self.detached = False
        self.check_after = 0
        self.checking = False

    def carrier(self):
        if self.provider and time.monotonic() < self.check_after + 20:
            return self.provider
        if self.last_provider and 0 <= time.time() - self.seen < 86400:
            return self.last_provider
        return ""

    def restore_provider(self):
        with contextlib.suppress(sqlite3.Error):
            saved = self.budget.db.execute("SELECT name, seen FROM providers WHERE phone=?",
                                           (self.budget.key,)).fetchone()
            if saved and isinstance(saved[0], str) and isinstance(saved[1], int):
                self.last_provider, self.seen = saved

    async def detect(self):
        try:
            try:
                name = await aio.wait_for(aio.to_thread(lookup_provider, self.row), 30)
            except (OSError, ValueError, http.client.HTTPException):
                name = ""
            self.provider = name
            self.check_after = time.monotonic() + (120 if name else 45)
            if name and self.budget and not self.detached:
                self.last_provider, self.seen = name, int(time.time())
                with contextlib.suppress(sqlite3.Error), self.budget.db as db:
                    db.execute("INSERT OR REPLACE INTO providers VALUES(?,?,?)",
                               (self.budget.key, name, self.seen))
        finally:
            self.checking = False

    @property
    def mobile(self):
        return self.row["kind"] != "Wi-Fi"

    def update(self, row, now):
        elapsed = now - self.at
        self.physical = [round((row[k]-self.row[k])*8e-6/elapsed, 3)
                         if elapsed > 0 and row[k] >= self.row[k] else None for k in ("rx","tx")]
        self.row, self.at = row, now

    def tick(self, elapsed):
        self.speed = [(n-old)*8e-6/elapsed for n, old in zip((self.down, self.up), self.last)]
        self.last = [self.down, self.up]
        if self.speed[0] > .1:
            self.rate = self.speed[0] if self.rate is None else .75*self.rate + .25*self.speed[0]

    def weight(self):
        return min(4, max(1, (self.rate or 2)**.5)) / (1+self.active)

    async def connect(self, addr):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.setblocking(False)
            if sys.platform == 'win32' and self.row['index']:
                # IP_UNICAST_IF takes a network-order interface index on Windows.
                sock.setsockopt(socket.IPPROTO_IP, 31, struct.pack("!I", self.row["index"]))
            sock.bind((self.row["ip"], 0))
            await aio.get_running_loop().sock_connect(sock, addr)
            return await aio.open_connection(sock=sock)
        except BaseException:
            sock.close()
            raise


class Pool:
    def __init__(self, ledger):
        self.links = {}
        self.ledger = ledger
        self.history = []
        self.view_until = 0
        self.total = [0, 0]
        self.ready = aio.Event()
        self.router = Router(self)
        self.tunnels = OrderedDict()
        self.preferred = {}
        self.associations = {}

    def update(self, rows):
        links = {}
        # If two radios reach the same phone, both must debit one budget,
        # even when just one adapter was configured for hotspot detection.
        rows = list(rows)
        owners = {}
        associations = {}
        def identity(row):
            return (row["id"],row["index"],row["ip"],row.get("profile"),row.get("gatewayIP"))
        for row in rows:
            gateway = row.get("gateway")
            old, inherited = self.associations.get(identity(row),(None,None))
            # Keep a shared cap if the other radio disappears. A neighbor
            # cache miss alone is not proof of a change of network.
            if inherited and gateway and gateway!=old:
                inherited = None
            if inherited:
                associations[identity(row)] = (old,inherited)
            candidates = [row["id"]] if row["kind"]=="Phone" else []
            if inherited:
                candidates.append(inherited)
            if not gateway:
                continue
            for candidate in candidates:
                budget = self.ledger.phone(hashlib.sha256(candidate.encode()).hexdigest())
                left = budget.refresh()
                rank = (left is None, left or 0, candidate)
                if gateway not in owners or rank < owners[gateway]:
                    owners[gateway] = rank
        for row in rows:
            owner = row["id"]
            gateway = row.get("gateway")
            if gateway in owners:
                owner = owners[gateway][2]
                associations[identity(row)] = (gateway,owner)
            if identity(row) in associations:
                owner = associations[identity(row)][1]
                row = dict(row,kind="Phone")
            key = owner, row['id'], row['index'], row['ip'], row['name'], row['kind'], row.get('profile')
            link = self.links.get(key)
            if link:
                link.update(row, time.monotonic())
            else:
                link = Link(row)
                if link.mobile:
                    link.budget = self.ledger.phone(hashlib.sha256(owner.encode()).hexdigest())
                    link.restore_provider()
            links[key] = link
        for key in self.links.keys() - links.keys():
            self.links[key].detached = True
        self.links = links
        self.associations = associations
        # A short-lived preference prevents rate negotiation jitter from
        # flipping the selected radio. Missing evidence always ungroups.
        preferred = {}
        groups = {}
        for link in links.values():
            gateway = link.row.get("gateway")
            if gateway:
                groups.setdefault(gateway, []).append(link)
        for gateway, group in groups.items():
            if len(group)<2:
                continue
            previous = self.preferred.get(gateway)
            def score(link):
                rate = max(1, link.row.get("linkMbps",0))
                return (not link.mobile, rate*(1.2 if link is previous else 1), -link.row["index"])
            preferred[gateway] = max(group, key=score)
        self.preferred = preferred
        self.ready.set()

    def group(self, link):
        primary = self.preferred.get(link.row.get("gateway"))
        return primary.row["name"] if primary else ""

    def role(self, link):
        group = self.group(link)
        if not group:
            return ""
        return "Preferred" if group==link.row["name"] else "Backup"

    def distinct(self, candidates):
        winners = {}
        for link in candidates:
            key = self.group(link) or link.row["name"]
            if key not in winners or link.row["name"]==key:
                winners[key] = link
        return list(winners.values())

    def eligible(self, link):
        return not link.mobile or link.budget.refresh() != 0

    def choose(self, tried, avoid=None):
        candidates = [x for x in self.links.values() if x not in tried and self.eligible(x)]
        if not candidates:
            raise ConnectionError("No usable path")
        candidates = [x for x in candidates if x.until <= time.monotonic()] or candidates
        candidates = self.distinct(candidates)
        alternatives = [x for x in candidates if x.row["id"] != avoid]
        candidates = alternatives or candidates
        for x in candidates:
            x.credit += x.weight()
        chosen = max(candidates, key=lambda x: x.credit)
        chosen.credit -= sum(x.weight() for x in candidates)
        return chosen

    async def dial(self, addresses, avoid=None):
        if avoid is None and self.router.child and self.router.fresh("app"):
            return await self.router.dial(addresses)
        tried = set()
        while True:
            link = self.choose(tried, avoid)
            tried.add(link)
            link.active += 1
            try:
                for addr in addresses[:2]:
                    try:
                        streams = await aio.wait_for(link.connect(addr), 5)
                        link.until = 0
                        return link, streams
                    except OSError:
                        continue
                link.until = time.monotonic() + 8
            except BaseException:
                link.active -= 1
                raise
            link.active -= 1

    async def pump(self, reader, writer, link, direction):
        while data := await aio.wait_for(reader.read(CHUNK), 300):
            if link not in self.links.values():
                raise ConnectionError("Adapter removed")
            if link.mobile:
                link.budget.charge(len(data))
            writer.write(data)
            await aio.wait_for(writer.drain(), 30)
            if direction == 0:
                link.down += len(data)
            else:
                link.up += len(data)
            self.total[direction] += len(data)
        if writer.can_write_eof():
            writer.write_eof()

    async def proxy(self, reader, writer):
        link = remote = None
        try:
            method, target, headers = await request(reader)
            host = urlsplit("//"+target)
            if (method != "CONNECT" or host.port != 443 or not host.hostname or
                    host.username is not None or host.path or host.query or host.fragment):
                raise ValueError()
            addresses = await resolve(host.hostname)
            # A worker reuses this opaque local CONNECT token on a broken range.
            # The proxy never inspects or replays application data.
            token = headers.get("x-merge-worker", "")
            if not re.fullmatch("[0-9a-f]{32}", token):
                token = None
            link, (upstream, remote) = await self.dial(addresses, self.tunnels.get(token))
            if token:
                self.tunnels[token] = link.row["id"]
                self.tunnels.move_to_end(token)
                if len(self.tunnels) > 512:
                    self.tunnels.popitem(last=False)
            writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            async with aio.TaskGroup() as tasks:
                sending = tasks.create_task(self.pump(reader, remote, link, 1))
                await self.pump(upstream, writer, link, 0)
                sending.cancel()
        except (ValueError, OSError, aio.IncompleteReadError, aio.LimitOverrunError, ExceptionGroup):
            if not remote:
                writer.write(b"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n")
        finally:
            if link:
                link.active -= 1
            if remote:
                remote.close()
            writer.close()

    async def tick(self):
        prev = time.monotonic()
        last = self.total.copy()
        while True:
            await aio.sleep(1)
            now = time.monotonic()
            for x in self.links.values():
                x.tick(now-prev)
            self.history.append([round((a-b)*8e-6/(now-prev), 4) for a,b in zip(self.total,last)])
            self.history = self.history[-90:]
            prev, last = now, self.total.copy()

    async def providers(self):
        async with aio.TaskGroup() as group:
            while True:
                now = time.monotonic()
                if now < self.view_until:
                    for x in self.links.values():
                        if x.mobile and not x.checking and now >= x.check_after and self.eligible(x):
                            x.checking = True
                            group.create_task(x.detect())
                await aio.sleep(2)

    def overview(self, raw):
        data = json.loads(raw)
        cell = data["links"]["cell"]
        matches = [x for x in self.links.values() if x.mobile and
                   (x.row["name"] == cell["adapter"] if cell.get("adapter")
                    else x.row["kind"] == cell.get("transport"))]
        cell["carrier"] = matches[0].carrier() if cell.get("connected") and len(matches)==1 else ""
        return json.dumps(data).encode()

    def status(self):
        mode=self.router.mode
        return dict(ready=self.ready.is_set(), history=self.history, total=self.total, engine=mode,
                    links=[dict(name=x.row['name'], kind=x.row['kind'], quality=x.row['quality'],
                                role=self.role(x), linkMbps=x.row.get("linkMbps",0),
                                carrier=x.carrier(), health=self.router.health.get((mode,x.row["name"])),
                                active=x.active+(getattr(x,"tun_active",0) if mode=="system" else 0),
                                down=x.down, up=x.up, speed=x.speed,
                                quota=x.budget.status() if x.mobile else None,
                                physical=x.physical, state="Limit reached" if not self.eligible(x)
                                else "Retrying" if x.until > time.monotonic() else "In use" if x.active or
                                (mode=="system" and getattr(x,"tun_active",0)) else "Ready")
                           for x in self.links.values()])

    async def dashboard(self, reader, writer):
        try:
            method, path, headers = await request(reader)
            if headers.get("host") != f"{LOCAL}:{UI}":
                return
            origin = headers.get("origin")
            cors = ""
            if origin in ORIGINS and path in ("/api/status","/api/quota"):
                cors = f"Access-Control-Allow-Origin: {origin}\r\nVary: Origin\r\n"
                if method == "OPTIONS":
                    writer.write(("HTTP/1.1 204 No Content\r\n"+cors+
                                  "Access-Control-Allow-Methods: GET, POST\r\nAccess-Control-Allow-Headers: Content-Type\r\n"
                                  "Connection: close\r\n\r\n").encode())
                    await writer.drain()
                    return
            if method=="POST" and path=="/api/engine":
                if origin or headers.get("x-merge-engine")!="1" or "transfer-encoding" in headers:
                    raise ValueError()
                length=int(headers.get("content-length",0))
                if not 0<length<=262144:
                    raise ValueError()
                raw=await aio.wait_for(reader.readexactly(length),2)
                data=json.loads(raw)
                if not isinstance(data,dict):
                    raise ValueError()
                if data.get("Mode")!="app":
                    if not ENGINE_KEY or not hmac.compare_digest(headers.get("x-signature",""),hmac.digest(ENGINE_KEY,raw,"sha256").hex()):
                        raise ValueError()
                body,mime=json.dumps(self.router.control(data)).encode(),"application/json"
                if data.get("Mode")!="app":
                    cors="X-Signature: "+hmac.digest(ENGINE_KEY,raw+body,"sha256").hex()+"\r\n"
            elif method == "POST" and path == "/api/quota":
                if (origin not in (*ORIGINS, f"http://{LOCAL}:{UI}") or
                        headers.get("content-type") != "application/json" or "transfer-encoding" in headers):
                    raise ValueError()
                length = int(headers.get("content-length","0"))
                if not 1 <= length <= 256:
                    raise ValueError()
                data = json.loads(await aio.wait_for(reader.readexactly(length),3))
                if not isinstance(data,dict) or set(data) != {"key","mb"} or not isinstance(data["key"],str):
                    raise ValueError()
                budget = self.ledger.phones.get(data["key"])
                if not budget:
                    raise ValueError()
                budget.set_limit(data["mb"])
                body, mime = json.dumps(budget.status()).encode(), "application/json"
            elif method == "POST" and path in ("/test/wifi","/test/USB","/test/Bluetooth","/test/Hotspot","/test/Wi-Fi"):
                if origin != f"http://{LOCAL}:{UI}" or headers.get("x-network-test") != "manual":
                    raise ValueError()
                body = await aio.to_thread(service_request,path,True)
                mime = "application/json"
            elif method != "GET":
                raise ValueError()
            elif path == "/api/overview":
                self.view_until = time.monotonic()+10
                body = self.overview(await aio.to_thread(service_request,"/api/status"))
                mime = "application/json"
            elif path == "/api/status":
                self.view_until = time.monotonic()+10
                body, mime = json.dumps(self.status()).encode(), "application/json"
            elif path == "/":
                mode = await aio.to_thread(dashboard_mode)
                if mode == "redirect":
                    writer.write((f"HTTP/1.1 302 Found\r\nLocation: {PRIMARY}/\r\nCache-Control: no-store\r\n"
                                  "Connection: close\r\nContent-Length: 0\r\n\r\n").encode())
                    await writer.drain()
                    return
                if mode == "overview":
                    body = (HERE/"overview.html").read_bytes().replace(b'"/style.css"',b'"/overview.css"')
                else:
                    body = (HERE/"index.html").read_bytes()
                mime = "text/html"
            elif path == "/favicon.svg":
                icon = HERE/"favicon.svg"
                if not icon.is_file():
                    icon = HERE.parent/"src"/"network-dashboard"/"favicon.svg"
                body, mime = icon.read_bytes(), "image/svg+xml"
            elif path in ("/app.js", "/overview.css", "/view.js", "/style.css"):
                name, mime = {"/app.js": ("app.js","text/javascript"), "/overview.css": ("overview.css","text/css"),
                              "/view.js": ("view.js","text/javascript"),
                              "/style.css": ("style.css","text/css")}[path]
                body = (HERE/name).read_bytes()
            else:
                writer.write(b"HTTP/1.1 404 Not Found\r\nConnection: close\r\n\r\n")
                return
            writer.write((f"HTTP/1.1 200 OK\r\n{cors}Content-Type: {mime}; charset=utf-8\r\n"
                          "Content-Security-Policy: default-src 'self'; frame-ancestors 'none'\r\n"
                          f"Cache-Control: no-store\r\nConnection: close\r\nContent-Length: {len(body)}\r\n\r\n").encode()+body)
            await writer.drain()
        except (OSError, ValueError, TypeError, AttributeError, KeyError, aio.IncompleteReadError, aio.LimitOverrunError, sqlite3.Error, http.client.HTTPException):
            writer.write(b"HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n")
        finally:
            writer.close()


async def request(reader):
    raw = await aio.wait_for(reader.readuntil(b"\r\n\r\n"), 8)
    first, *headers = raw.decode("latin1").split("\r\n")
    method, path, version = first.split()
    fields = {}
    for line in headers:
        if not line:
            continue
        name, sep, value = line.partition(":")
        name = name.lower()
        if not sep or name in ("host","origin","content-length","content-type") and name in fields:
            raise ValueError()
        fields[name] = value.strip()
    return method, path, fields


async def resolve(host):
    addresses = await aio.wait_for(aio.get_running_loop().getaddrinfo(
        host, 443, family=socket.AF_INET, type=socket.SOCK_STREAM), 6)
    valid = []
    for *_, addr in addresses:
        ip = ipaddress.ip_address(addr[0])
        if ip.is_global and not ip.is_multicast:
            valid.append(addr)
    if not valid:
        raise ValueError("Public IPv4 required")
    return valid


async def watch(pool, phones):
    while True:
        proc = await aio.create_subprocess_exec(str(HERE.parent/"build"/"Links.exe"), *phones,
                                                env=dict(os.environ, MERGE_PARENT_PID=str(os.getpid())),
                                                stdin=aio.subprocess.PIPE, stdout=aio.subprocess.PIPE, creationflags=0x08000000)
        try:
            while data := await aio.wait_for(proc.stdout.readline(), 15):
                pool.update(json.loads(data))
                proc.stdin.write(b"probe\n" if time.monotonic() < pool.view_until else b"idle\n")
                await proc.stdin.drain()
        except (OSError, ValueError):
            pass
        finally:
            pool.update([])
            pool.ready.clear()
            if proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
            await proc.wait()
        await aio.sleep(2)


async def keep_listening(server, handler, port, interval=2):
    """Windows can close a listening socket after an accept error while the server task stays alive."""
    try:
        while True:
            await aio.sleep(interval)
            if server.is_serving() and any(s.fileno() >= 0 for s in server.sockets):
                continue
            server.close()
            try:
                server = await aio.start_server(handler, LOCAL, port)
            except OSError:
                # A transient bind failure must not stop the other listener or reset quotas.
                continue
    finally:
        server.close()


async def run(phones, limit):
    root = Path(os.environ["LOCALAPPDATA"])/"WiFiMerge"
    root.mkdir(exist_ok=True)
    pool = Pool(Ledger(root/"daily.sqlite", limit))
    async with (await aio.start_server(pool.proxy, LOCAL, PROXY) as proxy,
                await aio.start_server(pool.dashboard, LOCAL, UI) as ui):
        async with aio.TaskGroup() as tasks:
            tasks.create_task(watch(pool, phones))
            tasks.create_task(pool.tick())
            tasks.create_task(pool.providers())
            binary=HERE.parent/"build"/"MergeRouter.exe"
            if binary.exists():
                tasks.create_task(pool.router.supervise(binary))
            tasks.create_task(keep_listening(proxy, pool.proxy, PROXY))
            tasks.create_task(keep_listening(ui, pool.dashboard, UI))


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--phone", action="append", default=[], help="Additional phone adapter alias")
    parser.add_argument("--mobile-mb", type=int, default=5, help="Daily MB per phone, -1 for unlimited")
    args = parser.parse_args()
    if not -1 <= args.mobile_mb <= 1000000:
        parser.error("Invalid allowance")
    aio.run(run(args.phone, None if args.mobile_mb == -1 else args.mobile_mb*1000000))
