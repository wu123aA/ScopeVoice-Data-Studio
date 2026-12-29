"""Optional, offline-only Whisper baseline for the isolated comparison set. No production data access."""
import os, pathlib, hashlib, json, time, wave, sys, ctypes
here=pathlib.Path(__file__).resolve().parents[1]
src=here/'artifacts/v053'
out=here/'artifacts/v054/quality'
out.mkdir(exist_ok=True,parents=True)
for v in ('NUMBA_CACHE_DIR','TORCH_HOME','HF_HOME','XDG_CACHE_HOME','MPLCONFIGDIR'):
    p=out/'cache'/v;p.mkdir(exist_ok=True,parents=True)
    os.environ[v]=str(p)
os.environ.update(OMP_NUM_THREADS='2',MKL_NUM_THREADS='2',CUDA_VISIBLE_DEVICES='',HF_HUB_OFFLINE='1')
if sys.platform=='win32':
    dll=ctypes.windll.kernel32
    dll.SetPriorityClass(dll.GetCurrentProcess(),0x4000)
import whisper, torch, numpy as np
torch.set_num_threads(2)
model_file=pathlib.Path.home()/'.cache/whisper/base.pt'
sha=hashlib.sha256(model_file.read_bytes()).hexdigest()
if sha!=whisper._MODELS['base'].split('/')[-2]:raise RuntimeError('Local Whisper base checksum mismatch')
model=whisper.load_model(str(model_file),device='cpu')
options=whisper.DecodingOptions(language='en',task='transcribe',without_timestamps=True,fp16=False,temperature=0,sample_len=70)
tracks=json.loads((src/'player.json').read_text(encoding='utf8'))['tracks']
files={s:f for _,_,f,s in tracks}
result={}
start=time.monotonic()
with torch.inference_mode():
    for n in range(0,len(files),5):
        keys=list(files)[n:n+5]
        mels=[]
        for s in keys:
            f=src/'试听包/audio'/files[s]
            assert f.resolve().parent==(src/'试听包/audio').resolve()
            if not f.is_file() or hashlib.sha256(f.read_bytes()).hexdigest()!=s: continue
            with wave.open(str(f)) as w:
                assert (w.getframerate(),w.getsampwidth(),w.getnchannels())==(16000,2,1)
                signal=np.frombuffer(w.readframes(w.getnframes()),dtype='<i2').astype('float32')/32768.
            mels.append((s,whisper.log_mel_spectrogram(whisper.pad_or_trim(signal))))
        if not mels:continue
        got=whisper.decode(model,torch.stack([a for _,a in mels]),options)
        for (s,_),r in zip(mels,got):
            result[s]=dict(text=r.text.strip(),avg_logprob=round(float(r.avg_logprob),5))
        (out/'whisper.json').write_text(json.dumps(dict(model='OpenAI Whisper base',version=whisper.__version__,model_sha256=sha,language='en',device='cpu',seconds=round(time.monotonic()-start,2),tracks=len(tracks),decoded=len(result),results=result),ensure_ascii=False,indent=1),encoding='utf8')
        print(len(result),round(time.monotonic()-start,2),flush=True)
