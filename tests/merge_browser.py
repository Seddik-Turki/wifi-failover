"""Optional Windows smoke test. Requires Playwright, Edge and the running service."""
from pathlib import Path
import json
import os
import sys
from urllib.request import urlopen
from playwright.sync_api import sync_playwright

base="http://127.0.0.1:48178/"
edge=Path(os.environ["ProgramFiles(x86)"])/"Microsoft/Edge/Application/msedge.exe"


def status():
    with urlopen(base+"api/status",timeout=4) as r:
        return json.load(r)


with sync_playwright() as p:
    browser=p.chromium.launch(executable_path=str(edge),args=["--proxy-server=https=127.0.0.1:48179"])
    page=browser.new_page(viewport=dict(width=1280,height=960))
    errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    page.goto(base)
    if page.locator("#merge-panel").count():
        page.wait_for_selector("#merge-details:visible",timeout=10000)
        page.wait_for_selector("#live.ready",timeout=15000)
        phones=[x for x in status()["links"] if x["quota"]]
        assert page.locator("#limits button").count()==len(phones)
        if phones:
            page.locator("#limits button").first.click()
            assert page.locator("#quota-dialog").is_visible()
            page.locator("#quota-cancel").click()
        for width in [1280,360]:
            page.set_viewport_size(dict(width=width,height=840))
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        assert not errors,errors
        print("Unified page and live quota controls passed",page.url)
        sample=status()
        page.evaluate("data => renderMerge(data)",dict(sample,engine="system"))
        assert page.locator("#route").inner_text()=="net-merge"
        assert page.locator("#netmerge-mode").inner_text()=="System-wide"
        page.evaluate("data => renderMerge(data)",sample)
        page.set_viewport_size(dict(width=1280,height=960))
        page.route(base,lambda route:route.fulfill(path=Path(__file__).resolve().parents[1]/"merge"/"index.html",content_type="text/html"))
        page.goto(base)
    page.wait_for_selector("#status:text('Live')")
    print("Live cards", page.locator("#cards section").count())
    if "--online" in sys.argv:
        before=status()["total"][0]
        r=page.goto("https://www.python.org/static/img/python-logo.png",timeout=30000)
        assert r.ok and status()["total"][0]-before>=15770
        print("Edge HTTPS proxy verified")
        page.goto(base)
    labels=["Built-in Wi-Fi","USB Wi-Fi","Phone A","Phone B"]
    data=dict(ready=True,remaining=38000000,limit=50000000,used=12000000,total=[24000000,1200000],
              history=[[sum([2,3,2,5,3,4,1,2,7,3][(i+k)%10] for k in (0,1,4))+(i//10)%4,
                        (i%5)*.1+.2] for i in range(90)],links=[])
    for i,name in enumerate(labels):
        rate=[4.2,3.5,2.4,1.9][i]
        quota=None if i<2 else dict(key=str(i),limit=50000000 if i==2 else None,used=6300000,remaining=43700000 if i==2 else None)
        data["links"].append(dict(name=name,kind="Wi-Fi" if i<2 else "USB",quota=quota,active=2,state="In use",
            down=6000000,up=300000,speed=[rate,.15],physical=[rate+.1,.2],
            quality=dict(samples=20,ping=24+6*i,jitter=1.25+i,loss=0)))
    data["history"][-1]=[12,.6]
    page.route("**/api/status",lambda route:route.fulfill(json=data))
    page.reload()
    page.wait_for_selector("text=Phone B",timeout=6000)
    assert page.locator("#cards section").count()==4
    assert page.locator("#down").inner_text()=="12.00"
    assert page.locator('#limits button').count()==2
    page.locator('#limits button').first.focus()
    page.wait_for_timeout(1900)
    assert page.locator('#limits button:focus').count()==1
    page.locator('#limits button').first.click()
    assert page.locator('#amount').input_value()=='50'
    page.locator('#cancel').click()
    page.evaluate("document.querySelector('#status').textContent='● Demo · sample data'")
    if "--screenshot" in sys.argv:
        page.screenshot(path=str(Path(__file__).resolve().parents[1]/"docs"/"merge.png"),full_page=True)
    saved=[]
    def save(route):
        saved.append(route.request.post_data_json)
        value=saved[-1]["mb"]
        route.fulfill(json={"limit":None if value is None else value*1000000})
    page.route("**/api/quota",save)
    for value in [512,1000,2000,5000,10000,256,0,125,None]:
        page.locator('.quota button:visible').last.click()
        if value==125:
            page.locator('#amount').fill('125')
            assert page.locator('[value="custom"]').is_checked()
        else:
            choice='unlimited' if value is None else str(value)
            page.locator(f'.choices input[value="{choice}"]').check()
        page.locator('button[type=submit]').click()
        page.wait_for_selector('dialog', state='hidden')
        assert saved[-1]==dict(key="3",mb=value)
    page.locator("#theme").click()
    assert page.locator("html").get_attribute("class")=="light"
    page.set_viewport_size(dict(width=360,height=780))
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    assert not errors,errors
    browser.close()
    print("Four cards, graph totals, theme and narrow layout passed")
