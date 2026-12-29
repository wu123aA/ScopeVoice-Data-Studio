"""Isolated Chromium synthetic microphone, never touches the running service or user profile."""
import hashlib, io, json, os, secrets, socket, subprocess, sys, tempfile, time, urllib.request, wave
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'artifacts/v051'
OUT.mkdir(exist_ok=True,parents=True)
BASELINE='--baseline' in sys.argv
DIST=ROOT/'frontend'/('dist' if BASELINE else 'dist-v051')
assert (DIST/'index.html').is_file()
with socket.socket() as s:
    s.bind(('127.0.0.1',0))
    port=s.getsockname()[1]
BASE=f'http://127.0.0.1:{port}'
report={'input':'Chromium synthetic microphone, no real speech','tests':{},'takes':[],'hardware':'NOT RUN','listening':'NOT RUN'}
def button(p,name):
    return p.get_by_role('button',name=name,exact=True)

def ok(r):
    assert r.ok,(r.status,r.text()[:120])
    return r.json()

def init(b):
    global admin,corpus
    admin=b.new_context(base_url=BASE,extra_http_headers={'X-ScopeVoice':'1'}).request
    ok(admin.post('/api/auth/setup',data=dict(username='isolated',password=secrets.token_hex(20))))
    corpus=ok(admin.post('/api/corpora',data={'name':'录音技术验证'}))['id']
    prompts=['AC','DC','FFT','MOSI / MISO','设置为 −2.5 mV','将 Trigger Level 设置为 500 mV',
        'Set the vertical scale of channel one to five hundred millivolts per division and acquire a single waveform.']
    prompts+=[f'测试指令 {i+1}' for i in range(len(prompts),20)]
    csv='朗读文本,ASR\n'+'\n'.join(t+','+('将 Trigger Level 设置为五百毫伏' if i==5 else '') for i,t in enumerate(prompts))
    pre=ok(admin.post('/api/imports/preview',multipart={'header':'true','file':dict(name='test.csv',mimeType='text/csv',buffer=csv.encode('utf-8-sig'))}))
    ok(admin.post(f'/api/corpora/{corpus}/import',data={'token':pre['token'],'mapping':{'text':0,'asr':1}}))

def start(b,mode='normal',n=2,allocation='sequence',trial=True):
    task=ok(admin.post('/api/campaigns',data=dict(name='指令采集验证',kind='read',mode=mode,allocation=allocation,corpus_id=corpus,per_person=n,
         target_people=5,allow_retake=True,allow_skip=True,allow_trial=trial,min_seconds=.2,max_seconds=10)))
    p=b.new_page(viewport={'width':390,'height':844},is_mobile=True,has_touch=True,locale='zh-CN')
    p.set_default_timeout(12000)
    p.goto(BASE+task['link'])
    p.get_by_role('checkbox').check()
    button(p,'同意并领取任务').click()
    button(p,'启用麦克风').wait_for()
    return p,task['id']

def take(p,route,ms):
    if button(p,'启用麦克风').count():button(p,'启用麦克风').click()
    button(p,'开始录音').wait_for()
    if not p.locator('#capture-route').is_visible():p.locator('summary').filter(has_text='设备信息与录音方式').first.click()
    p.locator('#capture-route').select_option(route)
    if not BASELINE:p.locator('summary').filter(has_text='设备信息与录音方式').first.click()
    button(p,'开始录音').click()
    p.get_by_text('正在录音 · 可以开始朗读').wait_for()
    p.wait_for_timeout(ms)
    button(p,'结束录音').click()

