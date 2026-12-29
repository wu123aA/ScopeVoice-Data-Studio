"""Only temporary loopback data. Do not print invitation URLs or record microphone input."""
from test_api import ROOT,TEST_DATA,ADMIN,HEADERS,ok,items,corpus,commit,preview,sheet,publish,sql
from dataset_browser import serve_isolated
from examples_v052 import samples,OUT,opts
from playwright.sync_api import sync_playwright,expect
import json,base64,io
from PIL import Image
import zxingcpp
from urllib.parse import urlsplit

def test_guide(admin,application,monkeypatch):
    from backend import main,lan
    dist=ROOT/'frontend/dist-055'
    monkeypatch.setattr(main,'DIST',dist)
    cid=corpus(admin)
    commit(admin,cid,preview(admin,sheet(('朗读文本','语言'),*((t,'en') for t,_ in samples[:6]))))
    for n,x in enumerate(items(admin,cid)):
        v=ok(admin.post('/api/demos/upload',files={'file':('sample.wav',(OUT/f'audio/{n+1}.wav').read_bytes())},data=dict(revision_id=x['revision_id'],spoken=samples[n][1])))
        ok(admin.post('/api/demos/'+v['id']+'/confirm',json={}))
    _,link=publish(admin,cid,name='示波器英文指令',per_person=6,mode='quick')
    _,missing=publish(admin,cid,name='无音色测试',demo=dict(local=True,overrides={items(admin,cid)[0]['revision_id']:'Please read this entire sentence.'}))
    origin='https://scopevoice.invalid:8443'  # Never couple isolated QR / fake-microphone checks to live DNS or DHCP.
    monkeypatch.setattr(lan,'status',lambda:dict(verified=True,origin=origin,message='test'))
    with serve_isolated(dist,application) as base,sync_playwright() as pw:
        b=pw.chromium.launch(channel='chrome',headless=True,args=['--no-proxy-server','--use-fake-device-for-media-stream','--use-fake-ui-for-media-stream','--disable-background-networking'])
        ctx=b.new_context(viewport=dict(width=1410,height=1020),permissions=['clipboard-read','clipboard-write'])
        assert ctx.request.post(base+'/api/auth/login',headers=HEADERS,data=ADMIN).ok
        p=ctx.new_page()
        p.set_default_timeout(5700)
        p.goto(base+'/admin#campaigns')
        p.get_by_text('示波器英文指令',exact=True).locator('xpath=ancestor::tr').get_by_text('二维码',exact=True).click()
        src=p.locator('img[alt="采集任务二维码"]').get_attribute('src')
        png=base64.b64decode(src.split(',')[1])
        decoded=zxingcpp.read_barcode(Image.open(io.BytesIO(png))).text
        p.get_by_text('复制链接',exact=True).click()
        p.get_by_text('已复制',exact=True).wait_for()
        assert decoded==p.locator('#sv-url').input_value()==p.evaluate('navigator.clipboard.readText()')==origin+link[4:]
        assert urlsplit(decoded).query==urlsplit(decoded).fragment==''
        p.get_by_role('button',name='关闭',exact=True).click()
        p.get_by_role('button',name='创建采集任务').click()
        p.locator('.examples summary').first.click()
        p.locator('.examples audio').wait_for()
        p.locator('.examples').scroll_into_view_if_needed()
        p.wait_for_timeout(300)
        p.set_viewport_size(dict(width=1410,height=1580))
        p.locator('.examples').scroll_into_view_if_needed()
        p.locator('.examples').screenshot(path=OUT/'management.png')
        p.close()
        mobile=b.new_context(viewport={'width':390,'height':844},is_mobile=True,has_touch=True)
        p=mobile.new_page()
        p.set_default_timeout(6500)
        p.on('pageerror',lambda e:print(type(e).__name__))
        def btn(name):return p.get_by_role('button',name=name,exact=True)
        def enter(link):
            res=p.goto(base+link[4:])
            assert res.status==200 and p.url==base+link[4:] and not res.request.redirected_from
            p.get_by_role('checkbox').check()
            btn('同意并领取任务').click()
            btn('启用麦克风').wait_for()
        enter(link)
        btn('整句读法').click()
        p.screenshot(path=OUT/'phone.png',full_page=True)
        assert p.evaluate('document.documentElement.scrollWidth')<=390
        btn('启用麦克风').click()
        btn('开始录音').wait_for()
        p.locator('.guide .play').evaluate('(button)=>{button.click();button.click()}')
        expect(btn('开始录音')).to_be_enabled()
        p.locator('.guide .play').click()
        p.get_by_text('正在示范，请先听完').wait_for()
        assert btn('开始录音').is_disabled() and btn('试录').is_disabled()
        p.screenshot(path=OUT/'playing.png',full_page=True)
        btn('停止示范').click()
        assert btn('开始录音').is_disabled()
        expect(btn('开始录音')).to_be_enabled()
        btn('慢速 0.8×').click()
        btn('再听一遍').click()
        p.get_by_text('示范结束，准备好后点开始录音').wait_for()
        assert not sql('SELECT * FROM recordings')
        btn('开始录音').click()
        p.get_by_text('正在录音 · 可以开始朗读').wait_for()
        assert btn('再听一遍').is_disabled()
        p.wait_for_timeout(1060)
        with p.expect_response(lambda r:r.url.endswith('/upload')) as res:btn('结束录音').click()
        assert res.value.ok
        p.get_by_role('heading',name=samples[1][0],exact=True).wait_for()
        btn('听整句').wait_for()
        p.wait_for_timeout(400)
        r,=sql('select * from demo_attempt')
        assert r['demo_state']=='full' and r['demo_count']==2 and r['demo_completed']==1 and r['demo_ever']
        assert len(sql('select * from demo_heard'))==1
        p.route('**/demo/*',lambda route:route.abort())
        btn('听整句').click()
        p.get_by_text('示范不可用',exact=False).wait_for()
        expect(btn('开始录音')).to_be_enabled()
        p.add_init_script('Object.defineProperty(window,"speechSynthesis",{value:undefined})')
        enter(missing)
        btn('听整句').click()
        p.get_by_text('示范不可用',exact=False).wait_for()
        expect(btn('启用麦克风')).to_be_enabled()
        (OUT/'browser.json').write_text(json.dumps(dict(chrome=b.version,viewport=390,real_phone=False,synthetic_microphone=True,
              qr_matches_clipboard=True,query=False,fragment=False,redirects=0,isolated_task=True,played=2,completed=1,stopped=1,normal_and_slow=True,
              recording_interlock=True,quick_next=True,upload=1,no_voice_recovered=True,network_error_recovered=True),indent=2))
        b.close()
