"""Exercise version 5 restore and additive upgrade without touching live storage."""
import sys,json,tempfile,os,shutil
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from rehearse import verify
root=Path(__file__).resolve().parents[1]
out=root/'artifacts/v054'
snap=root/'backups'/sys.argv[1]
assert snap.resolve().parent==root/'backups' and snap.name.startswith('before-v054-')
with tempfile.TemporaryDirectory(dir=root/'backups') as d:
    tmp=Path(d)
    shutil.copytree(snap/'data',tmp/'upgraded')
    os.environ['SCOPEVOICE_DATA_DIR']=str(tmp/'upgraded')
    from backend.db import initialize,DATA
    assert DATA==tmp/'upgraded'
    initialize()
    initialize()
    report={'upgraded':verify(snap,DATA)}
    shutil.copytree(snap/'data',tmp/'restored')
    report['restored']=verify(snap,tmp/'restored')
    assert report['upgraded']['version']==6 and report['restored']['version']==5
    print(report)
    (out/'restore.json').write_text(json.dumps(report,indent=2))