def baseline(b):
    p,cid=start(b)
    for route in ('pcm','media'):
        take(p,route,2830)
        button(p,'提交并继续').wait_for()
        duration=p.locator('time').inner_text()
        local=p.locator('audio:visible').first.evaluate("""async a=>{
          const q=await new Promise(resolve=>{const r=indexedDB.open('scopevoice-capture');r.onsuccess=()=>resolve(r.result)})
          const d=await new Promise(resolve=>{const r=q.transaction('drafts').objectStore('drafts').getAll();r.onsuccess=()=>resolve(r.result[0])})
          const b=await d.audio.arrayBuffer();q.close()
          return {size:b.byteLength,sha256:Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',b)),v=>v.toString(16).padStart(2,'0')).join('')}
        }""")
        with p.expect_response(lambda r:r.url.endswith('/upload')) as response:
            button(p,'提交并继续').click()
        receipt=ok(response.value)
        row=next(r for r in ok(admin.get('/api/recordings?campaign_id='+cid)) if r['id']==receipt['recording_id'])
        assert receipt['sha256']==local['sha256']==row['raw']['sha256']
        report['takes'].append(dict(route=route,shown=duration,raw_duration=row['raw']['duration'],**local))
        p.wait_for_timeout(300)
    print(report['takes'],flush=True)


# Instrument the isolated browser's request boundary before any retry. No invitation URL or identity is logged.
PROBE="""()=>{
  window.sent=[]
  const original=window.fetch.bind(window)
  window.fetch=async(url,opts)=>{
    if (typeof url!=='string'||!url.endsWith('/upload'))return original(url,opts)
    const form=opts.body
    const file=form.get('file')
    const bytes=await file.arrayBuffer()
    const sha=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)),v=>v.toString(16).padStart(2,'0')).join('')
    const row={sha,size:file.size}
    for (const k of ['recording_id','upload_id','assignment_id','take_no']) row[k]=form.get(k)
    window.sent.push(row)
    const r=await original(url,opts)
    row.code=r.status
    if(r.ok) row.receipt=await r.clone().json()
    return r
  }
}"""
def observe(p):
    p.add_init_script('('+PROBE+')()')
    p.evaluate(PROBE)

def local_rows(p):
    return p.evaluate("""async ()=>{
      const q=await new Promise(resolve=>{const r=indexedDB.open('scopevoice-capture');r.onsuccess=()=>resolve(r.result)})
      const ds=await new Promise(resolve=>{const r=q.transaction('drafts').objectStore('drafts').getAll();r.onsuccess=()=>resolve(r.result)})
      q.close()
      return Promise.all(ds.map(async d=>({assignment_id:d.assignment,upload_id:d.upload,recording_id:d.recording,take_no:d.number,
        sha:Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',await d.audio.arrayBuffer())),v=>v.toString(16).padStart(2,'0')).join('')})))
    }""")

def rows(cid):
    return ok(admin.get('/api/recordings?campaign_id='+cid))

