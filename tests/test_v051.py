"""No user database, real invitation, OS trust, firewall change or browser trust override."""
import base64,contextlib,hashlib,io,json,os,socket,ssl,subprocess,sys,tempfile,time,zipfile,wave,csv
from pathlib import Path
import httpx,pytest
from test_api import ROOT,TEST_DATA,HEADERS,TestClient,ok,sql,corpus,preview,commit,sheet,publish,join,send,tone,upload_fields,recording,assert_wav
from test_datasets import sample,package,release
OUT=ROOT/'artifacts/v051'
def evidence(name,**values):
    OUT.mkdir(parents=True,exist_ok=True)
    (OUT/name).write_text(json.dumps(values,ensure_ascii=False,indent=2),encoding='utf8')

def test_curated_preview(admin,application):
    data=list(csv.reader((ROOT/'tests/pilot-20.csv').read_text('utf-8-sig').splitlines()))
    assert len(set(row[0] for row in data[1:]))==20
    cid=corpus(admin)
    commit(admin,cid,preview(admin,sheet(*data)),{'text':0,'asr':1,'language':2})
    draft=dict(name='示波器试采 · 未发布',corpus_id=cid,per_person=20,target_people=5,goal='people',allocation='sequence',purpose='functional')
    stats=lambda:sql('select (select count(*) from campaigns) campaigns,count(*) slots from assignments')
    before=stats()
    plan=ok(admin.post('/api/campaigns/preview',json=draft))
    assert before==stats()
    assert [plan[k] for k in ('candidates','distinct','positions','min_people','distribution')]==[20,20,100,5,{'5':20}]
    assert plan['languages']=={'中文':40,'英文':30,'混合':30}
    del draft['corpus_id']
    del plan['sample']
    evidence('pilot.json',settings=draft,plan=plan,preview_side_effects=0,source='tests/pilot-20.csv')
    _,link=publish(admin,cid,goal='open',per_person=20,purpose='functional')
    with TestClient(application,headers=HEADERS) as person:
        assert len(join(person,link)['items'])==20

