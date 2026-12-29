"""Persistent local Kokoro renderer. Each line is one private job."""
from pathlib import Path
import base64, io, json, sys, wave
import numpy as np
gpu='--gpu-benchmark' in sys.argv
if gpu:
    import os
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'.voice-gpu'))
    lib=Path(os.environ['SCOPEVOICE_TORCH_DLL_DIR'])
    handle=os.add_dll_directory(str(lib))
    os.environ['PATH']=str(lib)+os.pathsep+os.environ['PATH']
import onnxruntime as rt
if gpu:
    assert 'CUDAExecutionProvider' in rt.get_available_providers()
    rt.preload_dlls(directory=str(lib))
from kokoro_onnx import Kokoro

base=Path(__file__).resolve().parents[1]/'models/kokoro-v1'
op=rt.SessionOptions()
op.intra_op_num_threads=3
op.inter_op_num_threads=1
op.add_session_config_entry('session.intra_op.allow_spinning','0')
session=rt.InferenceSession(str(base/'kokoro-v1.0.onnx'),sess_options=op,providers=[('CUDAExecutionProvider',{'cudnn_conv_algo_search':'HEURISTIC','gpu_mem_limit':2684354560}), 'CPUExecutionProvider'] if gpu else ['CPUExecutionProvider'])
if gpu:
    assert session.get_providers()[0]=='CUDAExecutionProvider'
    session.disable_fallback()
    print(session.get_providers()[0],flush=True)
model=Kokoro.from_session(session,str(base/'voices-v1.0.bin'))
def generate(text,voice,speed):
    lang='en-gb' if voice.startswith('b') else 'en-us'
    # In spelled acronyms eSpeak treats 'A' as a weak article. Supply the letter name only inside these spans.
    import re
    chunks=re.split(r'(?<!\w)([A-Z](?: +[A-Z]){1,})(?!\w)',text)
    ph=[]
    for i,part in enumerate(chunks):
        if not part.strip():continue
        if i%2:
            ph.extend('ˈeɪ' if x=='A' else model.tokenizer.phonemize(x,lang) for x in part.split())
        else:ph.append(model.tokenizer.phonemize(part,lang))
    data,rate=model.create(' '.join(ph),voice=voice,speed=speed,lang=lang,trim=False,is_phonemes=True)
    assert np.isfinite(data).all() and .12<len(data)/rate<=60
    buf=io.BytesIO()
    with wave.open(buf,'wb') as f:
        f.setparams((1,2,rate,0,'NONE','not compressed'))
        f.writeframes((np.clip(data,-1,1)*32767).astype('<i2').tobytes())
    return buf.getvalue()
for line in sys.stdin:
    try:
        result=generate(**json.loads(line))
        print(base64.b64encode(result).decode(),flush=True)
    except Exception as exc:
        print('!'+type(exc).__name__,flush=True)
