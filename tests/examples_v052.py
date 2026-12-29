import io,json,time,zipfile
from test_api import (ROOT,TEST_DATA,ADMIN,HEADERS,sql,items,corpus,preview,sheet,commit,ok,publish,join,upload_fields,send,tone,recording,assert_wav)
from test_datasets import package,review

OUT=ROOT/'artifacts/v053/regression052'
samples=[
('Set the trigger level to 500 mV.','Set the trigger level to five hundred millivolts.'),
('Show the acquisition settings.','Show the acquisition settings.'),
('Enable FFT on channel 1.','Enable F F T on channel one.'),
('Set the time base to 10 µs per division.','Set the time base to ten microseconds per division.'),
('Set channel 2 to AC coupling.','Set channel two to A C coupling.'),
('Set the offset to −1.25 V.','Set the offset to minus one point two five volts.'),
('I can see MOSI and MISO.','I can see MO see and MY so.')]
opts=dict(terms={'MOSI':'MO see','MISO':'MY so'})
def prepare(admin):
    cid=corpus(admin)
    prep=preview(admin,sheet(('朗读文本','ASR','整句读法','示范音文件名','指令编号'),*[(t,'label '+str(n),'','demo.wav','duplicate') for n,(t,s) in enumerate(samples)]))
    result=commit(admin,cid,prep)
    assert result['issues']
    ids=[x['revision_id'] for x in items(admin,cid)]
    body=dict(ids=ids,options=opts)
    get=lambda:ok(admin.post('/api/demos/plan',json=body))
    assert {r['text']:r['spoken'] for r in get()}==dict(samples)
    assert all(r['conflict'] and r['demo_file']=='demo.wav' for r in get())
    assert ok(admin.post('/api/demos/generate',json=body))['queued']==7
    for _ in range(100):
        found=get()
        if all(r['status']!='queued' for r in found):break
        time.sleep(.5)
    out=OUT/'audio';out.mkdir(exist_ok=True,parents=True)
    for r in found:
        assert r['status']=='pending',r
        base='/api/demos/'+r['id']
        wav=admin.get(base).content
        import wave
        with wave.open(io.BytesIO(wav),'rb') as w:
            assert (w.getnchannels(),w.getsampwidth(),w.getframerate())==(1,2,16000)
            assert w.getnframes()>8000 and any(w.readframes(w.getnframes()))
        (out/(str(ids.index(r['revision_id'])+1)+'.wav')).write_bytes(wav)
        ok(admin.post(base+'/confirm',json={}))
    return cid,ids

def test_end_to_end(admin):
    from backend.readings import reading
    assert reading('1 MV 2 ms 1 MHz 2 mHz 4 mV',{})=='one megavolt two milliseconds one megahertz two millihertz four millivolts'
    cid,ids=prepare(admin)
    campaign,link=publish(admin,cid,demo=opts,purpose='train')
    member=join(admin,link)
    row=member['items'][0]
    assert row['demo']['spoken']==samples[0][1]
    basis=link+'/demo/'+row['id']
    before=admin.get(basis).content
    partial=admin.get(basis,headers={'Range':'bytes=0-1'})
    assert partial.status_code==206 and partial.content==b'RI'
    assert before==(OUT/'audio/1.wav').read_bytes()
    assert not sql('select id from recordings where assignment_id=?',row['id'])
    for name in ('../bad.wav','x.mp3'):
        assert admin.post('/api/demos/upload',data=dict(revision_id=ids[0],spoken='test'),files={'file':(name,before)}).status_code>=400
    data=dict(revision_id=ids[0],spoken=samples[0][1])
    replace=ok(admin.post('/api/demos/upload',data=data,files={'file':('new.wav',tone(1784))}))
    ok(admin.post('/api/demos/'+replace['id']+'/confirm',json={}))
    assert admin.get(basis).content==before
    new=ok(admin.post('/api/campaigns/'+campaign+'/copy',json=opts))
    newlink='/api'+new['link']
    copied=join(admin,newlink)['items'][0]
    assert copied['demo']['version']==replace['id']
    assert admin.get(newlink+'/demo/'+row['id']).status_code==403
    fields=upload_fields(member)
    assert send(admin,link,fields,before).status_code==422
    fields['device_json']=json.dumps(dict(example=dict(version=row['demo']['version'],events=[dict(speed=.8,full=True)])))
    rid=ok(send(admin,link,fields,tone(1427)))['recording_id']
    assert recording(rid)['candidate_label']=='label 0'
    assert len(sql('select id from recordings where assignment_id=?',row['id']))==1
    review(admin,rid,'approved only')
    _,_,blob=package(admin,[campaign])
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        r=json.loads(z.read('manifest.jsonl'))
        assert r['demo_state']=='full' and r['demo_ever']=='1' and r['demo_speed']=='0.8'
        assert z.read('labels/'+rid+'.txt')==b'approved only'
        assert all('demo' not in name and z.read(name)!=before for name in z.namelist())
    assert not ok(admin.post('/api/datasets',json=dict(campaign_ids=[campaign],assistance='none')))['published']
    retake=upload_fields(member,take=2)
    retake['device_json']=json.dumps(dict(example=dict(version=row['demo']['version'],events=[])))
    second=ok(send(admin,link,retake,tone(1428)))['recording_id']
    r=ok(admin.get('/api/review/'+second))
    assert r['demo_ever']==1 and r['demo_state']=='unclicked' and r['label_status']!='approved'
    clean=ok(admin.post('/api/campaigns/'+campaign+'/copy',json=None))
    assert join(admin,'/api'+clean['link'])['items'][0]['demo']==row['demo']
    for changes in (dict(kind='free'),dict(purpose='test'),dict(purpose='validation'),dict(demo={'mode':'off'})):
        _,other=publish(admin,cid,**changes)
        assert not join(admin,other)['items'][0]['demo']

def test_mixed(admin):
    cid=corpus(admin)
    commit(admin,cid,preview(admin,sheet(('朗读文本','整句读法'),('打开 FFT','打开 F F T'))))
    for opt in [dict(mode='en'),dict(mode='mixed',local=True)]:
        _,link=publish(admin,cid,demo=opt)
        d=join(admin,link)['items'][0]['demo']
        if opt['mode']=='en':assert not d
        else:assert d['source']=='text' and d['spoken']=='打开 F F T'
