"""V0.5 isolated concurrency, position counting, review and revision checks."""
from test_api import (ok,sql,HEADERS,TestClient,corpus,commit,items,
                      publish,join,send,upload_fields,tone,sheet,preview,record,recording)
from concurrent.futures import ThreadPoolExecutor

def bulk(c,n):
    cid=corpus(c)
    commit(c,cid,ok(c.post('/api/imports/preview',data={'text':'\n'.join('指令 '+str(i) for i in range(n))})))
    return cid

def test_A02_A03_preview_and_parallel_allocation(admin,application):
    cid=bulk(admin,9660)
    data=dict(name='a',corpus_id=cid,per_person=20,target_people=5)
    before=sql('select count(*) n from assignments')
    plan=ok(admin.post('/api/campaigns/preview',json=data))
    assert (plan['distinct'],plan['positions'],plan['distribution'])==(20,100,{'0':9640,'5':20})
    assert sql('select count(*) n from assignments')==before
    assert admin.post('/api/campaigns/preview',json={**data,'per_person':9661}).status_code==400
    task=ok(admin.post('/api/campaigns',json={**data,'allocation':'balanced','coverage':1}))
    def get(_):
        with TestClient(application,headers=HEADERS) as person:
            url='/api'+task['link']
            slot=join(person,url)['items']
            assert [x['id'] for x in slot]==[x['id'] for x in ok(person.get(url))['items']]
            return [x['text'] for x in slot]
    with ThreadPoolExecutor(5) as ex:
        seen=list(ex.map(get,range(5)))
    assert all(len(group)==20 for group in seen)
    assert len(set(x for group in seen for x in group))==100
    with TestClient(application,headers=HEADERS) as person:
        url='/api'+task['link']
        assert person.post(url+'/join',json={'consent_version':ok(person.get(url))['consent_version']}).status_code==409

def test_leases_random_reclaim_and_total(admin,application):
    from backend.db import db
    cid=bulk(admin,3)
    _,url=publish(admin,cid,per_person=2,goal='coverage',coverage=1,allocation='balanced')
    with TestClient(application,headers=HEADERS) as x,TestClient(application,headers=HEADERS) as y:
        first=join(x,url)['items']
        ok(x.post(url+'/skip',json={'assignment_id':first[0]['id']}))
        second=join(y,url)['items']
        assert {s['text'] for s in second}=={'指令 0','指令 2'}
        assert x.post(url+'/reclaim',json={'assignment_id':first[0]['id']}).status_code==409
        ok(y.post(url+'/release',json={'assignment_id':second[0]['id']}))
        ok(x.post(url+'/reclaim',json={'assignment_id':first[0]['id']}))
        with db(True) as c:c.execute('update assignments set lease_until=1 where id=?',(first[1]['id'],))
        assert ok(x.get(url))['items'][1]['released']
        ok(x.post(url+'/reclaim',json={'assignment_id':first[1]['id']}))
        _,rand=publish(admin,cid,per_person=2,goal='total',total=3,allocation='random')
        ids=join(x,rand)['items']
        assert ids==join(x,rand)['items'] and len(ids)==2 and len(join(y,rand)['items'])==1

def approve(admin,rid,rev=0,action='correct',**fields):
    return ok(admin.post('/api/review/'+rid,json=dict(review_version=rev,action=action,**fields)))

def test_A04_20slots_21versions(admin,application):
    cid=bulk(admin,20)
    tid,url=publish(admin,cid,per_person=20,target_people=1)
    with TestClient(application,headers=HEADERS) as p:
        m=join(p,url)
        for i,it in enumerate(m['items']):
            fields=upload_fields(dict(items=[it]))
            rid=ok(send(p,url,fields,tone(200+i)))['recording_id']
            if i==0:approve(admin,rid)
        again=upload_fields(m,2)
        first=ok(send(p,url,again,tone(801)))
        assert ok(send(p,url,again,tone(801)))==first
        assert sum(s['done'] for s in ok(p.get(url))['items'])==20
        assert len(sql('select * from recording_links where campaign_id=?',tid))==21
        t=next(r for r in ok(admin.get('/api/campaigns')) if r['id']==tid)
        assert (t['received'],t['approved'],t['completed'])==(20,1,False)

