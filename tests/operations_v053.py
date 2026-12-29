from test_api import (ok,sql,ADMIN,ROOT,TEST_DATA,HEADERS,corpus,preview,sheet,commit,items,publish,join,record,upload_fields,send,tone)
from test_datasets import review,package
import json,time,threading,sqlite3,hashlib
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
from fastapi.testclient import TestClient
OUT=ROOT/'artifacts/v053'
def action(a,op,ids):
    payload=dict(action=op,ids=ids,request_id=uuid4().hex,confirm='彻底删除')
    r=ok(a.post('/api/trash/apply',json=payload))
    assert ok(a.post('/api/trash/apply',json=payload))==r
    return r
def ended(a):
    cid,l=publish(a,name='试采 · 副本')
    join(a,l)
    ok(a.post('/api/campaigns/'+cid+'/state',json=dict(status='ended')))
    return cid,l
def test_trash(admin,application):
    a=admin
    samples=[ended(a) for _ in range(3)]
    (first,u),(second,v),(third,w)=samples
    assert all(x['people']==1 and not x['takes'] for x in ok(a.post('/api/trash/preview',json={'ids':[first,second]})))
    with TestClient(application,headers=HEADERS) as outsider:
        assert outsider.get('/api/trash').status_code in (401,403)
    action(a,'trash',[first,second])
    assert a.get(u).status_code==410
    assert ok(a.get(w))['status']=='ended'
    assert {x['id'] for x in ok(a.get('/api/trash'))}=={first,second}
    assert a.post('/api/trash/apply',json=dict(action='purge',ids=[second],request_id=uuid4().hex)).status_code==400
    action(a,'purge',[second])
    assert not sql("select * from campaigns where id=?",second)
    assert sql("select * from retained_consents where campaign_id=?",second)
    assert not sql("select * from consents where campaign_id=?",second)
    action(a,'restore',[first])
    r=next(t for t in ok(a.get('/api/campaigns')) if t['id']==first)
    assert not r['link'] and r['status']=='paused' and r['participant_count']==1
    t=ok(a.post('/api/campaigns/'+first+'/state',json={'status':'open'}))
    assert '/api'+t['link']!=u and a.get(u).status_code==410 and a.get('/api'+t['link']).status_code==200
def test_protect(admin,application):
    a=admin;cid,url=publish(a,purpose='train')
    rid=record(a,url,1903)
    review(a,rid,'do not change')
    path,report,data=package(a,[cid])
    before=sql('SELECT * FROM annotations WHERE recording_id=?',rid)
    action(a,'trash',[cid])
    assert '仅回收' in action(a,'purge',[cid])[0]['message']
    assert a.get(path+'/download').content==data
    action(a,'restore',[cid])
    assert sql('SELECT * FROM annotations WHERE recording_id=?',rid)==before
    assert a.get(path+'/download').content==data
def test_race(admin,monkeypatch):
    from backend import audio
    a=admin;cid,url=publish(a)
    member=join(a,url);fields=upload_fields(member)
    entered=threading.Event();proceed=threading.Event()
    orig=audio.prepare
    def delayed(*args):
        entered.set();proceed.wait(8)
        return orig(*args)
    monkeypatch.setattr(audio,'prepare',delayed)
    with ThreadPoolExecutor(1) as pool:
        task=pool.submit(send,a,url,fields,tone(875))
        assert entered.wait(4)
        assert '处理中' in action(a,'trash',[cid])[0]['message']
        proceed.set()
        ok(task.result())
    action(a,'trash',[cid])
    assert send(a,url,fields,tone(875)).status_code==410
    assert len(sql('select id from audio_assets where recording_id=?',fields['recording_id']))==2

def lib(a,n=28,matched=False):
    cid=corpus(a)
    commit(a,cid,preview(a,sheet(('朗读文本','语言'),*((('Enable output channel '+str(i)+'.' if i<n-1 else 'Unselected.'),'en') for i in range(n)))))
    ids=[r['revision_id'] for r in items(a,cid)]
    example=(OUT/'audio/DEMO-04-zira.wav').read_bytes()
    for item in ok(a.post('/api/demos/plan',json=dict(ids=ids))):
        if matched:
            import tempfile
            from pathlib import Path
            from backend import examples
            with tempfile.TemporaryDirectory(dir=TEST_DATA/'temporary') as f:example=examples.synth(Path(f),item['spoken'])
        k=ok(a.post('/api/demos/upload',files={'file':('example.wav',example)},data={'revision_id':item['revision_id'],'spoken':item['spoken']}))['id']
        ok(a.post('/api/demos/'+k+'/confirm',json={}))
    return cid,ids
