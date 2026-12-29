"""Isolated browser validation of network repair and QR refresh."""
from test_api import ROOT,ADMIN,HEADERS,ok,publish
from dataset_browser import serve_isolated
from playwright.sync_api import sync_playwright,expect
import json
def test_qr_repair(admin,application,monkeypatch):
    from backend import main,lan,networks
    dist=ROOT/'frontend/dist-055'
    monkeypatch.setattr(main,'DIST',dist)
    status=dict(ok=False)
    def lan_status():
        return dict(verified=status['ok'],message='网络已授权，手机服务尚未启动',origin='https://test.invalid:8443')
    def repair(action):
        assert action=='repair'
        status['ok']=True
        return dict(message='手机服务已恢复')
    monkeypatch.setattr(lan,'status',lan_status)
    monkeypatch.setattr(networks,'run',repair)
    # Use the actual QR encoder with an isolated test-only invitation.
    cid,link=publish(admin,name='隔离测试任务')
    with serve_isolated(dist,application) as base,sync_playwright() as pw:
        b=pw.chromium.launch(channel='chrome',headless=True,args=['--no-proxy-server'])
        ctx=b.new_context(viewport=dict(width=1450,height=1000))
        assert ctx.request.post(base+'/api/auth/login',headers=HEADERS,data=ADMIN).ok
        p=ctx.new_page();p.set_default_timeout(9000)
        p.goto(base+'/admin#campaigns')
        p.get_by_text('隔离测试任务',exact=True).locator('xpath=ancestor::tr').get_by_role('button',name='二维码').click()
        p.get_by_text('网络已授权，手机服务尚未启动',exact=True).wait_for()
        p.screenshot(path=ROOT/'artifacts/v055/qr-before.png')
        p.get_by_role('button',name='一键修复网络').click()
        expect(p.locator('#sv-url')).to_have_value('https://test.invalid:8443'+link[4:])
        p.screenshot(path=ROOT/'artifacts/v055/qr-after.png')
        p.get_by_role('button',name='关闭').click()
        status['ok']=False
        p.get_by_text('隔离测试任务',exact=True).locator('xpath=ancestor::tr').get_by_role('button',name='二维码').click()
        p.get_by_text('网络已授权，手机服务尚未启动',exact=True).wait_for()
        status['ok']=True
        expect(p.locator('#sv-url')).to_have_value('https://test.invalid:8443'+link[4:],timeout=18000)
        (ROOT/'artifacts/v055/ui.json').write_text(json.dumps(dict(browser=b.version,manual_repair=True,automatic_refresh=True,task_path_unchanged=True)))
        b.close()