def check_all(p,cid,route,expected):
    data=rows(cid)
    assert len(data)==expected,(len(data),expected)
    assert len({r['assignment_id'] for r in data})==expected
    sent=p.evaluate('window.sent')
    assert len(sent)==expected
    for record in data:
        rid=record['id']
        req=next(row for row in sent if row['recording_id']==rid)
        assert req['receipt']['recording_id']==rid
        assert req['upload_id']==record['upload_id']
        assert req['assignment_id']==record['assignment_id']
        assert int(req['take_no'])==record['take_no']==1
        assert record['route']==('pcm' if route=='pcm' else 'mediarecorder')
        meta=json.loads(record['device_json']) if isinstance(record['device_json'],str) else record['device_json']
        assert req['sha']==meta['local_sha256']==record['raw']['sha256']==req['receipt']['sha256']
        assert req['size']==record['raw']['size']
        assert meta['requested']['autoGainControl'] is False
        assert set(meta['requested'])==set(meta['actual'])
        for kind in ('raw','standard'):
            f=admin.get('/api/recordings/'+rid+'/'+kind+'?download=true')
            assert f.ok and hashlib.sha256(f.body()).hexdigest()==record[kind]['sha256']
            if kind=='standard' or route=='pcm':
                with wave.open(io.BytesIO(f.body())) as wav:
                    if kind=='standard':assert (wav.getframerate(),wav.getnchannels(),wav.getsampwidth())==(16000,1,2)
                    else:assert wav.getnframes()==meta['pcm_frames'] and wav.getframerate()==meta['context_rate']
                    assert abs(wav.getnframes()/wav.getframerate()-record[kind]['duration'])<.0001
        events=meta['timing_ms']
        stamps=[events[k] for k in ('start_requested','recorder_started','read_allowed','stop_requested','last_data','packaged')]
        assert stamps==sorted(stamps),stamps
        delta=meta['file_seconds']-record['raw']['duration']
        assert abs(delta)<(.0001 if route=='pcm' else .065),(delta,route)
        report['takes'].append(dict(route=route,timing_ms=events,requested=meta['requested'],actual=meta['actual'],codec=record['raw']['codec'],rate=record['raw']['sample_rate'],channels=record['raw']['channels'],local_seconds=meta['file_seconds'],
          timer_seconds=meta['timer_seconds'],raw_seconds=record['raw']['duration'],standard_seconds=record['standard']['duration'],
          raw_hash=record['raw']['sha256'],standard_hash=record['standard']['sha256'],bytes=req['size'],
          identity_checked=True,local_hash_checked=True,assignment_checked=True,take_no_checked=True))
    trigger=[r for r in data if r['prompt_text']=='将 Trigger Level 设置为 500 mV']
    if expected>=6:assert len(trigger)==1 and trigger[0]['candidate_label']=='将 Trigger Level 设置为五百毫伏'

def shot(p,name):
    p.wait_for_timeout(100)
    size=p.evaluate('()=>[innerWidth,innerHeight,document.documentElement.scrollWidth]')
    assert size[2]<=size[0],size
    p.screenshot(path=OUT/('capture-'+name+'.png'))
    report.setdefault('screens',{})[name]=size

def replay(p,cid):
    rec=rows(cid)[0]
    blob=admin.get('/api/recordings/'+rec['id']+'/raw').body()
    def make(n):
        return dict(recording_id=secrets.token_hex(16),upload_id=secrets.token_hex(16),assignment_id=rec['assignment_id'],
                    take_no=str(n),recorded_at=rec['recorded_at'],route=rec['route'],file=dict(name='take.wav',mimeType='audio/wav',buffer=blob))
    def send(data):
        return ok(p.request.post(BASE+'/api'+p.url[len(BASE):]+'/upload',multipart=data,headers={'X-ScopeVoice':'1'}))
    earlier,later=make(2),make(3)
    assert send(later)['current'] and not send(earlier)['current'] and not send(earlier)['current']
    now=rows(cid)
    assert len(now)==5 and len([r for r in now if r['is_current']])==3
    assert next(r for r in now if r['assignment_id']==rec['assignment_id'] and r['is_current'])['id']==later['recording_id']
    report['tests']['A05_out_of_order_T03_T02_idempotent']='PASS'

def offline(b):
    p,cid=start(b,'quick',3)
    observe(p)
    p.wait_for_function('()=>Boolean(navigator.serviceWorker.controller)')
    # Load the audio worklet while online. Then disable the entire browser network.
    button(p,'启用麦克风').click()
    button(p,'开始录音').wait_for()
    p.context.set_offline(True)
    for i in range(3):
        take(p,'pcm',400)
        p.get_by_text(f'待上传 {i+1}',exact=False).first.wait_for()
    p.get_by_text('已保存到本机，等待同步').wait_for()
    shot(p,'offline')
    drafts=local_rows(p)
    assert len(drafts)==3 and not rows(cid)
    p.reload()
    p.get_by_role('heading',name='等待网络恢复').wait_for()
    p.context.set_offline(False)
    p.get_by_text('录音已全部上传').wait_for(timeout=35000)
    check_all(p,cid,'pcm',3)
    assert not local_rows(p)
    for d in drafts:
        sent=next(r for r in p.evaluate('window.sent') if r['recording_id']==d['recording_id'])
        assert all(str(d[k])==str(sent[k]) for k in d)
    report['tests']['A05_offline_refresh_reconnect']='PASS 3/3'
    replay(p,cid)
    p.close()

