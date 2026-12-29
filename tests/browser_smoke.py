"""Local Chrome + fake microphone. No default data access or external uploads."""
import hashlib, json, os, secrets, socket, subprocess, sys, time, uuid, sqlite3, urllib.request, wave
from pathlib import Path
from openpyxl import Workbook
from playwright.sync_api import sync_playwright

ROOT=Path(__file__).resolve().parents[1]
RUN=ROOT/'artifacts'/('chrome-'+uuid.uuid4().hex[:10])
OUT=ROOT/'artifacts/v051/screenshots'
RUN.mkdir(parents=True)
OUT.mkdir(exist_ok=True)
report={'run':RUN.name,'source':'Chromium fake microphone','screens':{},'errors':[]}
with socket.socket() as sock:
    sock.bind(('127.0.0.1',0))
    port=sock.getsockname()[1]
BASE=f'http://127.0.0.1:{port}'

def btn(p,t):
    return p.get_by_role('button',name=t,exact=True)

def watch(p):
    p.set_default_timeout(7000)
    p.on('pageerror',lambda e:report['errors'].append(str(e)))
    p.on('console',lambda c:print('chrome:',c.text[:260]) if c.type=='error' else None)
    p.on('response',lambda r:print('HTTP',r.status,r.url.split('/c/')[0]) if r.status>=400 else None)

def shot(p,name):
    p.wait_for_timeout(250)
    size=p.evaluate('() => [innerWidth,innerHeight,document.documentElement.scrollWidth]')
    report['screens'][name]=size
    p.add_style_tag(content='td p.mono {color: transparent!important;background:#9aabba;border-radius:4px}')
    p.screenshot(path=OUT/(name+'.png'),mask=[p.locator('.account:visible, #sv-url:visible, img[alt=采集任务二维码]:visible, .sv-account:visible')],mask_color='#9aabba')
    print('screen',name,size,flush=True)
    assert size[2]<=size[0], name

def play(obj):
    obj.evaluate("""async a => {
      await a.play()
      await new Promise(r=>setTimeout(r,320))
      a.pause()
      if(a.error || a.currentTime<=0) throw Error("Playback didn't advance")
    }""")

