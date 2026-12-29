"""Signal measurements are advisory. No audio editing or ASR decisions."""
from array import array
import math,wave,re,json,sys
from fastapi import HTTPException
from .db import DATA,digest

def measure(path,prompt,rules):
    with wave.open(str(path),'rb') as w:
        hz=w.getframerate()
        if (hz,w.getnchannels(),w.getsampwidth(),w.getcomptype())!=(16000,1,2,'NONE'):raise ValueError()
        frames=w.getnframes()
        samples=array('h',w.readframes(frames))
        if sys.byteorder!='little':samples.byteswap()
        if not frames or frames!=len(samples):raise ValueError()
    seconds=frames/hz
    peak=max(map(abs,samples))/32768
    rms=math.sqrt(sum(x*x for x in samples)/frames)/32768
    blocks=[samples[i:i+320] for i in range(0,frames,320)]
    levels=[math.sqrt(sum(x*x for x in b)/len(b))/32768 for b in blocks]
    sound=sum(len(b) for b,x in zip(blocks,levels) if x>=.01)
    step=max(1,math.ceil(frames/360))
    peaks=[round(max(map(abs,samples[i:i+step]))/32768,4) for i in range(0,frames,step)]
    short=len(re.sub(r'\W','',prompt))<=5
    threshold=rules['short_seconds' if short else 'sentence_seconds']
    flags=[]
    if seconds<threshold: flags.append('短词偏短' if short else '句子偏短')
    if rms<.012:flags.append('音量较低')
    if peak>=.999:flags.append('可能削波')
    if sound<.2*frames:flags.append('静音较多')
    if levels[0]>.025:flags.append('开头可能截断')
    if levels[-1]>.025:flags.append('末尾可能截断')
    metrics=dict(rms=round(rms,6),peak=round(peak,6),silence=round(1-sound/frames,4),active_seconds=round(sound/hz,3),
         duration=seconds,threshold=threshold,short=short,warnings=flags,peaks=peaks)
    return ('warning' if flags else 'ok'),json.dumps(metrics,ensure_ascii=False)

def inspect(record,assets,rules):
    from .audio import probe,tool,INPUT
    try:
        for asset in assets:
            path=DATA/asset['storage_key']
            meta=probe(path)
            for field in ('sha256','sample_rate','codec','channels','format','bit_depth'):
                if meta[field]!=asset[field]:raise ValueError()
            if asset['role']=='raw':
                tool(['ffmpeg','-nostdin','-v','error','-xerror',*INPUT,'-i',str(path),'-f','null','-'])
            else:
                state,metrics=measure(path,record['prompt_text'],rules)
                if abs(json.loads(metrics)['duration']-asset['duration'])>.001:raise ValueError()
        return state,metrics
    except HTTPException as e:
        if e.status_code==503:raise
    except (ValueError,OSError,wave.Error,EOFError):
        pass
    return 'damaged',json.dumps({'warnings':['文件缺失、解码失败或与原始规格及哈希不符']},ensure_ascii=False)
