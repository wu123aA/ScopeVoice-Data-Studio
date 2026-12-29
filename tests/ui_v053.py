from operations_v053 import ended,lib,action
from test_api import ROOT
OUT=ROOT/'artifacts/v054'
from test_api import ADMIN,HEADERS,ROOT,TEST_DATA,ok,sql
from dataset_browser import serve_isolated
from playwright.sync_api import sync_playwright,expect
import json

def test_ui(admin,application,monkeypatch):
    from backend import main
    dist=ROOT/'frontend/dist-054'
    monkeypatch.setattr(main,'DIST',dist)
    cid,ids=lib(admin,matched=True)
    for i in range(3):ended(admin)
    with serve_isolated(dist,application) as base,sync_playwright() as pw:
        b=pw.chromium.launch(channel='chrome',headless=True,args=['--no-proxy-server','--disable-background-networking'])
        ctx=b.new_context(viewport=dict(width=1520,height=1020))
        assert ctx.request.post(base+'/api/auth/login',headers=HEADERS,data=ADMIN).ok
        p=ctx.new_page();p.set_default_timeout(8000)
        p.on('dialog',lambda d:d.accept())
        btn=lambda name:p.get_by_role('button',name=name,exact=True)
        def shot(name,loc=None):
            p.wait_for_timeout(280)
            (loc or p).screenshot(path=OUT/(name+'.png'))
        p.goto(base+'/admin#campaigns')
        boxes=p.locator('tbody input[type=checkbox]')
        expect(boxes).to_have_count(3)
        boxes.nth(0).check();boxes.nth(1).check()
        btn('更多').first.click();btn('删除任务').wait_for()
        shot('tasks')
        btn('批量删除').click()
        btn('确认移入回收站').wait_for()
        shot('delete')
        btn('确认移入回收站').click()
        btn('回收站 · 2').click()
        expect(btn('恢复任务')).to_have_count(2)
        shot('trash')
        btn('恢复任务').first.click();btn('确认恢复任务').click()
        expect(btn('恢复任务')).to_have_count(1)
        btn('彻底删除').click()
        p.get_by_role('dialog').locator('input').fill('彻底删除')
        btn('确认彻底删除').click()
        btn('回收站 · 0').wait_for()
        p.goto(base+'/admin#corpora/'+cid)
        btn('示范音管理').click()
        p.locator('.examples summary').first.click()
        p.get_by_placeholder('检索指令、术语或编号').fill('Enable output')
        btn('只选本页（6）').click()
        expect(p.locator('.grid-demo input:checked')).to_have_count(6)
        p.get_by_placeholder('检索指令、术语或编号').fill('Unselected')
        expect(p.locator('.grid-demo input:checked')).to_have_count(0)
        p.get_by_placeholder('检索指令、术语或编号').fill('Enable output')
        btn('选择全部筛选结果（27）').click()
        btn('批量重新生成').click()
        p.get_by_label('批量音色').select_option('af_heart')
        p.get_by_label('也为已确认项生成候选新版').check()
        btn('预览批次 · 27 条').click()
        btn('开始批量生成 · 27 条').wait_for()
        p.set_viewport_size(dict(width=1440,height=1370))
        shot('batch',p.locator('.batch'))
        btn('开始批量生成 · 27 条').click()
        btn('暂停').click()
        btn('继续').wait_for()
        p.goto(base+'/admin#voice');p.reload()
        btn('继续').click()
        p.wait_for_timeout(10500)
        btn('刷新进度').click()
        shot('progress')
        expect(btn('批量采用合格新版')).to_be_enabled(timeout=200000)
        assert len(sql("SELECT * FROM voice_jobs WHERE state='success'"))==27
        assert not sql('SELECT * FROM voice_jobs WHERE rev=?',ids[-1])
        assert len(sql("SELECT * FROM voice_jobs j JOIN demos d ON d.id=j.previous WHERE j.spoken=d.spoken AND j.identical=0"))==27
        p.keyboard.press('a');p.wait_for_timeout(250)
        assert p.get_by_text('播放中',exact=True).count()==1
        p.keyboard.press('b');p.wait_for_timeout(250)
        assert p.get_by_text('播放中',exact=True).count()==1
        p.keyboard.press('ArrowRight')
        p.set_viewport_size(dict(width=1440,height=1050))
        shot('compare')
        btn('批量采用合格新版').click()
        btn('回滚本批').click()
        p.get_by_text('变更 27 条',exact=False).wait_for()
        expect(btn('回滚本批')).to_have_count(0)
        assert not sql('SELECT * FROM recordings')
        (OUT/'ui-batches.json').write_text(json.dumps(dict(browser=b.version,tasks=3,trash=2,restored=1,purged=1,selected=27,voice='af_heart',old_voice='zira',matched_text=27,new=27,adopted=27,rolled_back=27)))
        b.close()
