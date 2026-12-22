"""Ten-hour, half-hourly paired network study for Windows Merge."""
import concurrent.futures as futures
import hmac
import datetime as dt
import http.client
import ipaddress
import json
import os
from pathlib import Path
import socket
import sqlite3
import ssl
import statistics
import secrets
import struct
import subprocess
import sys
import time
import traceback

ROOT = Path(os.environ["LOCALAPPDATA"]) / "WiFiMerge"
OUT = Path(sys.argv[1]).resolve() if __name__ == "__main__" else Path.cwd()
HOST = "speed.cloudflare.com"
TLS = ssl.create_default_context()
PHONE = "USB" if __name__=="__main__" and "--usb" in sys.argv else "Bluetooth"
MODES = ["Wi-Fi",PHONE,"Merge"]
SIZE = 1_000_000
PERIOD = 1800
ROUNDS = 12 if PHONE=="USB" else 20


def stamp(t):
    return dt.datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S")


def status():
    c = http.client.HTTPConnection("127.0.0.1",48178,timeout=4)
    try:
        c.request("GET","/api/status")
        return json.loads(c.getresponse().read())
    finally:
        c.close()


def paths():
    p = subprocess.Popen([str(ROOT/"build"/"Links.exe")],stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE,creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        data = json.loads(p.communicate(b"",timeout=15)[0].decode("utf-8-sig"))
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
    result = {}
    for row in data:
        result[row["kind"]] = row
    return result


def eligible(rows):
    s = status()
    if not s["ready"] or s["engine"] not in ("app","system"):
        raise ValueError("Router unavailable")
    if rows["Wi-Fi"].get("route",s["engine"])!=s["engine"]:
        raise ValueError("Routing mode changed")
    rows["Wi-Fi"]["route"]=s["engine"]
    if sorted(x["kind"] for x in s["links"]) != [PHONE,"Wi-Fi"] or set(rows)!=set(MODES[:2]):
        raise ValueError("Need Wi-Fi and the selected tether only")
    for link in s["links"]:
        if link["name"]!=rows[link["kind"]]["name"]:
            raise ValueError("Adapter changed")
        if link["kind"]==PHONE:
            quota=link["quota"]
    # Leave room for concurrent user traffic.
    if quota["remaining"] is not None and quota["remaining"]<150_000_000:
        raise ValueError("Low mobile allowance")
    return quota


def prepay(quota):
    """Reserve one direct mobile payload through the same ledger as the router."""
    secret=(ROOT/"controller.key").read_bytes()
    cap=quota["limit"]
    body=json.dumps(dict(Mode="reserve",Key=quota["key"],Need=SIZE,
                        Epoch=f"{dt.date.today()}/{cap}",Nonce=secrets.token_hex(16))).encode()
    c=http.client.HTTPConnection("127.0.0.1",48178,timeout=4)
    try:
        c.request("POST","/api/engine",body,{"X-Merge-Engine":"1",
                  "X-Signature":hmac.digest(secret,body,"sha256").hex()})
        reply=c.getresponse()
        raw=reply.read(4096)
        if not hmac.compare_digest(reply.getheader("X-Signature",""),hmac.digest(secret,body+raw,"sha256").hex()):
            raise OSError("Unsigned reservation")
        if json.loads(raw)["Grant"]!=SIZE:
            raise OSError("Reservation denied")
    finally:
        c.close()


def flow(mode, rows, endpoint):
    sock=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
    conn=http.client.HTTPSConnection(HOST,context=TLS,timeout=20)
    try:
        sock.settimeout(8)
        if mode!="Merge":
            row=rows[mode]
            sock.setsockopt(socket.IPPROTO_IP,31,struct.pack("!I",row["index"]))
            sock.bind((row["ip"],0))
        start=time.monotonic()
        if mode=="Merge" and rows["Wi-Fi"]["route"]=="app":
            sock.settimeout(12)
            sock.connect(("127.0.0.1",48179))
            sock.sendall(f"CONNECT {endpoint}:443 HTTP/1.1\r\nHost: {endpoint}:443\r\n\r\n".encode())
            response=http.client.HTTPResponse(sock)
            response.begin()
            if response.status!=200:
                raise OSError("Proxy refused")
            response.close()
        else:
            sock.connect((endpoint,443))
            if mode=="Merge" and ipaddress.ip_address(sock.getsockname()[0]) not in ipaddress.ip_network("198.18.0.0/15"):
                raise OSError("No tunnel")
        conn.sock=TLS.wrap_socket(sock,server_hostname=HOST)
        conn.request("GET","/cdn-cgi/trace",headers={"Accept-Encoding":"identity"})
        response=conn.getresponse()
        trace=response.read(4096)
        if response.status!=200 or response.will_close:
            raise OSError("Trace unavailable")
        exit_ip=next(line[3:] for line in trace.splitlines() if line.startswith(b"ip="))
        latency=round(1000*(time.monotonic()-start))
        if mode==PHONE:
            prepay(eligible(rows))
        conn.sock.settimeout(25)
        conn.request("GET",f"/__down?bytes={SIZE}&nonce={time.time_ns()}",
                     headers={"Accept-Encoding":"identity","Connection":"close"})
        response=conn.getresponse()
        if response.status!=200 or len(response.read(SIZE+1))!=SIZE:
            raise OSError("Incomplete")
        return exit_ip,latency
    finally:
        conn.close()
        sock.close()


def measure(mode,rows,endpoint,n):
    before=time.monotonic()
    with futures.ThreadPoolExecutor(max_workers=n) as pool:
        jobs=[pool.submit(flow,mode,rows,endpoint) for _ in range(n)]
    elapsed=time.monotonic()-before
    good=[j.result() for j in jobs if not j.exception()]
    return dict(mbps=round(n*SIZE*8e-6/elapsed,3) if len(good)==n else None,
                ms=[x[1] for x in good],success=len(good),
                errors=[type(j.exception()).__name__ for j in jobs if j.exception()]),[x[0] for x in good]


def sample(i):
    rows=paths()
    used=eligible(rows)["used"]
    endpoint=socket.getaddrinfo(HOST,443,socket.AF_INET,socket.SOCK_STREAM)[0][4][0]
    result={"used":used,"modes":{},"end_used":used,"route":rows["Wi-Fi"]["route"]}
    exits={}
    for mode in (["Wi-Fi","Merge",PHONE] if i%2==0 else ["Merge","Wi-Fi",PHONE]):
        result["modes"][mode]={}
        exits[mode]=[]
        for n,key in [(1,"single"),(4,"parallel")]:
            try:
                result["end_used"]=eligible(rows)["used"]
                reading,ips=measure(mode,rows,endpoint,n)
            except Exception as exc:
                reading,ips=dict(mbps=None,ms=[],success=0,errors=[type(exc).__name__],skipped=True),[]
            result["modes"][mode][key]=reading
            exits[mode].extend(ips)
    try:
        result["end_used"]=eligible(rows)["used"]
    except Exception:
        result["end_used"]=None
    w,b=map(lambda k:set(exits[k]),MODES[:2])
    result["paths"]=["Wi-Fi" if w and b and ip in w-b else PHONE if w and b and ip in b-w else "?" for ip in exits["Merge"]]
    return result


def finish(start):
    return min(start+ROUNDS*PERIOD,float(sys.argv[sys.argv.index("--until")+1])) if "--until" in sys.argv else start+ROUNDS*PERIOD


def report(db,start,phase):
    data=[json.loads(r[0]) for r in db.execute("SELECT payload FROM rounds ORDER BY slot")]
    valid=[r for r in data if "modes" in r]
    def number(v):
        return "—" if v is None else f"{v:.2f}"
    def median(a):
        return statistics.median(a) if a else None
    def speed(r,m,k):
        return r["modes"][m][k]["mbps"]
    def summary(k,route):
        pairs=[(speed(r,"Wi-Fi",k),speed(r,"Merge",k)) for r in valid if r.get("route","system")==route]
        gains=[100*(m/w-1) for w,m in pairs if m and w]
        if not gains:
            return "Awaiting paired results"
        gain=median(gains)
        label="More samples needed" if len(gains)<5 else "Faster" if gain>5 else "Slower" if gain< -5 else "Within 5%"
        return f"<b>{gain:+.1f}%</b> median change · Merge faster in {sum(x>0 for x in gains)}/{len(gains)} pairs · {label}"
    def parallel(r):
        return r["paths"][r["modes"]["Merge"]["single"]["success"]:] if "reserved" in r else ["?"]*r["modes"]["Merge"]["parallel"]["success"]
    both=sum(PHONE in parallel(r) and "Wi-Fi" in parallel(r) for r in valid)
    identified=sum("?" not in parallel(r) and len(parallel(r))==4 for r in valid)
    cards=""
    for m in MODES:
        a=[r["modes"][m] for r in valid]
        times=[ms for item in a for v in item.values() for ms in v["ms"]]
        rates=[number(median([item[k]["mbps"] for item in a if item[k]["mbps"]])) for k in ["single","parallel"]]
        attempts=sum(n for item in a for k,n in [("single",1),("parallel",4)] if not item[k].get("skipped"))
        cards+=f'<section><h2>{m}</h2><b>{rates[1]}</b> Mbps parallel<p>{rates[0]} Mbps single</p>{number(median(times))} ms HTTPS · {len(times)}/{attempts} completed</section>'
    table=""
    for r in reversed(data):
        route="Proxy" if r.get("route")=="app" else "System" if "modes" in r else ""
        table+=f'<tr><td>{r["time"][11:]} {route}</td>'
        if "error" in r:
            table+=f'<td colspan="5">{r["error"]}</td></tr>'
            continue
        for m in MODES:
            table+='<td>'+number(speed(r,m,"parallel"))+'</td>'
        p=parallel(r)
        usage=number(r["end_used"]/1e6) if r["end_used"] is not None else "—"
        table+=f'<td>{p.count("Wi-Fi")} Wi-Fi / {p.count(PHONE)} {PHONE} / {p.count("?")} ? · {len(p)}/4</td><td>{usage}</td></tr>'
    refresh='<meta http-equiv="refresh" content="60">' if phase!="Finished" else ""
    html=f"""<!doctype html><html lang="en"><meta charset="utf-8">{refresh}<meta name="viewport" content="width=device-width">
    <title>Merge • Performance Lab</title><style>body{{background:#101924;color:#dbe6f4;font:16px/1.55 'Segoe UI',sans-serif;margin:4% auto;width:92%;max-width:1120px}}
    h1,h2,p{{margin:6px 0 12px}}section{{background:#1c2b40;padding:20px;border-radius:16px;margin:10px 0;border-top:2px solid #74e5dc}}
    main{{display:grid;grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:14px}}b,a{{color:#80ebd4}}b{{font-size:1.5em}}small{{color:#b5c5da}}
    div{{overflow:auto}}table{{width:100%;border-collapse:collapse;text-align:left;white-space:nowrap}}td,th{{padding:10px;border-bottom:1px solid #35465e}}</style>
    <a href="http://127.0.0.1:48178/">← Network dashboard</a><h1>Does merging help? · {PHONE}</h1>
    {phase} · {len(data)}/{ROUNDS} scheduled checks recorded · updated {stamp(time.time())}<br>
    <small>{stamp(start)} to {stamp(finish(start))} · local time · every 30 min</small>
    <section><h2>Merge compared with Wi-Fi</h2>System parallel &nbsp; {summary("parallel","system")}<br>System single &nbsp; {summary("single","system")}
    <br>Proxy parallel &nbsp; {summary("parallel","app")}<br>Proxy single &nbsp; {summary("single","app")}
    <p>Both links observed during parallel downloads in {both} rounds. All four parallel exits identified in {identified} rounds.</p></section>
    <small>Cards combine both modes. Proxy rounds test Merge clients only. System rounds use Windows capture.</small>
    <main>{cards}</main><h2>Parallel downloads · Mbps</h2><div><table><tr><th>Time</th><th>Wi-Fi</th><th>{PHONE}</th><th>Merge</th><th>Merged flows</th><th>Phone MB today</th></tr>{table}</table></div>
    <p>Cards show medians of completed probes. Each mode downloads 1 MB once and then four 1 MB files concurrently. Rates include HTTPS connection setup and a Cloudflare trace on each socket. HTTPS time covers the trace. These are short transfers, not maximum line speeds.</p>
    <p>Pairs exclude failed transfers. Check completion counts alongside speed. Exit matching uses the two direct links in the same round. ? means ambiguous. Phone MB shows the dashboard’s daily managed usage across apps. Direct {PHONE} downloads reserve 1 MB each before transfer, even if interrupted. Probe overhead can fall outside the counter.</p>
    <small>Missing slots can indicate sleep. A round samples conditions at one point in time. It cannot measure continuous uptime.</small></html>"""
    temp=OUT/"report.tmp"
    temp.write_text(html,encoding="utf-8")
    temp.replace(OUT/"Performance Lab.html")


def main():
    OUT.mkdir(exist_ok=True,parents=True)
    db=sqlite3.connect(OUT/"study.sqlite")
    db.execute("CREATE TABLE IF NOT EXISTS session(start REAL PRIMARY KEY)")
    db.execute("CREATE TABLE IF NOT EXISTS rounds(slot INTEGER PRIMARY KEY,payload TEXT)")
    row=db.execute("SELECT start FROM session").fetchone()
    start=row[0] if row else time.time()
    if not row:
        db.execute("INSERT INTO session VALUES(?)",(start,))
        db.commit()
    for i in range(ROUNDS):
        due=start+i*PERIOD
        if due>=finish(start):
            break
        if db.execute("SELECT 1 FROM rounds WHERE slot=?",(i,)).fetchone():
            continue
        report(db,start,"Next check "+stamp(due))
        while time.time()<due:
            time.sleep(min(60,max(0,due-time.time())))
        actual=time.time()
        with db:
            if not db.execute("INSERT OR IGNORE INTO rounds VALUES (?,?)",(i,json.dumps(dict(time=stamp(due),error="Interrupted")))).rowcount:
                continue
        if actual>due+120:
            result={"error":"Missed window"}
        else:
            report(db,start,f"Testing round {i+1}")
            try:
                result=sample(i)
            except Exception as exc:
                traceback.print_exc()
                result={"error":str(exc) if type(exc)==ValueError and str(exc) in
                        ("Router unavailable","Routing mode changed","Need Wi-Fi and the selected tether only","Adapter changed","Low mobile allowance")
                        else type(exc).__name__}
        result.update(time=stamp(actual),scheduled=stamp(due),reserved=True)
        with db:
            db.execute("UPDATE rounds SET payload=? WHERE slot=?",(json.dumps(result),i))
        print(stamp(time.time()),i+1,json.dumps(result),flush=True)
        report(db,start,"Next check "+stamp(due+PERIOD) if i+1<ROUNDS else "All checks recorded")
    while time.time()<finish(start):
        time.sleep(min(60,max(0,finish(start)-time.time())))
    report(db,start,"Finished")
    db.close()


if __name__=="__main__":
    main()
