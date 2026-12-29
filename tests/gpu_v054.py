from test_api import ok,sql,corpus,preview,commit,sheet,items
from operations_v053 import enqueue
import threading,time
def test_gpu_failure_pauses(admin,monkeypatch):
    from backend import voices,batches
    cid=corpus(admin)
    commit(admin,cid,preview(admin,sheet(('朗读文本','语言'),('Test.','en'),('Next.','en'))))
    ids=[x['revision_id'] for x in items(admin,cid)]
    key=enqueue(admin,ids)
    assert ok(admin.post('/api/voice/batches/'+key,json={'action':'pause'}))['ok']
    from backend.db import db
    with db(True) as c:
        import json
        cfg=json.loads(c.execute('select settings from voice_batches where id=?',(key,)).fetchone()[0]);cfg['backend']='cuda'
        c.execute('update voice_batches set settings=? where id=?',(json.dumps(cfg),key))
    monkeypatch.setattr(voices,'render',lambda *args:(_ for _ in ()).throw(voices.BackendUnavailable('test')))
    assert ok(admin.post('/api/voice/batches/'+key,json={'action':'resume'}))['ok']
    for _ in range(120):
        r=next(x for x in ok(admin.get('/api/voice/batches')) if x['id']==key)
        if r['state']=='paused':break
        time.sleep(.1)
    assert r['state']=='paused' and r['failed']==0 and r['remaining']>=1
    assert 'GPU CUDA' in r['source']
    assert sql("select * from voice_events where batch_id=? and kind='failed'",key)
