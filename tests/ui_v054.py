from test_api import ADMIN,HEADERS,ROOT,ok,corpus,preview,commit,sheet,sql
from dataset_browser import serve_isolated
from playwright.sync_api import sync_playwright,expect
import json
def test_new_ui(admin,application,monkeypatch):
    from backend import main,network_policy
    dist=ROOT/'frontend/dist-054'
    monkeypatch.setattr(main,'DIST',dist)
    monkeypatch.setattr(network_policy,'inventory',lambda:[])
    cid=corpus(admin)
    commit(admin,cid,preview(admin,sheet(('朗读文本','语言'),('Enable FFT on channel 1.','en'),('Use FFT.', 'en'))))
    out=ROOT/'artifacts/v054'
    with serve_isolated(dist,application) as base,sync_playwright() as pw:
        b=pw.chromium.launch(channel='chrome',headless=True,args=['--no-proxy-server'])
        ctx=b.new_context(viewport=dict(width=1450,height=1100))
        assert ctx.request.post(base+'/api/auth/login',headers=HEADERS,data=ADMIN).ok
        p=ctx.new_page()
        p.set_default_timeout(10000)
        p.on('dialog',lambda d:d.accept())
        p.goto(base+'/admin#system')
        p.get_by_role('heading',name='服务与构建版本').wait_for()
        p.get_by_text('需要更新',exact=True).first.wait_for()
        p.get_by_text('Kokoro · 按需加载').wait_for()
        p.screenshot(path=out/'system.png',full_page=True)
        p.goto(base+'/admin#lexicon')
        p.get_by_role('heading',name='发音词典').wait_for()
        p.get_by_placeholder('搜索术语或读法').fill('FFT')
        p.get_by_role('button',name='FFT',exact=True).click()
        p.get_by_label('英文读法').fill('eff eff tee')
        p.get_by_role('button',name='试听例句').click()
        p.locator('audio').wait_for()
        p.get_by_role('button',name='预览修改影响').click()
        p.get_by_text('读法变化 2 条',exact=False).wait_for()
        p.screenshot(path=out/'lexicon.png',full_page=True)
        p.get_by_role('button',name='确认保存').click()
        p.get_by_text('已保存为 V1',exact=False).wait_for()
        p.get_by_role('button',name='批量重新生成').wait_for()
        assert not sql('select * from recordings')
        assert [r['text'] for r in sql('select text from item_revisions order by rowid')]==['Enable FFT on channel 1.','Use FFT.']
        (out/'ui.json').write_text(json.dumps(dict(browser=b.version,lexicon=1,impacted=2,network='unauthorized mocked',recordings=0)))
        b.close()
