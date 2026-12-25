"""Control and quota bridge for the two net-merge front ends."""
import asyncio as aio
import contextlib
import json
import secrets
import time


class Router:
    def __init__(self,pool):
        self.pool=pool
        self.child=None
        self.beats={}
        self.counts={}
        self.session=None
        self.health={}

    def fresh(self,mode):
        return time.monotonic()-self.beats.get(mode,-100)<5

    @property
    def mode(self):
        if self.fresh("system"):
            return "system"
        return "app" if self.child and self.fresh("app") else "fallback"

    def reserve(self,data):
        n=data.get("Need")
        if type(n) is not int or not 0<n<=1048576:
            raise ValueError()
        for link in self.pool.links.values():
            b=link.budget
            if not b or b.key!=data.get("Key"):
                continue
            left=b.refresh()
            if data.get("Epoch")!=f"{b.day}/{b.limit}":
                break
            grant=max(n,65536)
            if left is not None:
                grant=min(grant,left)
            b.charge(grant)
            return dict(Grant=grant)
        return dict(Grant=0)

    def control(self,data):
        mode=data.get("Mode")
        if mode=="reserve":
            return self.reserve(data)
        if mode not in ("app","system","waiting"):
            raise ValueError()
        self.beats[mode]=time.monotonic()
        if mode=="waiting":
            self.beats.pop("system",None)
        if mode=="system" and self.session!=data.get("Session"):
            self.session=data.get("Session")
            self.counts.clear()
        stats={x["Name"]:x for x in data.get("Stats") or []}
        paths=[]
        for link in self.pool.links.values():
            row,b=link.row,link.budget
            left=b.refresh() if b else None
            name=row["name"]
            paths.append(dict(Name=name,Group=self.pool.group(link),Index=row["index"],IP=row["ip"],
                              Key=b.key if b else "",Epoch=f"{b.day}/{b.limit}" if b else "",
                              Remaining=-1 if left is None else left))
            stat=stats.get(name)
            self.health.pop((mode,name),None)
            if mode=="system":
                link.tun_active=0
            if not stat or stat.get("IP")!=row["ip"]:
                continue
            self.health[mode,name]=stat.get("State")
            if mode=="system":
                counts=(int(stat["BytesIn"]),int(stat["BytesOut"]))
                old=self.counts.get(name,(0,0))
                self.counts[name]=counts
                for i,v in enumerate(counts):
                    delta=v-old[i] if v>=old[i] else v
                    self.pool.total[i]+=delta
                    if i==0:
                        link.down+=delta
                    else:
                        link.up+=delta
                link.tun_active=int(stat["Active"])
        return dict(Paths=paths)

    async def dial(self,addresses):
        port,token=self.child
        for address,_ in addresses[:2]:
            writer=None
            try:
                async with aio.timeout(10):
                    reader,writer=await aio.open_connection("127.0.0.1",port)
                    writer.write(json.dumps(dict(Token=token,IP=address)).encode()+b"\n")
                    source=json.loads(await reader.readline())
                    matches=[x for x in self.pool.links.values() if [x.row["ip"],x.row["index"]]==source]
                    if len(matches)==1 and self.pool.eligible(matches[0]):
                        matches[0].active+=1
                        return matches[0],(reader,writer)
            except (ValueError,OSError):
                pass
            if writer:
                writer.close()
        raise ConnectionError("No healthy net-merge path")

    async def supervise(self,binary):
        while True:
            proc=None
            try:
                token=secrets.token_hex(32)
                proc=await aio.create_subprocess_exec(str(binary),stdin=aio.subprocess.PIPE,
                    stdout=aio.subprocess.PIPE,stderr=aio.subprocess.DEVNULL,creationflags=0x08000000)
                proc.stdin.write(token.encode()+b"\n")
                port=int(await aio.wait_for(proc.stdout.readline(),8))
                self.child=port,token
                while proc.returncode is None:
                    await aio.sleep(6)
                    if not self.fresh("app"):
                        break
            except (OSError,ValueError):
                pass
            finally:
                self.child=None
                self.beats.pop("app",None)
                if proc and proc.returncode is None:
                    with contextlib.suppress(ProcessLookupError):
                        proc.kill()
                    await proc.wait()
            await aio.sleep(2)
