"""Offline browser round trip through the unified form and real quota API using a temporary ledger."""
import asyncio
import os
from pathlib import Path
import sys
import tempfile
from playwright.async_api import async_playwright

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root/"merge"))
import engine


async def run(path, ledger):
    pool = engine.Pool(ledger)
    pool.update([dict(id="fixture",name="Phone A",index=0,kind="Phone",ip="127.0.0.2",rx=0,tx=0,quality={})])
    link=next(iter(pool.links.values()))
    link.last_provider,link.seen="Example ISP",int(engine.time.time())
    key = pool.status()["links"][0]["quota"]["key"]
    edge = Path(os.environ["ProgramFiles(x86)"])/"Microsoft/Edge/Application/msedge.exe"
    async def serve(reader,writer):
        try:
            _,request,_=await engine.request(reader)
            files=root/"src"/"network-dashboard"
            if request=="/api/status":
                body=b'{"links":{"cell":{"connected":true,"adapter":"Phone A","transport":"Hotspot","device":"Example hotspot","confirmed":true}}}'
                mime="application/json"
            elif request in ("/","/app.js","/style.css"):
                filename,mime={"/":("index.html","text/html"),"/app.js":("app.js","text/javascript"),
                               "/style.css":("style.css","text/css")}[request]
                body=(files/filename).read_bytes()
                body=body.replace(b"127.0.0.1:48178/api/",f"127.0.0.1:{engine.UI}/api/".encode())
            else:
                writer.write(b"HTTP/1.1 404 Not Found\r\nConnection: close\r\n\r\n")
                return
            writer.write((f"HTTP/1.1 200 OK\r\nContent-Type: {mime}; charset=utf-8\r\n"
                          f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n").encode()+body)
            await writer.drain()
        finally:
            writer.close()

    async with (await asyncio.start_server(serve,"127.0.0.1",0) as site,
                await asyncio.start_server(pool.dashboard,"127.0.0.1",0) as api,
                async_playwright() as p):
        engine.UI = api.sockets[0].getsockname()[1]
        browser = await p.chromium.launch(executable_path=str(edge),args=["--disable-background-networking"])
        page = await browser.new_page(viewport={"width":360,"height":760})
        page.set_default_timeout(15000)
        page.on("pageerror",lambda err: print("Page error",err))

        origin=f"http://127.0.0.1:{site.sockets[0].getsockname()[1]}"
        engine.ORIGINS=(origin,)
        await page.goto(origin+"/")
        await page.wait_for_selector("#cell-name:has-text('Example hotspot'):has-text('Example ISP')")
        assert "Wi-Fi hotspot" in await page.locator("#transport").inner_text()
        assert "Saved name" not in await page.locator("#cell-status").inner_text()
        for value in [512,1000,1024,0,None]:
            await page.locator("#cell-quota button").click()
            selected = "unlimited" if value is None else "custom" if value==1024 else str(value)
            if selected=="custom":
                await page.locator("#quota-mb").fill("1024")
            else:
                await page.locator(f'input[value="{selected}"]').check()
            await page.locator('#quota-form button[type="submit"]').click()
            await page.wait_for_selector("#quota-dialog",state="hidden")
            reopened = engine.Ledger(path,5_000_000)
            assert reopened.phone(key).limit == (None if value is None else value*1000000)
            reopened.db.close()
            await page.reload()
            await page.locator("#limits button").click()
            assert await page.locator(f'input[value="{selected}"]').is_checked()
            if selected=="custom":
                assert await page.locator("#quota-mb").input_value()=="1024"
            await page.locator("#quota-cancel").click()
            print("Saved and reopened",selected)
        ledger.phone(key).charge(5_000_000_000)
        await page.reload()
        await page.locator("#cell-quota button").click()
        await page.locator("#quota-mb").fill("2000")
        note = page.locator("#quota-form p").first
        assert "5,001 MB" in await note.inner_text()
        await page.locator("#quota-mb").fill("7000")
        assert "2,000 MB left today" in await note.inner_text()
        print("Exhausted limit and remaining quota previews passed")
        await page.locator("#quota-cancel").click()
        wifi=[dict(id=str(i),name="Radio "+str(i),kind="Wi-Fi",index=i,ip="127.0.0."+str(i),
                   rx=0,tx=0,quality={},gateway="test/router",linkMbps=i*100) for i in (2,3)]
        pool.update(wifi)
        await page.wait_for_selector("#merge-summary:has-text('Shared router'):has-text('Radio 3')")
        assert await page.locator("#merge-links").get_by_text("Backup · Shared router",exact=False).count()==1
        assert await page.locator("#limits button").count()==0
        pool.update([wifi[0],dict(wifi[1],gateway="other/router")])
        await page.wait_for_function("!document.querySelector('#merge-summary').textContent.includes('Shared router')")
        assert "Shared router" not in await page.locator("#merge-links").inner_text()
        print("Shared router and independent network transition passed")
        await browser.close()


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)/"quota.sqlite"
        ledger = engine.Ledger(path,None)
        try:
            asyncio.run(run(path,ledger))
        finally:
            ledger.db.close()
