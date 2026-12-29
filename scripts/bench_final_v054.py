"""Fixed English sample with cold local inference, standard conversion and QC. No service writes."""
import sys,time,subprocess,json,os,math,sqlite3,re,threading,statistics,random,tempfile,uuid
from pathlib import Path
from collections import Counter
root=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(root),str(root/'.venv-bench')]
import psutil
device=sys.argv[1]
assert device in ('cpu','gpu')
out=root/'artifacts/v054'/('bench-final-'+device)
out.mkdir(exist_ok=True)
os.environ['SCOPEVOICE_DATA_DIR']=str(out/'scratch')
from backend import voices,audio,voice_qc,readings
db=sqlite3.connect((root/'backups/YOUR_BACKUP_DIRECTORY/data/studio.sqlite3').as_uri()+'?mode=ro',uri=True)
raw=list(db.execute("select revision_id,text from current_items where language='en' order by text"))
assert len(raw)==4704
def tag(t):
    n=len(re.findall(r'\b[A-Z][A-Z0-9-]+\b',t))
    if n>=2:return 'multiple'
    if re.search(r'\d',t):return 'numbers'
    if n:return 'acronym'
    if re.search('acquisition|coupling|oscilloscope|impedance|trigger|bandwidth|attenuation|persistence|horizontal|vertical',t,re.I):return 'technical'
    return 'plain'
sample=[]
used=set()
def add(r,kind):
    if r[0] in used:return
    used.add(r[0])
    sample.append(dict(id=r[0],text=r[1],spoken=readings.reading(r[1],{}),kind=kind))
rng=random.Random(540)
raw=[r for r in raw if not re.search(r'[A-Fa-f0-9]{32,}',r[1])]
for r in sorted(raw,key=lambda r:len(r[1]))[:5]:add(r,'short')
for r in sorted(raw,key=lambda r:-len(r[1]))[:5]:add(r,'long')
for pattern in [r'[\d.]+\s*(?:mV|V|[µμ]s|kHz|MHz|dB|Ω|%)',r'\b(?:CAN|UART|SPI|I2C|MISO|MOSI)\b',r'(?:\b[A-Z]{2,}\b[ -]+){1,}\b[A-Z]{2,}\b']:
    hits=[r for r in raw if re.search(pattern,r[1])]
    for r in rng.sample(hits,min(4,len(hits))):add(r,tag(r[1]))
for kind,count in [('multiple',10),('numbers',20),('acronym',12),('technical',14),('plain',20)]:
    hits=[r for r in raw if r[0] not in used and tag(r[1])==kind]
    for r in rng.sample(hits,min(count,len(hits))):add(r,kind)
for r in rng.sample([r for r in raw if r[0] not in used],100-len(sample)):add(r,tag(r[1]))
rng.shuffle(sample)
assert len(sample)==100
if device=='gpu':
    sample=json.loads((out.parent/'bench-final-cpu/input.json').read_text('utf8'))
(out/'input.json').write_text(json.dumps(sample,indent=1,ensure_ascii=False),encoding='utf8')
print(device,Counter(x['kind'] for x in sample),flush=True)
mon=[];stop=threading.Event()
def collect():
    proc=psutil.Process()
    psutil.cpu_percent()
    while not stop.wait(.32):
        rss=0
        for p in [proc,*proc.children(recursive=True)]:
            try:rss+=p.memory_info().rss
            except psutil.Error:pass
        try:
            gpu,mem=map(int,subprocess.check_output(['nvidia-smi.exe','--query-gpu=utilization.gpu,memory.used','--format=csv,noheader,nounits'],timeout=4,creationflags=subprocess.CREATE_NO_WINDOW).decode().strip().split(','))
        except Exception:gpu=mem=None
        mon.append(dict(t=time.perf_counter()-start,cpu=psutil.cpu_percent(),rss=rss,gpu=gpu,vram=mem))
start=time.perf_counter()
monitor=threading.Thread(target=collect,daemon=True)
monitor.start()
data=[]
if device=='gpu':
    voices.proc=subprocess.Popen([str(root/'.venv-voice/Scripts/python.exe'),'-B','-I','-X','utf8',str(root/'scripts/kokoro_worker.py'),'--gpu-benchmark'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=(out/'ort.log').open('wb'),creationflags=subprocess.CREATE_NO_WINDOW|subprocess.BELOW_NORMAL_PRIORITY_CLASS)
    for line in iter(voices.proc.stdout.readline,b''):
        if line.strip()==b'CUDAExecutionProvider':break
    else:raise RuntimeError('CUDA unavailable, no fallback')
hashes={}
for i,r in enumerate(sample):
    t=time.perf_counter()
    try:
        if device=='gpu':assert voices.proc.poll() is None
        blob=voices.render(r['spoken'],'af_heart',1.)
        rt=time.perf_counter()-t
        path=out/f'{i:03d}.wav'
        with tempfile.TemporaryDirectory(dir=out) as tmp:
            w,meta,_=audio.prepare(Path(tmp),blob,dict(min_seconds=.12,max_seconds=60))[1]
            os.replace(w,path)
        dup=hashes.setdefault(meta['sha256'],r['spoken'])!=r['spoken']
        report=voice_qc.inspect_wav(path,r['spoken'],expected_sha=meta['sha256'],duplicate=dup)
        data.append(dict(**r,file=path.name,synth=rt,qc=report,status=report['status'],elapsed=time.perf_counter()-t))
    except Exception as exc:
        data.append(dict(**r,status='FAIL',error=type(exc).__name__,elapsed=time.perf_counter()-t))
        if i<2:raise
    if (i+1)%10==0:print(i+1,round(time.perf_counter()-start,2),flush=True)
end=time.perf_counter()-start
stop.set();monitor.join(6);voices.close()
ok=[d for d in data if d['status']!='FAIL']
ts=sorted(d['elapsed'] for d in data)
secs=sum(d['qc']['duration_s'] for d in ok)
size=sum(d['qc']['bytes'] for d in ok)
def metric(k,fn):
    v=[r[k] for r in mon if r[k]!=None]
    return fn(v) if v else None
stats=dict(device=device,voice='af_heart',total_s=end,mean_s=statistics.mean(ts),p50_s=statistics.median(ts),p95_s=ts[94],max_s=ts[-1],cpu_pct=metric('cpu',statistics.mean),gpu_pct=metric('gpu',statistics.mean),rss_bytes=metric('rss',max),vram_MiB=metric('vram',max),success=len(ok),failed=100-len(ok),review=sum(d['status']=='REVIEW' for d in ok),audio_s=secs,bytes=size,rtf=end/secs,projected_s=end*47.04,projected_bytes=size*47.04,samples=len(mon),categories=dict(Counter(x['kind'] for x in data)))
for name,value in [('samples',mon),('stats',stats),('result',data)]:(out/(name+'.json')).write_text(json.dumps(value,ensure_ascii=False,indent=1),encoding='utf8')
print(stats)