def exercise(b):
    admin=b.new_context(viewport=dict(width=1440,height=900),locale='zh-CN')
    p=admin.new_page()
    watch(p)
    p.goto(BASE+'/admin')
    btn(p,'创建管理员账号').wait_for()
    shot(p,'admin-setup')
    pw=secrets.token_urlsafe(15)
    for i,s in enumerate(['studio-test',pw,pw]):
        p.locator('form input').nth(i).fill(s)
    btn(p,'创建管理员账号').click()
    btn(p,'退出登录').click()
    p.get_by_label('用户名',exact=True).fill('studio-test')
    p.get_by_label('密码',exact=True).fill(pw)
    btn(p,'登录').click()
    p.get_by_text('管理语料库',exact=True).click()
    btn(p,'新建语料库').click()
    p.get_by_placeholder('输入语料库名称').fill('语音采集验证')
    btn(p,'创建并进入').click()
    btn(p,'导入语料').click()
    wb=Workbook()
    for row in [('朗读文本','ASR 标签','语言'),('请把触发电平设为两伏。','请把触发电平设为 2 V','中文'),('Enable channel one.',None,'英文')]:
        wb.active.append(row)
    wb.save(RUN/'check.xlsx')
    p.locator('input[type=file]').set_input_files(RUN/'check.xlsx')
    p.get_by_text('导入预览',exact=False).first.wait_for()
    shot(p,'admin-import')
    btn(p,'确认导入').click()
    btn(p,'创建采集任务').click()
    p.get_by_label('任务名称',exact=True).fill('双语指令试录')
    p.get_by_label('每人录音数量').fill('2')
    p.get_by_label('目标参与人数').fill('3')
    p.get_by_label('数据用途').select_option('train')
    btn(p,'预览任务').click()
    btn(p,'发布任务').wait_for()
    shot(p,'admin-preview')
    with p.expect_response(lambda r:r.url.endswith('/api/campaigns') and r.request.method=='POST') as pub:
        btn(p,'发布任务').click()
    assert pub.value.ok,pub.value.text()
    link=BASE+pub.value.json()['link']
    assert p.get_by_text('仅在本机预览',exact=True).get_attribute('href')==pub.value.json()['link']
    assert p.get_by_text('下载二维码',exact=True).count()==0
    shot(p,'admin-campaign')
    btn(p,'关闭').click()
    phone=b.new_context(viewport=dict(width=390,height=844),is_mobile=True,has_touch=True,locale='zh-CN')
    m=phone.new_page()
    watch(m)
    m.goto(link)
    m.get_by_role('checkbox').wait_for()
    shot(m,'mobile-join')
    m.get_by_role('checkbox').check()
    btn(m,'同意并领取任务').click()
    m.locator('summary').filter(has_text='设备信息与录音方式').first.click()
    m.locator('#capture-route').select_option('pcm')
    btn(m,'启用麦克风').click()
    for i,route in enumerate(('pcm','media')):
        btn(m,'开始录音').wait_for()
        if not m.locator('#capture-route').is_visible():m.locator('summary').filter(has_text='设备信息与录音方式').first.click()
        m.locator('#capture-route').select_option(route)
        m.locator('summary').filter(has_text='设备信息与录音方式').first.click()
        if i==0:
            m.set_viewport_size(dict(width=320,height=568))
            shot(m,'mobile-small')
            m.set_viewport_size(dict(width=390,height=844))
        btn(m,'开始录音').click()
        m.get_by_text('正在录音 · 可以开始朗读').wait_for()
        m.wait_for_timeout(1200)
        assert m.locator('.sv-level').inner_text().strip()!='0%'
        shot(m,('mobile-recording','mobile-media')[i])
        btn(m,'结束录音').click()
        btn(m,'提交并继续').wait_for()
        if i==0:
            shot(m,'mobile-review')
            m.reload()
            btn(m,'重试提交').wait_for()
        play(m.locator('audio:visible').first)
        with m.expect_response(lambda r:r.url.endswith('/upload'),timeout=20000) as receipt:
            btn(m,'重试提交' if i==0 else '提交并继续').click()
        assert receipt.value.ok,receipt.value.text()
        assert receipt.value.json()['current']
        if i==0 and btn(m,'启用麦克风').count():
            btn(m,'启用麦克风').click()
        elif i==0:
            m.get_by_text('Enable channel one.',exact=True).first.wait_for()
            if btn(m,'启用麦克风').count():btn(m,'启用麦克风').click()
    m.get_by_text('录音已全部上传').wait_for()
    btn(m,'查看任务记录').click()
    play(m.locator('dialog audio').first)
    shot(m,'mobile-history')
    p.locator('a[href="#home"]').first.click()
    p.get_by_text('双语指令试录',exact=True).first.wait_for()
    shot(p,'admin-overview')
    p.locator('a[href="#recordings"]').first.click()
    btn(p,'试听与下载').first.wait_for()
    shot(p,'admin-recordings')
    rows=p.request.get(BASE+'/api/recordings').json()
    assert len(rows)==2
    assert {r['candidate_label'] for r in rows}=={'请把触发电平设为 2 V','Enable channel one.'}
    assert {r['route'] for r in rows}=={'pcm','mediarecorder'}
    report['recordings']=[]
    for i,r in enumerate(rows):
        p.locator('button[title="'+r['id']+'"]').click()
        p.locator('dialog audio').first.wait_for()
        if i==0:
            p.locator('dialog canvas').wait_for()
            shot(p,'admin-audio')
        for j,kind in enumerate(['raw','standard']):
            play(p.locator('dialog audio').nth(j))
            with p.expect_download() as dl:
                p.locator('dialog a[download]').nth(j).click()
            path=RUN/dl.value.suggested_filename
            dl.value.save_as(path)
            assert hashlib.sha256(path.read_bytes()).hexdigest()==r[kind]['sha256']
            if kind=='standard':
                with wave.open(str(path)) as w:
                    assert (w.getframerate(),w.getnchannels(),w.getsampwidth())==(16000,1,2)
        report['recordings'].append({k:r[k] for k in ('id','raw','standard','route','device_json','label_status')})
        p.locator('dialog canvas').wait_for()
        p.locator('dialog canvas').click(position={'x':65,'y':24})
        btn_ab=p.get_by_text('同位置切换到',exact=False).first
        btn_ab.click()
        p.wait_for_timeout(150)
        assert p.locator('dialog audio').first.evaluate('a=>a.currentTime>0 && !a.paused')
        with p.expect_response(lambda r:'/api/review/' in r.url and r.request.method=='POST') as rr:
            btn(p,'朗读正确并确认候选').click()
        assert rr.value.ok,rr.value.text()
        assert rr.value.json()['training_label']==r['candidate_label']
        btn(p,'关闭').click()
    p.locator('a[href="#datasets"]').first.click()
    with p.expect_response(lambda r:r.url.endswith('/api/datasets') and r.request.method=='POST',timeout=20000) as result:
        btn(p,'生成并校验').click()
    assert result.value.ok,result.value.text()
    info=result.value.json()
    assert info['published'] and info['report']['verified']
    report['dataset_members']=info['report']['included']
    assert report['dataset_members']==2
    shot(p,'admin-export')
    assert not report['errors'],report['errors']
    with sqlite3.connect(RUN/'data/studio.sqlite3') as c:
        assert c.execute('pragma integrity_check').fetchone()[0]=='ok' and not c.execute('pragma foreign_key_check').fetchall()

