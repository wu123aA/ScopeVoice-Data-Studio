from test_api import (ok,sql,ROOT,HEADERS,TestClient,corpus,preview,commit,sheet,items,
                      publish,join,upload_fields,send,tone)
from operations_v053 import enqueue
import time,threading,json
def test_collect_during_synthesis(admin,application,monkeypatch):
    from backend import voices
    cid=corpus(admin)
    commit(admin,cid,preview(admin,sheet(('朗读文本','语言','ASR'),('Enable channel one.','en','label'),('Enable FFT.','en','FFT'))))
    ids=[r['revision_id'] for r in items(admin,cid)]
    campaign,link=publish(admin,cid,per_person=2)
    entered=threading.Event()
    release=threading.Event()
    original=voices.render
    def delayed(*args):
        entered.set()
        assert release.wait(20)
        return original(*args)
    monkeypatch.setattr(voices,'render',delayed)
    key=enqueue(admin,ids)
    try:
        assert entered.wait(15)
        with TestClient(application,headers=HEADERS) as person:
            member=join(person,link)
            rid=ok(send(person,link,upload_fields(member),tone(1100)))['recording_id']
            assert len(sql('select * from recordings where id=?',rid))==1
    finally:release.set()
    for _ in range(250):
        batch=next(r for r in ok(admin.get('/api/voice/batches')) if r['id']==key)
        if not batch['remaining']:break
        time.sleep(.15)
    assert batch['success']==2 and batch['failed']==0
    assert len(sql('select * from recordings'))==1
    assert len(sql('select * from annotations where recording_id=?',rid))==1
    (ROOT/'artifacts/v054/concurrency.json').write_text(json.dumps(dict(synthesis='Kokoro Heart',samples=2,upload='synthetic tone',concurrent=True,recordings=1,phone=False)))
