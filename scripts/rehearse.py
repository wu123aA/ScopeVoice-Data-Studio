"""Run from project root. No writes to live data. Validate migrations on an isolated restore."""
import hashlib,json,sqlite3,subprocess,sys,shutil,os,uuid
from pathlib import Path
from contextlib import closing
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def verify(snapshot,live,only=False):
    summary={}
    with closing(sqlite3.connect((snapshot/'data/studio.sqlite3').as_uri()+'?mode=ro',uri=True)) as before, closing(sqlite3.connect((live/'studio.sqlite3').as_uri()+'?mode=ro',uri=True)) as after:
        assert after.execute('pragma integrity_check').fetchone()[0]=='ok'
        assert not after.execute('pragma foreign_key_check').fetchall()
        for name, in before.execute("select name from sqlite_master where type='table' and name!='admin_sessions'"):
            cols=','.join(r[1] for r in before.execute(f'pragma table_info({name})'))
            stmt=f'SELECT {cols} FROM {name} ORDER BY rowid'
            src=before.execute(stmt).fetchall()
            dest=after.execute(stmt).fetchall()
            if src!=dest:raise RuntimeError('Existing data mismatch '+name)
            summary[name]=len(src)
        for key,digest in after.execute('select storage_key,sha256 from audio_assets'):
            path=(live/key).resolve()
            assert path.is_relative_to((live/'audio').resolve()) and sha(path)==digest
            if not only:
                subprocess.run(['ffmpeg','-nostdin','-v','error','-xerror','-i',str(path),'-f','null','-'],check=True,capture_output=True,timeout=20)
        assert summary['recordings']==after.execute('select count(*) from recording_links').fetchone()[0]
        return dict(result='PASS',tables=summary,version=after.execute('pragma user_version').fetchone()[0],checked_hashes=summary['audio_assets'],decoded=0 if only else summary['audio_assets'])

if __name__=='__main__':
    assert sys.flags.optimize==0
    snap=root/'backups'/sys.argv[1]
    assert snap.resolve().parent==(root/'backups').resolve()
    for rel,h in json.loads((snap/'hashes.json').read_text('utf8')).items():
        assert sha(snap/rel)==h
    if '--compare-live' in sys.argv:
        report=verify(snap,root/'data',True)
        file='upgrade-check.json'
    else:
        test=root/'backups'/('rehearsal-'+uuid.uuid4().hex[:10])
        shutil.copytree(snap/'data',test/'restored')
        before=verify(snap,test/'restored')
        shutil.copytree(test/'restored',test/'upgraded')
        os.environ['SCOPEVOICE_DATA_DIR']=str(test/'upgraded')
        from backend.db import initialize
        initialize()
        initialize()
        report=dict(restored=before,upgraded=verify(snap,test/'upgraded'))
        file='restore-check.json'
    print(report)
    (root/'artifacts/v05'/file).write_text(json.dumps(report,indent=2),encoding='utf8')