def no_space(b):
    p,cid=start(b,'quick',2)
    p.evaluate("""()=>{
      const add=IDBObjectStore.prototype.add
      IDBObjectStore.prototype.add=function(...args){
         IDBObjectStore.prototype.add=add
         throw new DOMException('Synthetic quota failure','QuotaExceededError')
      }
    }""")
    take(p,'pcm',400)
    button(p,'重试本机保存').wait_for()
    assert p.locator('.sv-reading h1').inner_text()=='AC'
    assert not local_rows(p) and not rows(cid)
    shot(p,'storage-failure')
    button(p,'重试本机保存').click()
    p.get_by_text('DC',exact=True).first.wait_for()
    p.get_by_text('已接收 1 条',exact=False).first.wait_for()
    assert len(rows(cid))==1
    report['tests']['A05_quota_failure_stays_then_retries']='PASS'
    p.close()

def continuous(b,route):
    p,cid=start(b,'quick',20)
    observe(p)
    for i in range(20):
        take(p,route,2800 if i==6 else 1150 if i in (3,4,5) else 390)
        if i<19:p.locator('.sv-mark').get_by_text(f'第 {i+2} 条',exact=False).wait_for()
    p.get_by_text('录音已全部上传').wait_for(timeout=40000)
    check_all(p,cid,route,20)
    assert not local_rows(p)
    report['tests']['synthetic_continuous_'+route]='PASS 20/20'
    print('PASS continuous',route,flush=True)
    p.close()


def standard(b):
    p,cid=start(b)
    observe(p)
    p.set_viewport_size(dict(width=320,height=568))
    for i,route in enumerate(('pcm','media')):
        take(p,route,2830)
        button(p,'提交并继续').wait_for()
        if i==0:
            shot(p,'small-review')
            # Simulate a v0.1 stored draft with button duration only. Keep its identifiers unchanged.
            p.evaluate("""async ()=>{
              const db=await new Promise(resolve=>{const r=indexedDB.open('scopevoice-capture');r.onsuccess=()=>resolve(r.result)})
              const tx=db.transaction('drafts','readwrite'), store=tx.objectStore('drafts'), req=store.getAll()
              req.onsuccess=()=>{const d=req.result[0];delete d.meta.file_seconds;delete d.auto;d.elapsed=.123;store.put(d)}
              await new Promise(resolve=>tx.oncomplete=resolve)
              db.close()
            }""")
            p.reload()
            button(p,'重试提交').wait_for()
            assert float(p.locator('time').inner_text().split()[0])>2.8
            p.set_viewport_size(dict(width=390,height=844))
        shown=p.locator('time').inner_text()
        with p.expect_response(lambda r:r.url.endswith('/upload')) as response:
            button(p,'重试提交' if i==0 else '提交并继续').click()
        receipt=ok(response.value)
        row=next(r for r in rows(cid) if r['id']==receipt['recording_id'])
        meta=json.loads(row['device_json']) if isinstance(row['device_json'],str) else row['device_json']
        assert abs(float(shown.split()[0])-meta['file_seconds'])<=.0051
        report['tests']['standard_'+route]=dict(result='PASS',shown=shown,raw=row['raw']['duration'],timer=meta['timer_seconds'])
        if i==0:p.locator('.sv-reading').get_by_text('DC',exact=True).wait_for()
    p.get_by_text('录音已全部上传').wait_for()
    p.close()

