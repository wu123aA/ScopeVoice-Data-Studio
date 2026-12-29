"""Verify real rollback command only within a fresh fixture, never with private data."""
import hashlib,json,shutil,sqlite3,subprocess,sys,uuid
from contextlib import closing
from pathlib import Path
project=Path(__file__).resolve().parents[1]
box=project/'artifacts/v05'/('rollback-test-'+uuid.uuid4().hex[:8])
box.mkdir()
assert box.resolve().is_relative_to((project/'artifacts/v05').resolve())
(box/'logs').mkdir()
source=box/'backups/before-v05'
old=box/'backups/at-upgrade'
shutil.copytree(project/'backups/before-v05',source,ignore=shutil.ignore_patterns('data','hashes.json','*.pem','lan.json'))
(old/'data').mkdir(parents=True)
with closing(sqlite3.connect(old/'data/studio.sqlite3')) as db:
    db.executescript((source/'backend/001_initial.sql').read_text('utf8'))
    db.execute("insert into corpora values('only-fixture','isolated',0,'2026')")
    db.commit()
for base in (source,old):
    hashes={p.relative_to(base).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in base.rglob('*') if p.is_file()}
    (base/'hashes.json').write_text(json.dumps(hashes),encoding='utf8')
(box/'scripts').mkdir()
(box/'frontend').mkdir()
for script in ['studio.py','rollback_v01.py']:
    shutil.copy2(project/'scripts'/script,box/'scripts'/script)
(box/'data').mkdir()
(box/'data/v05.flag').write_text('retained')
with closing(sqlite3.connect(box/'data/studio.sqlite3')) as db:
    for sql in ('001_initial.sql','002_studio.sql','005_datasets.sql'):
        db.executescript((project/'backend'/sql).read_text('utf8'))
    db.execute('PRAGMA user_version=3')
    db.commit()
subprocess.run([sys.executable,'-B','-X','utf8','scripts/rollback_v01.py','--restore-v01'],cwd=box,check=True,timeout=25)
with closing(sqlite3.connect(box/'data/studio.sqlite3')) as db:
    assert db.execute('pragma user_version').fetchone()==(1,)
    assert db.execute('select name from corpora').fetchone()==('isolated',)
assert (box/'frontend/dist/index.html').read_bytes()==(source/'frontend/dist/index.html').read_bytes()
assert next(box.glob('rollback-*/v05/data/v05.flag')).read_text()=='retained'
print('PASS: isolated V0.1 restore, UI, V0.5 newer state preserved')