def enqueue(a,ids,**kw):
    x=dict(ids=ids,sound={'voice':'af_heart'},request_id=uuid4().hex,include_ready=True)|kw
    p=ok(a.post('/api/voice/preview',json=x))
    x['preview_hash']=p['hash']
    k=ok(a.post('/api/voice/batches',json=x))['id']
    assert ok(a.post('/api/voice/batches',json=x))['id']==k
    return k
def test_batch(admin,monkeypatch):
    from backend import batches,voices
    a=admin
    cid,ids=lib(a,matched=True)
    from backend import examples
    assets={r['spoken']:(examples.STORE/(r['wav_hash']+'.wav')).read_bytes() for r in sql("SELECT spoken,wav_hash FROM demos WHERE status='ready'")}
    expected=ids[:27]
    _,first=publish(a,cid)
    f=join(a,first)['items'][0]['demo']
    sample=(OUT/'audio/DEMO-04-zira.wav').read_bytes()
    calls=[]
    def fake(text,*args):
        calls.append(text)
        if text in ('Enable output channel two.','Enable output channel four.') and calls.count(text)==1:raise RuntimeError()
        return assets[text]
    monkeypatch.setattr(voices,'render',fake)
    assert ok(a.post('/api/voice/preview',json=dict(ids=ids,request_id=uuid4().hex)))['skip']==28
    assert ok(a.post('/api/voice/preview',json=dict(ids=ids,include_ready=True,scope='missing',request_id=uuid4().hex)))['skip']==28
    k=enqueue(a,expected)
    def ctl(act,**opts):return ok(a.post('/api/voice/batches/'+k,json=dict(action=act,**opts)))
    def stats():return next(r for r in ok(a.get('/api/voice/batches')) if r['id']==k)
    def wait():
        for _ in range(300):
            if not stats()['remaining']:return
            time.sleep(.12)
        assert False
    ctl('pause');time.sleep(.5)
    assert stats()['state']=='paused'
    batches.recover()
    assert stats()['state']=='paused'
    ctl('resume');wait()
    assert stats()['success']==25 and stats()['failed']==2
    ctl('retry');wait()
    assert stats()['success']==27 and stats()['identical']==27 and len(calls)==29
    assert ctl('adopt')['changed']==27
    assert ok(a.get(first))['items'][0]['demo']==f
    _,nextlink=publish(a,cid)
    assert join(a,nextlink)['items'][0]['demo']['version']!=f['version']
    assert ctl('rollback')['changed']==27
    _,third=publish(a,cid)
    assert join(a,third)['items'][0]['demo']==f
    assert not sql('select * from voice_jobs where rev=?',ids[-1])
    k=enqueue(a,ids[:3]);wait()
    assert stats()['success']==3 and len(calls)==32
    k=enqueue(a,expected);ctl('pause');ctl('cancel')
    assert stats()['cancelled']>=26
    assert not sql('SELECT * FROM recordings WHERE assignment_id IN (SELECT id FROM assignments WHERE campaign_item_id IN (SELECT id FROM campaign_items WHERE campaign_revision_id IN (SELECT id FROM campaign_revisions WHERE campaign_id=?)))',cid)

def test_readings(admin):
    from backend.readings import reading
    samples=json.loads((OUT/'comparison-v2.json').read_text(encoding='utf8'))
    assert len(samples)==36 and all(reading(x['text'],{})==x['spoken'] for x in samples)
    assert all(x.get('raw_match',True) and x.get('standard_match',True) for x in samples)
    assert reading('Can you enable CAN? I can.',{'CAN':'can'})=='Can you enable can? I can.'
    assert reading('1 mV 2 MV 1 ms 2 MHz 4 mHz',{})=='one millivolt two megavolts one millisecond two megahertz four millihertz'