def diagnostics(b):
    p=b.new_page(viewport={'width':390,'height':844},is_mobile=True,has_touch=True)
    p.set_default_timeout(10000)
    p.goto(BASE+'/check-device')
    button(p,'启用麦克风').click()
    button(p,'开始试录').click()
    button(p,'结束试录').wait_for()
    p.wait_for_timeout(550)
    button(p,'结束试录').click()
    p.locator('audio').wait_for()
    shot(p,'device')
    p.locator('audio').evaluate('async a=>{await a.play();await new Promise(r=>setTimeout(r,250));a.pause();if(!a.currentTime)throw Error("play")}')
    p.close()
    report['tests']['diagnostics_local_playback']='PASS'

def release_reclaim(b):
    p,cid=start(b,'quick',2,allocation='balanced',trial=False)
    button(p,'任务记录').click()
    button(p,'释放名额').first.click()
    p.locator('.sv-reading').get_by_text('DC',exact=True).wait_for()
    button(p,'任务记录').click()
    button(p,'重新领取').first.click()
    p.locator('.sv-reading').get_by_text('AC',exact=True).wait_for()
    button(p,'启用麦克风').click()
    button(p,'开始录音').wait_for()
    assert not button(p,'试录').count()
    button(p,'跳过').click()
    p.locator('.sv-reading').get_by_text('DC',exact=True).wait_for()
    assert not rows(cid)
    report['tests']['release_reclaim_skip_disabled_trial']='PASS'
    p.close()

def retry(b):
    p,cid=start(b,'quick',1)
    observe(p)
    p.route('**/upload',lambda route:route.fulfill(status=503,json={'detail':'模拟服务器暂时不可用'}))
    take(p,'pcm',450)
    p.get_by_text('失败 1',exact=False).first.wait_for(timeout=18000)
    assert len(local_rows(p))==1 and not rows(cid)
    p.unroute('**/upload')
    button(p,'继续同步').click()
    p.get_by_text('录音已全部上传').wait_for()
    sent=p.evaluate('window.sent')
    assert len(sent)==4 and len(rows(cid))==1
    for key in ('recording_id','upload_id','assignment_id','take_no','sha'):
        assert len({r[key] for r in sent})==1
    report['tests']['retry_3_503_then_resume_same_id']='PASS'
    p.close()

def interruptions(b):
    p,cid=start(b,'quick',2)
    p.evaluate("""()=>{
        const original=navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices)
        window.trackInput=async s=>{const stream=await original(s);window.testTrack=stream.getAudioTracks()[0];return stream}
        navigator.mediaDevices.getUserMedia=async()=>{throw new DOMException('denied','NotAllowedError')}
    }""")
    button(p,'启用麦克风').click()
    p.get_by_text('麦克风权限未开启',exact=False).wait_for()
    assert not rows(cid)
    p.evaluate('()=>{navigator.mediaDevices.getUserMedia=window.trackInput}')
    button(p,'启用麦克风').click()
    button(p,'开始录音').wait_for()
    button(p,'开始录音').evaluate('(b)=>{b.click();b.click()}')
    p.get_by_text('正在录音 · 可以开始朗读').wait_for()
    assert button(p,'任务记录').is_disabled()
    button(p,'结束录音').evaluate('(b)=>{b.click();b.click()}')
    assert button(p,'结束录音').count()==1
    p.wait_for_timeout(470)
    p.evaluate("()=>{Object.defineProperty(document,'hidden',{configurable:true,value:true});document.dispatchEvent(new Event('visibilitychange'))}")
    button(p,'提交并继续').wait_for()
    p.wait_for_timeout(200)
    assert len(local_rows(p))==1 and not rows(cid)
    assert p.locator('button',has_text='生成本人恢复码').is_disabled()
    p.evaluate("()=>{delete document.hidden;document.dispatchEvent(new Event('visibilitychange'))}")
    p.on('dialog',lambda d:d.accept())
    button(p,'重录').click()
    button(p,'启用麦克风').click()
    button(p,'开始录音').click()
    p.get_by_text('正在录音 · 可以开始朗读').wait_for()
    p.wait_for_timeout(450)
    p.evaluate("()=>window.testTrack.dispatchEvent(new Event('mute'))")
    p.get_by_text('麦克风输入被中断',exact=False).wait_for()
    button(p,'启用麦克风').wait_for()
    assert not local_rows(p) and not rows(cid)
    p.close()
    report['tests']['denial_double_tap_hidden_mute']='PASS simulated events, no auto submit'

