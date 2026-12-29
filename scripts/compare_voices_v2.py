"""Generate local comparison only, never enrol assets into operational data."""
import os,sys,wave,json,shutil,subprocess,tempfile,hashlib
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
out=root/'artifacts/v053'
os.environ['SCOPEVOICE_DATA_DIR']=str(out/'sandbox')
from backend import voices,examples
from backend.readings import reading
a=out/'audio'
a.mkdir(exist_ok=True,parents=True)
inputs=json.loads((out/'source.json').read_text(encoding='utf8'))
rows=inputs['tests']+inputs['real']
def inspect(file):
    with wave.open(str(file),'rb') as w:
        n=w.getnframes()
        assert len(w.readframes(n))==n*w.getsampwidth()*w.getnchannels() and n>5000
        return round(n/w.getframerate(),3)
for i,r in enumerate(rows):
    r.setdefault('id',f'LOCAL-{i-23:02}')
    r['files']={}
    r['generated']=reading(r['text'],{})
    r['legacy']=reading(r['text'],{},'v1')
    for h in r.get('history',[]):
        if not h['match']:continue
        tag=h['voice'].split('-')[-1]
        p=a/(r['id']+'-'+tag+'.wav')
        if not p.exists():shutil.copyfile(h['file'],p)
        r['files'][tag]=[p.name,inspect(p)]
    if 'sha' in r:
        p=a/(r['id']+'-existing.wav')
        if not p.exists():shutil.copyfile(root/'data/examples'/(r['sha']+'.wav'),p)
        assert hashlib.sha256(p.read_bytes()).hexdigest()==r['sha']
        r['files']['existing']=[p.name,inspect(p)]
    r.pop('history',None)
for v in voices.VOICES[1:]+('zira',):
    for i,r in enumerate(rows):
        p=a/(r['id']+'-'+v+('-v2' if v!='zira' else '')+'.wav')
        if v=='zira' and 'raw' in r:r['raw_match']=next(x['raw_match'] for x in json.loads((out/'comparison.json').read_text(encoding='utf8')) if x['id']==r['id'])
        if not p.exists():
            with tempfile.TemporaryDirectory(dir=out) as folder:
                f=Path(folder)
                blob=examples.synth(f,r['spoken']) if v=='zira' else voices.render(r['spoken'],v,1.)
                raw=f/'voice.wav'
                raw.write_bytes(blob)
                if v=='zira' and 'raw' in r:r['raw_match']=hashlib.sha256(blob).hexdigest()==r['raw']
                subprocess.run(['ffmpeg','-nostdin','-v','error','-i',str(raw),'-ar','16000','-ac','1','-map_metadata','-1','-c:a','pcm_s16le',str(p)],check=True,timeout=15)
                assert abs(inspect(raw)-inspect(p))<.01
        r['files'][v]=[p.name,inspect(p)]
        if v=='zira' and 'sha' in r:r['standard_match']=hashlib.sha256(p.read_bytes()).hexdigest()==r['sha']
        if i%6==0:print(v,i+1,flush=True)
    (out/'comparison-v2.json').write_text(json.dumps(rows,ensure_ascii=False,indent=1),encoding='utf8')
print(len(rows),sum(len(r['files']) for r in rows))
