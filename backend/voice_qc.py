"""Offline technical QC for 16 kHz mono PCM16 guide audio. Does not approve labels or pronunciation."""
from array import array
from pathlib import Path
import hashlib, io, math, re, struct, sys, wave

RATE = 16000
FRAME_S = .02
SILENCE_DB = -45
MIN_CLIP = 32760

def _db(value):
    return round(20*math.log10(max(value/32768, 10**-6)), 3)

def _rms(samples):
    return math.sqrt(sum(x*x for x in samples)/len(samples))

def _duration_gaps(is_active, n, rate, frame):
    start=next((i for i,x in enumerate(is_active) if x),len(is_active))
    stop=next((i+1 for i in range(len(is_active)-1,-1,-1) if is_active[i]),0)
    lead=min(n,start*frame)
    tail=n-min(n,stop*frame)
    voiced=sum(min(frame,n-i*frame) for i,x in enumerate(is_active) if x)
    gap=max_gap=0
    for voiced_frame in is_active[start:stop]:
        gap=0 if voiced_frame else gap+frame
        max_gap=max(gap,max_gap)
    return dict(lead_s=round(lead/rate,4),tail_s=round(tail/rate,4),effective_s=round(voiced/rate,4),
                silence_ratio=round(1-voiced/n,6),max_pause_s=round(max_gap/rate,4))

def inspect_wav(path, spoken='', *, expected_sha='', duplicate=False, revision_ok=True):
    """Return JSON-safe technical data, errors block use, warnings ask for separate review.

    Ratios are fractions 0..1. Reject size and structural anomalies before decoding.
    Duplicate means identical audio used by different readings, determined by caller.
    """
    p=Path(path)
    errors=[];warnings=[]
    r=dict(status='FAIL',errors=errors,warnings=warnings,exists=False,decoded=False,bytes=0,sha256='',
           duration_s=0,encoding='',sample_rate=0,channels=0,bit_depth=0,lead_s=None,tail_s=None,
           rms_dbfs=None,peak_dbfs=None,clip_ratio=None,silence_ratio=None,effective_s=None,
           max_pause_s=None,suspect_cut=False,duplicate=bool(duplicate),revision_ok=bool(revision_ok))
    if not revision_ok:errors.append('语料或读法版本不匹配')
    if duplicate:warnings.append('不同读法共享相同音频')
    if not spoken.strip():warnings.append('读法为空')
    elif re.search(r'[/\\%µμΩ²±−]|[0-9]|\b[A-Z]{2,}\b|[一-鿿]',spoken):warnings.append('有未展开的数字、单位或术语')
    try:
        if not p.is_file():errors.append('示范音文件不存在');return r
        r.update(exists=True,bytes=p.stat().st_size)
        if not 44<=r['bytes']<=16*1024*1024:errors.append('WAV 大小异常');return r
        blob=p.read_bytes()
        r['sha256']=hashlib.sha256(blob).hexdigest()
        if expected_sha and r['sha256']!=expected_sha:errors.append('文件哈希不一致')
        if blob[:4]!=b'RIFF' or blob[8:12]!=b'WAVE' or struct.unpack_from('<I',blob,4)[0]+8!=len(blob):
            errors.append('WAV 容器长度或标记错误');return r
        pos=12; chunks=[]
        while pos+8<=len(blob):
            tag,size=struct.unpack_from('<4sI',blob,pos)
            if tag==b'data':chunks.append(size)
            pos+=8+size+(size&1)
        if pos!=len(blob) or len(chunks)!=1:errors.append('WAV 分块不完整或含多个数据区');return r
        with wave.open(io.BytesIO(blob)) as w:
            n=w.getnframes();rate=w.getframerate();ch=w.getnchannels();bits=w.getsampwidth()*8
            r.update(sample_rate=rate,channels=ch,bit_depth=bits,duration_s=round(n/rate,6),
                     encoding='PCM' if w.getcomptype()=='NONE' else w.getcomptype())
            pcm=w.readframes(n)
            if n==0 or len(pcm)!=n*ch*w.getsampwidth() or len(pcm)!=chunks[0]:
                errors.append('音频帧数或长度错误');return r
            r['decoded']=True
            if (rate,ch,bits,r['encoding'])!=(RATE,1,16,'PCM'):
                errors.append('应为 16 kHz 单声道 16 位 PCM');return r
        x=array('h');x.frombytes(pcm)
        if sys.byteorder=='big':x.byteswap()
        frame=int(FRAME_S*rate)
        threshold=32768*10**(SILENCE_DB/20)
        active=[_rms(x[i:i+frame])>=threshold for i in range(0,n,frame)]
        r.update(_duration_gaps(active,n,rate,frame))
        r.update(rms_dbfs=_db(_rms(x)),peak_dbfs=_db(max(map(abs,x))),
                 clip_ratio=round(sum(abs(a)>=MIN_CLIP for a in x)/n,7))
        if not .12<=n/rate<=60:errors.append('时长超出允许范围')
        if not any(active) or r['effective_s']<.08:errors.append('有效信号过短或无声')
        if r['clip_ratio']>=.01:errors.append('严重削波')
        elif r['clip_ratio']>=.0001:warnings.append('疑似削波')
        if r['rms_dbfs']< -35 or r['rms_dbfs']> -8:warnings.append('平均电平异常')
        if r['silence_ratio']>.60:warnings.append('静音比例偏高')
        if r['max_pause_s']>=.65:warnings.append('句内停顿过长')
        if r['lead_s']>=.8 or r['tail_s']>=.8:warnings.append('首尾静音过长')
        if r['lead_s']<.02 or r['tail_s']<.02:
            r['suspect_cut']=True;warnings.append('边界有信号，复核首尾')
        tokens=len(spoken.split())
        if tokens>=4 and (n/rate<tokens*.09 or n/rate>tokens*1.25):warnings.append('时长与读法长度不相称')
    except (OSError,EOFError,wave.Error,ValueError,struct.error,ZeroDivisionError,OverflowError):
        errors.append('文件读取或解码失败')
    r['status']='FAIL' if errors else 'REVIEW' if warnings else 'PASS'
    return r
