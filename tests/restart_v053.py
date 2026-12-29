"""A fresh Python process at every checkpoint, using the private pytest database only."""
from test_api import TEST_DATA,ROOT,ADMIN,HEADERS,ok,sql,corpus,commit,sheet,preview,items
from operations_v053 import enqueue,OUT
from fastapi.testclient import TestClient
import subprocess,sys,json

def run_worker(steps):
    code="""
import sys,os
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
from backend import batches,db
assert db.DATA.parent==Path.cwd()/'artifacts/api-tests'
assert str(db.DATA)==sys.argv[1]
db.initialize()
batches.recover()
for _ in range(int(sys.argv[2])):
    if not batches.step():break
"""
    subprocess.run([sys.executable,'-I','-B','-X','utf8','-c',code,str(TEST_DATA),str(steps)],cwd=ROOT,check=True,timeout=75)

def test_restarts(application,monkeypatch):
    from backend import batches
    monkeypatch.setattr(batches,'worker',lambda stop:None)
    with TestClient(application,headers=HEADERS) as a:
        ok(a.post('/api/auth/login',json=ADMIN))
        cid=corpus(a)
        commit(a,cid,preview(a,sheet(('朗读文本','语言'),('Set CH2 to AC coupling.','en'),('Enable output.','en'),('Can you enable CAN decoding?','en'),('Show average.','en'),('Open the menu.','en'))))
        current=items(a,cid)
        ids=[r['revision_id'] for r in current]
        def job(act,**kw):return ok(a.post('/api/voice/batches/'+k,json=dict(action=act,**kw)))
        def info():return ok(a.get('/api/voice/batches/'+k))
        k=enqueue(a,ids,sound={'voice':'zira'})
        run_worker(2)
        old=[j['output'] for j in info()[:2]]
        assert all(old)
        job('pause');run_worker(8)
        assert [j['state'] for j in info()]==['success']*2+['queued']*3
        job('resume')
        ok(a.put('/api/items/'+current[3]['id'],json={'text':'Show frequency.'}))
        run_worker(10)
        jobs=info()
        assert [j['output'] for j in jobs[:2]]==old
        assert all(j['state']=='success' for j in jobs) and len(sql("SELECT id FROM demos"))==5
        assert a.post('/api/voice/batches/'+k,json=dict(action='adopt',terms={'CAN':'can'})).status_code==409
        assert job('keep',ids=[ids[1]])['changed']==0
        sha=sql('SELECT wav_hash FROM demos WHERE id=?',jobs[-1]['output'])[0]['wav_hash']
        file=TEST_DATA/'examples'/(sha+'.wav')
        saved=file.read_bytes()
        file.write_bytes(b'test fault')
        assert job('adopt')==dict(changed=1,blocked=3)
        file.write_bytes(saved)
        assert job('adopt',ids=[ids[2]],reviewed=True)['changed']==1
        assert job('adopt')==dict(changed=1,blocked=1)
        assert job('rollback')['changed']==3
        assert not sql('SELECT id FROM recordings')
        (OUT/'restart.json').write_text(json.dumps(dict(processes=3,outputs=5,original_ids_preserved=True,conflicts=['hash','revision','CAN','terms'],rollback=3)))
