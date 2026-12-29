import os
from pathlib import Path
import sqlite3,sys,json,hashlib,shutil,datetime,contextlib
root=Path(__file__).resolve().parents[1]
assert root==Path(os.environ['SCOPEVOICE_EXPECTED_ROOT']).resolve()
before=len(sys.argv)==1
dest=root/'backups'/('before-v055-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S') if before else sys.argv[1])
data=root/'data'
if before:
    dest.mkdir()
    for f in ['scripts','backend','frontend','tests']:
        shutil.copytree(f,dest/f,ignore=shutil.ignore_patterns('node_modules','__pycache__','dist-*','*.pem','*.key','lan.json'))
    for f in root.glob('*'):
        if f.is_file():shutil.copy2(f,dest/f.name)
    shutil.copytree(root/'frontend/dist-lan',dest/'frontend/dist-lan')
    (dest/'data').mkdir()
def ro(path):return sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)
with contextlib.closing(ro(data/'studio.sqlite3')) as src:
    if before:
        with contextlib.closing(sqlite3.connect(dest/'data/studio.sqlite3')) as out:src.backup(out)
        for part in ['audio','datasets','examples']:
            if (data/part).is_dir():shutil.copytree(data/part,dest/'data'/part)
    def verify(db,d):
        assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok' and not db.execute('PRAGMA foreign_key_check').fetchall()
        counts={}
        hashes={}
        for (name,) in db.execute("select name from sqlite_master where type='table' and name not like 'sqlite_%'"):
            rows=list(db.execute('select * from "'+name+'"'))
            counts[name]=len(rows)
            hashes[name]=hashlib.sha256(repr(sorted(rows,key=repr)).encode()).hexdigest()
        for path,sha in db.execute('select storage_key,sha256 from audio_assets'):
            assert hashlib.sha256((d/path).read_bytes()).hexdigest()==sha
        for vid,sha in db.execute("SELECT id,archive_sha256 FROM dataset_versions WHERE status='published'"):
            assert hashlib.sha256((d/'datasets'/(vid+'.zip')).read_bytes()).hexdigest()==sha
        for sha, in db.execute("SELECT DISTINCT wav_hash FROM demos WHERE wav_hash IS NOT NULL"):
            assert hashlib.sha256((d/'examples'/(sha+'.wav')).read_bytes()).hexdigest()==sha
        return counts,hashes
    with contextlib.closing(ro(dest/'data/studio.sqlite3')) as copy:
        orig=verify(copy,dest/'data')
        live=verify(src,data)
        diff=[k for k in orig[1] if orig[1][k]!=live[1].get(k)]
        report={'backup':dest.name,'counts':live[0],'changed_tables':diff,'integrity':'ok','audio_sha256':'ok','dataset_sha256':'ok'}
        print(report)
        proof=root/'artifacts/v055'
        proof.mkdir(exist_ok=True,parents=True)
        (proof/('baseline.json' if before else 'after.json')).write_text(json.dumps(report,indent=2))
        assert not diff


