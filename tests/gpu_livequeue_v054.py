from test_api import ok,sql,corpus,preview,commit,sheet,items
from operations_v053 import enqueue
import time,json
def test_actual_cuda_queue(admin,monkeypatch):
    from backend import voices
    from backend.db import db
    cid=corpus(admin)
    commit(admin,cid,preview(admin,sheet(('朗读文本','语言'),('Show acquisition mode.','en'),('Enable FFT on channel one.','en'),('Set trigger level to one volt.','en'))))
    ids=[x['revision_id'] for x in items(admin,cid)]
    key=enqueue(admin,ids,sound={'voice':'bf_emma'})
    ok(admin.post('/api/voice/batches/'+key,json={'action':'pause'}))
    for _ in range(150):
        r=next(x for x in ok(admin.get('/api/voice/batches')) if x['id']==key)
        if not sql("select * from voice_jobs where batch_id=? and state='running'",key):break
        time.sleep(.1)
    with db(True) as c:
        cfg=json.loads(c.execute('select settings from voice_batches where id=?',(key,)).fetchone()[0])
        cfg['backend']='cuda'
        c.execute('update voice_batches set settings=? where id=?',(json.dumps(cfg),key))
    ok(admin.post('/api/voice/batches/'+key,json={'action':'resume'}))
    for _ in range(200):
        r=next(x for x in ok(admin.get('/api/voice/batches')) if x['id']==key)
        if not r['remaining'] or r['state']=='paused':break
        time.sleep(.15)
    assert r['failed']==0 and r['success']==3 and r['state'] in ('running','done'),r
    gpu=sql("select d.id,d.source,q.report from voice_jobs j join demos d on d.id=j.output join voice_inspections q on q.output=d.id where j.batch_id=? and d.source like '%GPU CUDA%'",key)
    assert gpu and all(json.loads(x['report'])['status'] in ('PASS','REVIEW') for x in gpu)
    assert voices.proc_backend=='cuda'