def transfer(b):
    p,cid=start(b,'normal',2)
    take(p,'pcm',490)
    button(p,'提交并继续').click()
    p.locator('.sv-reading').get_by_text('DC',exact=True).wait_for()
    p.get_by_text('切换浏览器或恢复进度',exact=True).click()
    button(p,'生成本人恢复码').click()
    code=p.locator('details strong').first.inner_text()
    to=b.new_page(viewport={'width':320,'height':568},is_mobile=True,has_touch=True,user_agent='Android Mobile MicroMessenger/8.0 simulated')
    to.goto(p.url)
    to.get_by_text('微信无法录音？用系统浏览器继续',exact=True).wait_for()
    to.get_by_label('一次性恢复码').fill(code)
    button(to,'恢复本人进度').click()
    to.locator('.sv-reading').get_by_text('DC',exact=True).wait_for()
    assert len(rows(cid))==1
    assert to.evaluate('document.documentElement.scrollWidth<=innerWidth')
    p.reload()
    button(p,'同意并领取任务').wait_for()
    p.close();to.close()
    report['tests']['new_context_progress_and_old_session_invalidated']='PASS simulated WeChat UA'

def verify(b):
    for name,fn in [('interruptions',interruptions),('transfer',transfer),('device',diagnostics),('release',release_reclaim),('retry',retry),('standard',standard),('offline',offline),('quota',no_space),('pcm',lambda b:continuous(b,'pcm')),('media',lambda b:continuous(b,'media'))]:
        if len(sys.argv)>1 and name not in sys.argv[1:]:continue
        print('Running',name,flush=True)
        fn(b)


def main():
    launch="""import os,uvicorn
from pathlib import Path
import backend.db as db
assert db.DATA == Path(os.environ['SCOPEVOICE_DATA_DIR']) and not db.DB.exists()
db.DIST=Path(os.environ['CAPTURE_DIST'])
from backend.main import app
uvicorn.run(app,host='127.0.0.1',port=int(os.environ['CAPTURE_PORT']),access_log=False)
"""
    with tempfile.TemporaryDirectory(prefix='capture-',dir=OUT) as folder:
        env=dict(os.environ,SCOPEVOICE_DATA_DIR=str(Path(folder)/'testdb'),SCOPEVOICE_PUBLIC_ORIGIN=BASE,CAPTURE_DIST=str(DIST),CAPTURE_PORT=str(port))
        server=subprocess.Popen([sys.executable,'-B','-c',launch],cwd=ROOT,env=env,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        try:
            for _ in range(100):
                try:
                    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(BASE+'/api/health',timeout=.5) as r:
                        if json.load(r)['ok']:break
                except OSError:time.sleep(.1)
            assert server.poll() is None
            with sync_playwright() as pw:
                b=pw.chromium.launch(channel='chrome',headless=True,args=['--disable-background-networking','--use-fake-device-for-media-stream','--use-fake-ui-for-media-stream'])
                report['browser']=b.version
                try:
                    init(b)
                    (baseline if BASELINE else verify)(b)
                finally:b.close()
            report['result']='PASS'
            (OUT/('capture-baseline.json' if BASELINE else 'capture.json' if len(sys.argv)==1 else 'capture-partial.json')).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
            print('PASS',report['tests'])
        finally:
            if server.poll() is None:server.terminate()
            server.wait(15)

if __name__=='__main__':main()