def test_tls(admin,application):
    from scripts.issue_lab import issue
    from backend import lan,db
    assert db.DATA==TEST_DATA and TEST_DATA.is_relative_to(ROOT/'artifacts')
    cid,url=publish(admin,purpose='functional')
    with tempfile.TemporaryDirectory(dir=TEST_DATA) as temp:
        folder=Path(temp)/'cert'
        issue(folder,'127.0.0.1')
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0))
            port=sock.getsockname()[1]
        origin=f'https://127.0.0.1:{port}'
        env=dict(os.environ,SCOPEVOICE_DATA_DIR=str(TEST_DATA),SCOPEVOICE_LAN_NETWORK='127.0.0.1/32',SCOPEVOICE_PUBLIC_ORIGIN=origin,SCOPEVOICE_PARTICIPANT_ONLY='1')
        # Exercise the Windows launcher's real import order, mode guard, lock and graceful stop.
        # Only the networking config and project logs are replaced for this loopback fixture.
        env.pop('SCOPEVOICE_PARTICIPANT_ONLY')
        env['SV_TEST_CERT_DIR']=str(folder)
        env['SV_TEST_PORT']=str(port)
        harness="""from scripts import studio as s
from pathlib import Path
from types import SimpleNamespace
import os
folder=Path(os.environ['SV_TEST_CERT_DIR'])
s.LOGS=folder
s.isolate()
s.STATE=folder/'lan-instance.json'
def isolated(lan,port):
    assert lan
    return dict(host='127.0.0.1',port=int(os.environ['SV_TEST_PORT']),ssl_certfile=str(folder/'server.pem'),ssl_keyfile=str(folder/'server.key')),os.environ['SCOPEVOICE_PUBLIC_ORIGIN']
s.config=isolated
raise SystemExit(s.serve('a'*32,SimpleNamespace(Lan=True,Port=None)))
"""
        cmd=[sys.executable,'-B','-c',harness]
        proc=subprocess.Popen(cmd,cwd=ROOT,env=env,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        try:
            ctx=ssl.create_default_context(cafile=str(folder/'root.pem'))
            def browser():return httpx.Client(base_url=origin,verify=ctx,trust_env=False,headers={**HEADERS,'Origin':origin},timeout=10)
            with browser() as phone,browser() as other,browser() as resumed:
                for _ in range(110):
                    try:
                        assert phone.get('/check-device').status_code==200
                        break
                    except httpx.ConnectError:time.sleep(.1)
                assert proc.poll() is None
                with socket.create_connection(('127.0.0.1',port)) as sock:
                    with pytest.raises(ssl.SSLCertVerificationError):ctx.wrap_socket(sock,server_hostname='wrong.invalid')
                denied=['/','/admin','/api/overview','/api/auth/status','/api/auth/setup','/api/recordings','/api/datasets','/api/campaigns','/api/lan','/docs','/openapi.json','/scripts/lan.json','/data/studio.sqlite3','/logs/server.log','/api/lan/confirm','/api/lan/share']
                for path in denied:assert phone.get(path).status_code==403
                assert phone.post('/api/auth/setup',json={}).status_code==403
                assert phone.get('/check-device',headers={'Host':'localhost'}).status_code==403
                assert phone.get('/check-device',headers={'X-Forwarded-For':'127.0.0.1'}).status_code==403
                assert phone.post(url+'/join',headers={'Origin':'https://example.org'},json={}).status_code==403
                assert phone.get(url[4:]).status_code==200
                member=join(phone,url)
                assert send(phone,url,upload_fields(member),b'0'*(16*1024*1024+1)).status_code==413
                assert join(phone,url)['items']==member['items']
                assert not ok(other.get(url))['items']
                fields=upload_fields(member,3)
                audio=tone(480)
                receipt=ok(send(phone,url,fields,audio))
                rid=receipt['recording_id']
                assert receipt==ok(send(phone,url,fields,audio))
                assert send(phone,url,fields,tone(302)).status_code==409
                for t in (1,2):assert not ok(send(phone,url,upload_fields(member,t),tone(330+t)))['current']
                assert recording(rid)['candidate_label']=='打开 CH1'
                assert ok(phone.get(url))['items'][0]['playable_id']==rid
                assert len(sql('select * from annotations where recording_id=?',rid))==1
                assert other.get(url+'/audio/'+rid+'/raw').status_code==403
                assert phone.get(url+'/audio/'+rid+'/raw').content==audio
                assert phone.get(url+'/audio/'+rid+'/standard',headers={'Range':'bytes=0-43'}).status_code==206
                assert_wav(phone.get(url+'/audio/'+rid+'/standard').content)
                assert other.post(url+'/transfer',json={}).status_code==403
                code=ok(phone.post(url+'/transfer',json={}))
                assert ok(resumed.post(url+'/resume',json=code))['items'][0]['playable_id']==rid
                assert not ok(phone.get(url))['items']
                assert other.post(url+'/resume',json=code).status_code==403
                assert len(sql('select * from assignments where id=?',fields['assignment_id']))==1
                assert 'secure' in str(resumed.cookies.jar).lower() or all(x.secure for x in resumed.cookies.jar)
                progress=ok(admin.get('/api/campaigns/'+cid+'/progress'))[0]
                assert (progress['versions'],progress['received'])==(3,1)
                check_path=url[4:]+'?v=1&lang=zh#step'
                shared=lan.sharing({'origin':'https://192.168.12.3:8443'},check_path)
                assert shared['url'].endswith(check_path)
                evidence('tls.json',verified_chain=True,wrong_host_rejected=True,admin_denials=len(denied),range=206,
                         retakes=3,positions=1,qr_round_trip=True,session_transfer='single-use',source='loopback TLS + synthetic PCM')
        finally:
            (folder/('stop-'+'a'*32+'.request')).touch()
            try:assert proc.wait(12)==0
            finally:
                if proc.poll() is None:proc.terminate();proc.wait(10)
            assert not (folder/'lan-instance.json').exists()

def test_independent_archive_revision(admin,application):
    from backend.datasets import archive_path
    from openpyxl import load_workbook
    a,first=sample(admin,application,1440,'五百毫伏')
    b,second=sample(admin,application,1510,'五百毫伏')
    f,_=sample(admin,application,1700,'功能测试','functional')
    assert not release(admin,[f])['published']
    url,report,_=package(admin,[a,b,f])
    path=archive_path(report['dataset_version_id'])
    assert path.is_relative_to(TEST_DATA)
    with zipfile.ZipFile(path) as z:
        assert len(z.namelist())==len(set(z.namelist()))
        files={k:z.read(k) for k in z.namelist()}
        byid=lambda rows:{row['recording_id']:row for row in rows}
        manifest=[json.loads(line) for line in files['manifest.jsonl'].splitlines()]
        tab=list(csv.DictReader(io.StringIO(files['metadata.csv'].decode('utf-8-sig'))))
        book=load_workbook(io.BytesIO(files['metadata.xlsx']),read_only=True)
        rows=book.active.iter_rows(values_only=True)
        header=next(rows)
        excel=[dict(zip(header,('' if x is None else x for x in row))) for row in rows]
        book.close()
        assert len(manifest)==len(tab)==len(excel)==2
        assert byid(manifest)==byid(tab)==byid(excel) and set(byid(tab))=={first,second}
        for doc in manifest:
            rid=doc['recording_id']
            row=recording(rid)
            assert doc['annotation_revision_id']==row['annotation_id']
            assert doc['audio_asset_id']==row['standard_asset_id']
            assert doc['item_revision_id']==row['item_revision_id']
            assert doc['dataset_version_id']==report['dataset_version_id']
            assert doc['wav_path']=='wav/'+rid+'.wav' and doc['txt_path']=='labels/'+rid+'.txt'
            audio=files[doc['wav_path']]
            assert_wav(audio)
            assert hashlib.sha256(audio).hexdigest()==doc['wav_sha256']
            assert files[doc['txt_path']].decode('utf8')==doc['training_label']==row['training_label']
    manifest[0]['annotation_revision_id']=manifest[1]['annotation_revision_id']
    files['manifest.jsonl']=''.join(json.dumps(x)+'\n' for x in manifest).encode()
    with zipfile.ZipFile(path,'w') as z:
        for name,value in files.items():z.writestr(name,value)
    assert admin.post(url+'/verify',json={}).status_code==409
    assert admin.get(url+'/download').status_code==403
    evidence('archive-readback.json',isolated=True,pairs=2,identical_label_independent_ids=True,readback=['WAV','TXT','XLSX','JSONL','CSV'],wrong_revision_blocked=True,functional_excluded=True)

def test_qc_thresholds(admin):
    from backend.qc import measure
    import struct
    results={}
    for name,prompt,level,frames in [('silence','AC',0,8000),('clipping','FFT',32767,8000),('short','MOSI',5000,4800),('sentence','打开通道一并设置触发电平',5000,4800)]:
        path=TEST_DATA/(name+'.wav')
        with wave.open(str(path),'wb') as w:
            w.setparams((1,2,16000,0,'NONE',''))
            w.writeframes(bytes(800)+struct.pack('<h',level)*(frames-800)+bytes(800))
        state,raw=measure(path,prompt,dict(short_seconds=.22,sentence_seconds=.7))
        metrics=json.loads(raw)
        assert len(metrics.pop('peaks'))<=360
        results[name]=metrics
    assert results['silence']['silence']==1 and '静音较多' in results['silence']['warnings']
    assert '可能削波' in results['clipping']['warnings']
    assert results['short']['warnings']==[] and '句子偏短' in results['sentence']['warnings']
    evidence('qc.json',synthetic=results)
