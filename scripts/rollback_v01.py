"""Explicit local rollback. Keep all newer data/code in an isolated sibling folder."""
from pathlib import Path
import hashlib,json,sys,shutil,uuid,os,sqlite3
from contextlib import closing
root=Path(__file__).resolve().parents[1]
os.chdir(root)
source=root/'backups/before-v05'
snapshot=root/'backups/at-upgrade'
parts=['backend','frontend/src','frontend/public','frontend/dist','frontend/index.html','frontend/package.json',
       'frontend/package-lock.json','frontend/vite.config.ts','frontend/tsconfig.json','scripts','tests','README.md','requirements.txt','requirements-dev.txt','start.bat','check.bat','stop.bat','.gitignore','data']
def check():
    for base in (source,snapshot):
        for key,digest in json.loads((base/'hashes.json').read_text('utf8')).items():
            if hashlib.sha256((base/key).read_bytes()).hexdigest()!=digest:
                raise SystemExit('Backup verification failed')
    with closing(sqlite3.connect((snapshot/'data/studio.sqlite3').as_uri()+'?mode=ro',uri=True)) as c:
        if c.execute('pragma user_version').fetchone()[0]!=1: raise SystemExit('Expected V0.1 backup')
    for name in parts:
        if not ((snapshot if name=='data' else source)/name).exists(): raise SystemExit('Missing '+name)
    print('Rollback sources OK')
if __name__=='__main__':
    check()
    if len(sys.argv)==1:raise SystemExit(0)
    if sys.argv[1:]!=['--restore-v01']: raise SystemExit('Check only. Stop service first; --restore-v01 switches to pre-upgrade copy.')
    sys.path.insert(0,str(root/'scripts'))
    import studio
    with studio.service_lock() as free:
        if not free:raise SystemExit('Stop service first')
        dest=root/('rollback-'+uuid.uuid4().hex)
        staged=dest/'staged'
        for name in parts:
            p=(snapshot if name=='data' else source)/name
            target=staged/name
            target.parent.mkdir(exist_ok=True,parents=True)
            if p.is_dir():shutil.copytree(p,target)
            else:shutil.copy2(p,target)
        # LAN keys/config are local secrets, never reset by this script.
        if Path('scripts/lan.json').exists():shutil.copy2('scripts/lan.json',staged/'scripts/lan.json')
        changed=[]
        try:
            for name in parts:
                path=root/name
                if not path.resolve().is_relative_to(root) or path.is_symlink():raise RuntimeError('Invalid path')
                old=dest/'v05'/name
                old.parent.mkdir(exist_ok=True,parents=True)
                if path.exists():path.rename(old)
                changed.append(name)
                (staged/name).rename(path)
        except BaseException:
            for name in reversed(changed):
                if (root/name).exists():(root/name).rename(staged/name)
                if (dest/'v05'/name).exists():(dest/'v05'/name).rename(root/name)
            raise
        print('Restored V0.1. Newer state retained in',dest/'v05')
        print('Check consent withdrawals and deletions before allowing access.')

