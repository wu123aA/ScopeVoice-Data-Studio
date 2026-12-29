"""Simulated operator with locally generated example files, never imports historical data."""
from test_api import ROOT,TEST_DATA,ADMIN,HEADERS,ok,corpus,commit,preview,sheet,sql
from dataset_browser import serve_isolated
from examples_v052 import samples,OUT
from playwright.sync_api import sync_playwright,expect
import json,hashlib

def test_manage(admin,application,monkeypatch):
    from backend import main
    dist=ROOT/'frontend/dist-054'
    monkeypatch.setattr(main,'DIST',dist)
    cid=corpus(admin)
    commit(admin,cid,preview(admin,sheet(('朗读文本','语言'),*((t,'en') for t,_ in samples[:2]))))
    folder=TEST_DATA/'library'
    (folder/'audio').mkdir(parents=True)
    file=folder/'audio/sample.wav'
    file.write_bytes((OUT/'audio/1.wav').read_bytes())
    data=dict(tts_text=samples[0][1],original_text=samples[0][0],voice_id='fixture',audio='audio/sample.wav',wav_sha256=hashlib.sha256(file.read_bytes()).hexdigest())
    (folder/'manifest.jsonl').write_text(json.dumps(data))
    with serve_isolated(dist,application) as base,sync_playwright() as pw:
        b=pw.chromium.launch(channel='chrome',headless=True,args=['--no-proxy-server','--disable-background-networking'])
        ctx=b.new_context(viewport=dict(width=1440,height=1200))
        assert ctx.request.post(base+'/api/auth/login',headers=HEADERS,data=ADMIN).ok
        p=ctx.new_page()
        p.set_default_timeout(9000)
        btn=lambda t:p.get_by_role('button',name=t,exact=True)
        p.goto(base+'/admin#campaigns')
        btn('创建采集任务').click()
        p.locator('.examples summary').first.click()
        p.get_by_text('任务术语与本地示范库',exact=True).click()
        p.get_by_label('索引本地示范库').set_input_files(folder)
        btn('按此版本导入副本').wait_for()
        assert not sql('SELECT * FROM demos')
        with p.expect_response(lambda r:r.url.endswith('/demos/upload')) as rx:btn('按此版本导入副本').click()
        assert rx.value.ok,rx.value.text()[:170]
        p.locator('.examples audio').wait_for()
        p.locator('.examples audio').evaluate('e=>e.play()')
        p.wait_for_function('document.querySelector(".examples audio").ended')
        btn('已听完整句，确认使用').click()
        p.get_by_text('已准备 1',exact=True).wait_for()
        p.locator('.entry').last.click()
        btn('离线生成筛选中的缺失英文 · 1 条').click()
        p.locator('.examples audio').wait_for()
        p.locator('.examples audio').evaluate('e=>e.play()')
        p.wait_for_function('document.querySelector(".examples audio").ended')
        btn('已听完整句，确认使用').click()
        p.get_by_text('已准备 2',exact=True).wait_for()
        btn('预览任务').click()
        p.get_by_text('适用 2 条，已确认 2 条',exact=False).wait_for()
        assert not sql('SELECT * FROM campaigns') and not sql('SELECT * FROM recordings')
        assert hashlib.sha256(file.read_bytes()).hexdigest()==data['wav_sha256']
        b.close()