if __name__=='__main__':
    print('Testing',RUN,flush=True)
    with (RUN/'server.log').open('w') as log:
        launch="""import os,uvicorn
from backend import db
if os.getenv('STUDIO_SMOKE_DIST'):
    db.DIST=db.ROOT/'frontend'/os.environ['STUDIO_SMOKE_DIST']
uvicorn.run('backend.main:app',host='127.0.0.1',port=int(os.environ['SV_TEST_PORT']),access_log=False)"""
        os.environ['SV_TEST_PORT']=str(port)
        server=subprocess.Popen([sys.executable,'-B','-c',launch],cwd=ROOT,
            stdout=log,stderr=log,env=dict(os.environ,SCOPEVOICE_DATA_DIR=str(RUN/'data'),SCOPEVOICE_PUBLIC_ORIGIN=BASE),
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        try:
            for _ in range(80):
                try:
                    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(BASE+'/api/health',timeout=.5) as r:
                        if json.load(r)['ok']:break
                except OSError:time.sleep(.1)
            assert server.poll() is None
            with sync_playwright() as pw:
                import math, array
                with wave.open(str(RUN/'signal.wav'),'wb') as wavefile:
                    wavefile.setparams((1,2,48000,0,'NONE',''))
                    wavefile.writeframes(array.array('h',(int(8000*(1+.45*math.cos(i/1300))*math.sin(i*.029+math.sin(i*.001)*3)) for i in range(48000*4))).tobytes())
                b=pw.chromium.launch(channel='chrome',headless=True,args=['--use-fake-device-for-media-stream','--use-fake-ui-for-media-stream','--use-file-for-fake-audio-capture='+str(RUN/'signal.wav'),'--disable-background-networking'])
                report['chrome']=b.version
                try:
                    exercise(b)
                except Exception:
                    for idx,ctx in enumerate(b.contexts):
                        for page in ctx.pages:
                            page.screenshot(path=RUN/f'failure-{idx}.png',mask=[page.locator('.account,.mono,#sv-url,img,details')])
                            print(page.locator('body').inner_text()[:650])
                    raise
                finally:b.close()
            report['result']='PASS'
            (ROOT/'artifacts/v051/browser.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
            print('PASS',report['chrome'])
        finally:
            if server.poll() is None:server.terminate()
            server.wait(10)
