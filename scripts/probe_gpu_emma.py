"""Isolated CUDA generation; no user audio, tasks, or live data."""
import os,sys,time,json,wave,subprocess,hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from backend import voices
t=time.perf_counter()
blob=voices.render('Set the frequency to ten megahertz.','bf_emma',1.,'cuda')
latency=time.perf_counter()-t
child=voices.proc.pid
table=subprocess.run(['nvidia-smi.exe','--query-compute-apps=pid,used_gpu_memory','--format=csv,noheader,nounits'],capture_output=True,text=True,timeout=8)
print('CUDA worker pid',child,'GPU processes:',table.stdout.strip())
with TemporaryDirectory(dir=root/'artifacts/v054') as folder:
    p=Path(folder)/'raw.wav'
    p.write_bytes(blob)
    with wave.open(str(p),'rb') as w:
        rate=w.getframerate();seconds=w.getnframes()/rate
        assert w.getnchannels()==1 and w.getsampwidth()==2 and .5<seconds<30
    out=root/'artifacts/v054/gpu-emma-test.wav'
    subprocess.run(['ffmpeg','-nostdin','-v','error','-y','-i',str(p),'-ar','16000','-ac','1','-c:a','pcm_s16le',str(out)],check=True,timeout=20)
    print(json.dumps(dict(provider=voices.proc_backend,seconds=seconds,latency=latency,sample_rate=rate,standard_sha256=hashlib.sha256(out.read_bytes()).hexdigest())))
voices.close()