def test_A06_A07_binding_and_history(admin,application):
    cid=corpus(admin)
    prompt='将 Trigger Level 设置为 500 mV'
    label='将 Trigger Level 设置为五百毫伏'
    labels=['开启采集','关闭采集',label,prompt]
    commit(admin,cid,preview(admin,sheet(('朗读文本','ASR','编号'),('打开采集','开启采集','Acquire_2'),('关闭采集','关闭采集','Acquire_2'),(prompt,label,''),(prompt,'',''))))
    tid,url=publish(admin,cid,per_person=4,purpose='train')
    initial=items(admin,cid)
    ok(admin.put('/api/items/'+initial[0]['id'],json={'text':'后来的修订'}))
    copy=ok(admin.post(f'/api/campaigns/{tid}/copy',json={}))
    with TestClient(application,headers=HEADERS) as p,TestClient(application,headers=HEADERS) as other:
        assert join(p,'/api'+copy['link'])['items'][0]['text']=='打开采集'
        group=join(p,url)['items']
        for i,x in enumerate(group):
            rid=ok(send(p,url,upload_fields({'items':[x]}),tone(515+i)))['recording_id']
            assert recording(rid)['item_revision_id']==initial[i]['revision_id']
            d=approve(admin,rid)
            assert d['actual_transcript']==x['text'] and d['training_label']==labels[i]
            assert d['candidate_label']==labels[i] and d['label_source']==('source_asr_label' if i!=3 else 'prompt_text')
            if i==2:changed=rid
        other_item=join(other,url)['items'][2]
        twin=ok(send(other,url,upload_fields({'items':[other_item]}),tone(300)))['recording_id']
        approve(admin,twin)
        pending=approve(admin,changed,1,'draft',actual_transcript='独立转写',training_label='独立修订')
        assert pending['label_status']=='pending' and pending['audio_status']=='approved'
        assert admin.post('/api/review/'+changed,json={'review_version':1,'action':'correct'}).status_code==409
        final=approve(admin,changed,2,'confirm')
        assert final['training_label']=='独立修订' and final['actual_transcript']=='独立转写'
        assert recording(twin)['training_label']==label and final['source_asr_label']==label
    with TestClient(application,headers=HEADERS):
        assert recording(changed)['prompt_text']==prompt
        assert recording(changed)['training_label']=='独立修订'

def test_review_reference_bad_take_and_return(admin,application):
    tid,url=publish(admin,purpose='train')
    with TestClient(application,headers=HEADERS) as p:
        m=join(p,url)
        t1=record(p,url)
        first=approve(admin,t1)
        assert first['qc']['peak']>0 and first['qc']['rms']>0 and len(first['qc']['peaks'])>0
        t2=record(p,url,600,2)
        assert recording(t2)['approved_recording_id']==t1
        assert send(p,url,upload_fields(m,3),b'bad-wav').status_code==422
        d=ok(admin.get('/api/review/'+t2))
        assert d['latest_attempt_no']==3 and d['current_playable_recording_id']==t2
        assert approve(admin,t2)['approved_recording_id']==t2
        assert admin.post('/api/review/'+t1,json={'review_version':1,'action':'correct'}).status_code==409
        assert approve(admin,t1,1,'reject',reason='错误')['approved_recording_id']==t2
        assert approve(admin,t2,1,'return',reason='请重录')['approved_recording_id'] is None
        assert ok(p.get(url))['items'][0]['returned']
        _,free=publish(admin,kind='free',allow_retake=False)
        fid=record(p,free)
        assert admin.post('/api/review/'+fid,json={'review_version':0,'action':'correct'}).status_code==400
        approve(admin,fid,0,'return',reason='请重录')
        fresh=record(p,free,800,2)
        assert recording(fresh)['audio_status']=='pending'
        assert approve(admin,fresh,0,'approve',actual_transcript='自定义',training_label='自定义')['training_label']=='自定义'


def test_abandoned_balanced_seat_and_integrity(admin,application):
    _,url=publish(admin,allocation='balanced',target_people=1)
    with TestClient(application,headers=HEADERS) as a, TestClient(application,headers=HEADERS) as b:
        first=join(a,url)
        slot={'assignment_id':first['items'][0]['id']}
        ok(a.post(url+'/release',json=slot))
        other=join(b,url)
        assert a.post(url+'/reclaim',json=slot).status_code==409
        fields=upload_fields(other)
        fields['device_json']='{"local_sha256":"invalid"}'
        assert send(b,url,fields,tone()).status_code==409
        assert not sql('select id from recordings where id=?',fields['recording_id'])

def test_custom_policy_and_manual(admin,application):
    cid=corpus(admin)
    ok(admin.post('/api/corpora/'+cid+'/items',json={'text':'打开 A','custom_label':'打开甲','asr':'原始列','reading':'读作甲'}))
    for policy,target in [('custom','打开甲'),('manual',None),('prompt','打开 A'),('auto','原始列')]:
        _,link=publish(admin,cid,label_policy=policy)
        with TestClient(application,headers=HEADERS) as p:
            rid=record(p,link)
            data=recording(rid)
            assert data['candidate_label']==target and data['reading']=='读作甲' and data['label_status']=='pending'
