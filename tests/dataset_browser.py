"""P5 selected browser smoke test. Run after npm.cmd run build -- --outDir dist-p5.

Run pytest tests/dataset_browser.py. Chrome uses a private random
loopback port, a separate test-only database and a dedicated frontend build.
"""
import json
from contextlib import contextmanager
import socket
import threading
import time
import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from zipfile import ZipFile
from playwright.sync_api import sync_playwright
from test_api import ROOT, TEST_DATA, ADMIN, HEADERS, publish, record
from test_datasets import source, review


@contextmanager
def serve_isolated(build, application):
    from backend.db import DATA
    assert DATA == TEST_DATA
    app = FastAPI()
    @app.get("/admin")
    def test_page():
        return FileResponse(build / "index.html")
    app.mount("/assets", StaticFiles(directory=build / "assets"))
    app.mount("/", application)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        base = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(.05)
            assert server.started
            yield base
        finally:
            server.should_exit = True
            thread.join(10)
            assert not thread.is_alive()


def test_browser(admin, application, monkeypatch):
    build = ROOT / "frontend" / "dist-v051"
    assert (build / "index.html").is_file()
    out = ROOT / "artifacts" / "datasets-v051"
    out.mkdir(exist_ok=True, parents=True)
    scratch = TEST_DATA / "temporary"
    for name in ("TEMP", "TMP"):
        monkeypatch.setenv(name, str(scratch))
    cid = source(admin)
    _, first = publish(admin, cid, name="数字与单位专项", purpose="train")
    _, second = publish(admin, cid, name="触发电平指令", purpose="train")
    rid = record(admin, first, 1281)
    review(admin, rid, "设置五百毫伏")
    review(admin, record(admin, second, 1283), "将触发电平设置为五百毫伏")
    errors, screens = [], {}
    with serve_isolated(build, application) as base, sync_playwright() as p:
        b = p.chromium.launch(channel="chrome", headless=True)
        page = b.new_page(viewport={"width": 1440, "height": 960}, locale="zh-CN")
        page.set_default_timeout(7000)
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        assert page.request.post(base + "/api/auth/login", headers=HEADERS, data=ADMIN).ok
        page.on("response", lambda res: errors.append(res.status) if res.status >= 400 else None)

        def click(name):
            page.get_by_role("button", name=name, exact=True).first.click()

        def shot(name):
            page.wait_for_timeout(200)
            dims = page.evaluate("() => [innerWidth,document.documentElement.scrollWidth]")
            screens[name] = dims
            assert dims[1] <= dims[0], dims
            page.screenshot(path=str(out / (name + ".png")), full_page=True,
                            mask_color="#294159", mask=[page.locator(".account,.mono")])

        page.goto(base + "/admin#datasets")
        page.get_by_role("heading", name="数据集导出").wait_for()
        page.locator(".tasks input").first.wait_for()
        page.get_by_placeholder("可留空，自动生成编号").fill("双语采集 · 听审通过批次")
        click("预览范围")
        page.get_by_text("按数据库初筛", exact=True).wait_for()
        shot("export")
        page.set_viewport_size({"width": 375, "height": 812})
        shot("export-mobile")
        page.set_viewport_size({"width": 1440, "height": 960})
        click("生成并校验")
        page.get_by_text("逐条回读通过", exact=True).wait_for()
        shot("report")
        with page.expect_download() as download:
            page.get_by_role("link", name="下载数据包").click()
        downloaded = TEST_DATA / "browser-download.zip"
        download.value.save_as(downloaded)
        with ZipFile(downloaded) as z:
            assert z.read(f"labels/{rid}.txt").decode() == "设置五百毫伏"
            assert json.loads(z.read("integrity.json"))["included"] == 2
        click("关闭")
        page.get_by_role("button", name="版本记录").click()
        click("重新核验")
        page.get_by_text("复核通过", exact=False).wait_for()
        shot("history")
        click("授权管理")
        page.get_by_text("撤回授权", exact=True).first.wait_for()
        click("撤回授权")
        assert page.get_by_role("button", name="确认撤回").is_disabled()
        click("取消")
        b.close()
    assert not errors, errors
    evidence = {"source": "Chrome + isolated FastAPI loopback socket + two synthetic tones",
                "result": "PASS", "test_run": TEST_DATA.name, "screens": screens, "errors": errors}
    (out / "browser.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")

