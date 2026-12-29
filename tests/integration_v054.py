from test_api import ADMIN,HEADERS,ok,sql,corpus,preview,commit,sheet,items
from operations_v053 import enqueue
from uuid import uuid4
import time
def test_voice_lifecycle(admin):
    from backend import batches,voices
    a=admin
    cid=corpus(a)
    commit(a,cid,preview(a,sheet(('朗读文本','语言'),('Enable FFT.','en'),('Use FFT.','en'),('This raw data is 0123456789ABCDEF0123456789ABCDEF.','en'))))
    ids=[r['revision_id'] for r in items(a,cid)]
    x=dict(ids=ids,request_id=uuid4().hex,include_ready=True,sound={'voice':'zira'})
    plan=ok(a.post('/api/voice/preview',json=x))
    assert plan['total']==3 and plan['valid']==2 and plan['raw']==1 and plan['lex_version']==0
    x['preview_hash']=plan['hash']
    key=ok(a.post('/api/voice/batches',json=x))['id']
    for _ in range(200):
        state=next(r for r in ok(a.get('/api/voice/batches')) if r['id']==key)
        if not state['remaining']:break
        time.sleep(.15)
    assert state['success']==2 and state['skipped']==1 and state['elapsed_avg']>0
    rows=ok(a.get('/api/voice/batches/'+key))
    assert all(r['qc'] in ('PASS','REVIEW') for r in rows if r['state']=='success')
    lex=ok(a.get('/api/lexicon'))
    item=next(e for e in lex['entries'] if e['term']=='FFT')
    item.update(mode='custom',en='eff eff tee')
    assert ok(a.post('/api/lexicon/save',json=lex))['version']==1
    assert a.post('/api/voice/batches/'+key,json={'action':'adopt'}).status_code==409
    result=ok(a.post('/api/voice/preview',json=dict(ids=ids,request_id=uuid4().hex)))
    assert result['lex_version']==1 and any('eff eff tee' in r['spoken'] for r in result['sample'])
    assert not sql('select * from recordings')
