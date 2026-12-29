from pathlib import Path
import sqlite3,hashlib,shutil,json,sys
from contextlib import closing
root=Path.cwd()
dst=root/'backups'/sys.argv[1]
dst.mkdir(parents=True)
data=dst/'data'
data.mkdir()
if sys.argv[1]=='before-v05':
    for k in ('backend','frontend','tests','scripts','README.md','requirements.txt','requirements-dev.txt','start.bat','stop.bat','check.bat','.gitignore'):
        src=root/k
        if src.is_dir():shutil.copytree(src,dst/k,ignore=shutil.ignore_patterns('node_modules','__pycache__','.vite','.vite-temp'))
        else:shutil.copy2(src,dst/k)
srcdb=root/'data/studio.sqlite3'
with closing(sqlite3.connect(srcdb.as_uri()+'?mode=ro',uri=True)) as src, closing(sqlite3.connect(data/'studio.sqlite3')) as db:
    src.backup(db)
    assert db.execute("pragma integrity_check").fetchone()[0]=='ok' and not db.execute('pragma foreign_key_check').fetchall()
    shutil.copytree(root/'data/audio',data/'audio')
    for key,sha in db.execute('select storage_key,sha256 from audio_assets'):
        assert hashlib.sha256((data/key).read_bytes()).hexdigest()==sha
    print({k:db.execute('select count(*) from '+k).fetchone()[0] for k in ('items','admins','assignments','recordings','audio_assets')})
manifest={p.relative_to(dst).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in dst.rglob('*') if p.is_file()}
(dst/'hashes.json').write_text(json.dumps(manifest,indent=2),encoding='utf8')
print('backup OK',len(manifest))
