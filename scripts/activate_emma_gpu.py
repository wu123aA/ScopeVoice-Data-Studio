import os
"""Switch only the paused Emma batch to the tested CUDA worker."""
from pathlib import Path
import sys,json,http.client
root=Path(__file__).resolve().parents[1]
assert root==Path(os.environ['SCOPEVOICE_EXPECTED_ROOT']).resolve()
sys.path.insert(0,str(root))
from scripts import studio
from backend.db import db,now
key=os.environ['SCOPEVOICE_VOICE_BATCH_ID']
with studio.net.control():
    studio.net.idle()
    with db() as c:
        b=c.execute('SELECT state,settings FROM voice_batches WHERE id=?',(key,)).fetchone()
        assert b and b['state']=='paused'
        cfg=json.loads(b['settings'])
        assert cfg['sound']['voice']=='bf_emma'
        assert not c.execute("SELECT 1 FROM voice_jobs WHERE batch_id=? AND state='running'",(key,)).fetchone()
    origin=studio.sync(False)
    client=http.client.HTTPConnection('127.0.0.1',8768,timeout=6)
    client.request('GET','/api/health')
    res=client.getresponse()
    assert res.status==200 and json.loads(res.read())['version']=='0.5.4'
    client.close()
    with db(True) as c:
        b=c.execute('SELECT state,settings FROM voice_batches WHERE id=?',(key,)).fetchone()
        assert b and b['state']=='paused'
        assert not c.execute("SELECT 1 FROM voice_jobs WHERE batch_id=? AND state='running'",(key,)).fetchone()
        cfg=json.loads(b['settings'])
        assert cfg['sound']['voice']=='bf_emma'
        cfg['backend']='cuda'
        c.execute("UPDATE voice_batches SET settings=?,state='running' WHERE id=?",
                  (json.dumps(cfg,ensure_ascii=False),key))
        c.execute("INSERT INTO voice_events(stamp,batch_id,kind,detail) VALUES(?,?,'device','管理员将 Emma 批次切换为 GPU CUDA')",(now(),key))
    print('Emma batch switched to CUDA. Mobile service was not restarted.')
