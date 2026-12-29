"""Upload receipt is returned only after original and verified WAV are durable."""
import json, os, re, shutil, subprocess, tempfile, wave, threading
from pathlib import Path
from datetime import datetime
from fastapi import APIRouter, Depends, Form, UploadFile, Request, HTTPException
from fastapi.responses import FileResponse
from .db import db, uid, now, digest, one, rows, DATA
from .security import admin, require
from .campaigns import authorized, task, session, check_available
from .qc import measure
from . import examples

router=APIRouter(prefix='/api')
slots=threading.BoundedSemaphore(3)
MAX=16*1024**2
FORMATS={'wav':('wav','audio/wav'),'matroska':('webm','audio/webm'),'ogg':('ogg','audio/ogg'),'mov':('m4a','audio/mp4')}
INPUT=['-protocol_whitelist','file','-format_whitelist','wav,matroska,webm,mov,mp4,m4a,3gp,3g2,mj2,ogg']

def tool(args):
    try:
        p=subprocess.run(args,capture_output=True,timeout=20,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    except (FileNotFoundError,subprocess.TimeoutExpired):
        raise HTTPException(503,'音频工具不可用或处理超时，请保留原录音重试')
    require(p.returncode==0,'音频文件无法完整解码，请检查源文件或重新录制',422)
    return p.stdout

def probe(path):
    buf=tool(['ffprobe','-v','error',*INPUT,'-show_entries',
      'format=format_name:stream=codec_type,codec_name,sample_rate,channels,bits_per_sample','-of','json',str(path)])
    data=json.loads(buf)
    streams=data.get('streams',[])
    fmt=data.get('format',{}).get('format_name','').split(',')[0]
    require(fmt in FORMATS and len(streams)==1 and streams[0].get('codec_type')=='audio','仅支持单音频流的 WAV、WebM、Ogg 或 MP4',422)
    s=streams[0]
    rate=int(s.get('sample_rate',0))
    ch=int(s.get('channels',0))
    require(8000<=rate<=192000 and ch in (1,2),'不支持的采样率或声道数',422)
    ext,mime=FORMATS[fmt]
    codec=s.get('codec_name','')
    require(codec.startswith('pcm_') or codec in ('opus','aac','alac','vorbis','flac'),'录音编码不受支持',422)
    return dict(format=ext,codec=codec,sample_rate=rate,channels=ch,bit_depth=s.get('bits_per_sample') or None,
                size=path.stat().st_size,mime=mime,sha256=digest(path.read_bytes()))

def prepare(folder,blob,t):
    raw=folder/'source'
    wav=folder/'standard.wav'
    with raw.open('xb') as f:
        f.write(blob)
        f.flush()
        os.fsync(f.fileno())
    original=probe(raw)
    tool(['ffmpeg','-nostdin','-v','error','-xerror','-n',*INPUT,'-i',str(raw),'-t','62',
          '-map','0:a:0','-map_metadata','-1','-vn','-ac','1','-ar','16000','-c:a','pcm_s16le',str(wav)])
    with wav.open('rb+') as f:
        os.fsync(f.fileno())
    standard=probe(wav)
    require(standard['codec']=='pcm_s16le' and standard['channels']==1 and standard['sample_rate']==16000 and standard['bit_depth']==16,'训练音频规格校验失败',422)
    with wave.open(str(wav),'rb') as w:
        count=w.getnframes()
        require(count>0 and len(w.readframes(count))==count*2,'音频为空或末尾损坏',422)
        seconds=count/16000
    require(seconds+0.02>=t['min_seconds'],f"录音不足 {t['min_seconds']} 秒，请重录",422)
    require(seconds<=t['max_seconds']+0.5,f"录音超过 {t['max_seconds']} 秒，请重录",422)
    for meta in (original,standard):
        meta.update(duration=seconds,id=uid())
    if original['format']=='wav' and original['codec']=='pcm_s16le':
        with wave.open(str(raw),'rb') as w:
            original['duration']=w.getnframes()/w.getframerate()
    return [(raw,original,'raw'),(wav,standard,'standard')]

def prior(c,a,t,rid,upload,take,sha):
    record=one(c,"""SELECT r.id,r.assignment_id,r.take_no,h.sha256 FROM recordings r
          JOIN audio_assets h ON h.recording_id=r.id AND h.role='raw' WHERE r.upload_id=?""",(upload,))
    if record:
        require((record['id'],record['assignment_id'],record['take_no'],record['sha256'])==(rid,a['id'],take,sha),
                '上传编号与已保存的文件或指令冲突，未覆盖原录音',409)
        return dict(recording_id=rid,sha256=sha,current=a['current_playable_recording_id']==rid)
    require(t['status']=='open','任务已暂停或结束，请保留录音并联系发布者',409)
    check_available(c,t,a)
    bad=one(c,'SELECT * FROM failed_attempts WHERE upload_id=?',(upload,))
    if bad:require((bad['assignment_id'],bad['recording_id'],bad['take_no'],bad['sha256'])==(a['id'],rid,take,sha),'上传编号已关联其他尝试',409)
    require(t['allow_retake'] or a['audio_status']=='returned' or not a['current_playable_recording_id'],'本任务不允许提交后重录',409)
    require(not one(c,'SELECT id FROM recordings WHERE id=? OR (assignment_id=? AND take_no=?)',
                     (rid,a['id'],take)),'该录音版本已存在，请刷新任务检查记录',409)

@router.post('/c/{token}/upload')
def upload(token:str,req:Request,file:UploadFile,assignment_id:str=Form(),recording_id:str=Form(),
           upload_id:str=Form(),take_no:int=Form(gt=0,le=1000000),route:str=Form(),
           recorded_at:str=Form(),device_json:str=Form('{}')):
    rid=recording_id
    require(all(re.fullmatch(r'[a-zA-Z0-9_-]{8,80}',x) for x in (rid,upload_id)),'上传编号格式错误')
    require(route in ('pcm','mediarecorder') and len(device_json)<=8192,'录音路径或设备参数无效')
    try:
        require(isinstance(json.loads(device_json),dict),'设备信息格式错误')
        datetime.fromisoformat(recorded_at)
    except (ValueError,TypeError):
        raise HTTPException(400,'录音时间或设备信息格式错误')
    blob=file.file.read(MAX+1)
    require(0<len(blob)<=MAX,'录音文件为空或超过 16 MB',413)
    sha=digest(blob)
    supplied=json.loads(device_json).get('local_sha256')
    require(supplied is None or supplied==sha,'原音校验不一致，未提交，请保留本地录音后重试',409)
    with db() as c:
        t,s,a=authorized(c,req,token,assignment_id)
        old=prior(c,a,t,rid,upload_id,take_no,sha)
        if old:
            return old
    require(shutil.disk_usage(DATA).free>128*1024**2,'服务端存储空间不足，请保留录音',507)
    require(slots.acquire(timeout=10),'处理队列繁忙，请稍后重试',503)
    try:
        with tempfile.TemporaryDirectory(dir=DATA/'temporary') as scratch:
            try:
                assets=prepare(Path(scratch),blob,t)
                state,metrics=measure(assets[1][0],a['text'],t)
            except HTTPException as e:
                if e.status_code==422:
                    with db(True) as c:
                        c.execute('INSERT OR IGNORE INTO failed_attempts VALUES(?,?,?,?,?,?)',(assignment_id,rid,upload_id,take_no,sha,now()))
                raise
            saved=[]
            try:
                # Recheck after decoding. Only the short publication section takes the write lock.
                with db(True) as c:
                    t,s,a=authorized(c,req,token,assignment_id)
                    old=prior(c,a,t,rid,upload_id,take_no,sha)
                    if old:
                        return old
                    prev=one(c,'SELECT id FROM recordings WHERE assignment_id=? AND take_no<? ORDER BY take_no DESC LIMIT 1',(a['id'],take_no))
                    c.execute('INSERT INTO recordings VALUES(?,?,?,?,?,?,?,?,?,?)',(rid,a['id'],s['session_id'],take_no,upload_id,route,device_json,recorded_at,now(),prev['id'] if prev else None))
                    examples.attempt(c,a,rid,json.loads(device_json),sha,assets[1][1]['sha256'])
                    following=one(c,'SELECT id FROM recordings WHERE assignment_id=? AND take_no>? ORDER BY take_no LIMIT 1',(a['id'],take_no))
                    if following:
                        c.execute('UPDATE recordings SET supersedes_id=? WHERE id=?',(rid,following['id']))
                    parent=None
                    for path,meta,role in assets:
                        key=f"audio/{role}/{t['campaign_id']}/{meta['id']}.{meta['format']}"
                        dst=DATA/key
                        dst.parent.mkdir(parents=True,exist_ok=True)
                        path.rename(dst)
                        saved.append(dst)
                        c.execute('INSERT INTO audio_assets VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                              (meta['id'],rid,parent,role,key,meta['sha256'],meta['size'],meta['format'],meta['codec'],
                               meta['sample_rate'],meta['channels'],meta['duration'],meta['bit_depth'],meta['mime']))
                        parent=meta['id']
                    c.execute('INSERT INTO recording_reviews(recording_id,qc_state,qc_json) VALUES(?,?,?)',(rid,state,metrics))
                    policy=t['label_policy'] if t['kind']=='read' else 'manual'
                    candidate,source=None,'manual'
                    if policy=='auto' and a['asr']:candidate,source=a['asr'],'source_asr_label'
                    elif policy in ('auto','prompt'):candidate,source=a['text'],'prompt_text'
                    elif policy=='custom' and a['custom_label']:candidate,source=a['custom_label'],'custom_label'
                    c.execute('''INSERT INTO annotations(id,recording_id,label_revision,candidate_label,label_source,created_at)
                                 VALUES(?,?,1,?,?,?)''',(uid(),rid,candidate,source,now()))
                    current=take_no>a['last_no']
                    if current:
                        c.execute('UPDATE assignments SET latest_take_id=?,current_playable_recording_id=?,skipped=0,released=0,lease_until=NULL WHERE id=?',(rid,rid,a['id']))
                return dict(recording_id=rid,sha256=sha,current=current)
            except BaseException:
                for path in saved:
                    path.unlink(missing_ok=True)
                raise
    finally:
        slots.release()

@router.get('/recordings')
def recordings(campaign_id:str='',user=Depends(admin)):
    with db() as c:
        result=rows(c,"""SELECT * FROM active_recordings WHERE withdrawn_at IS NULL AND
                       (?='' OR campaign_id=?) ORDER BY received_at DESC""",(campaign_id,campaign_id))
        for row in result:
            examples.augment(c,row)
            row['is_current']=bool(row['is_current'])
            row['qc']=json.loads(row.pop('qc_json'))
            row['qc'].pop('peaks',None)
            row['latest_attempt_no']=c.execute('''SELECT max(coalesce((SELECT max(take_no) FROM recordings WHERE assignment_id=?),0),
                    coalesce((SELECT max(take_no) FROM failed_attempts WHERE assignment_id=?),0))''',(row['assignment_id'],row['assignment_id'])).fetchone()[0]
            row['candidate_label']=row['candidate_label'] or ''
            for meta in rows(c,'SELECT * FROM audio_assets WHERE recording_id=?',(row['id'],)):
                row[meta['role']]=meta
        return result

def deliver(c,rid,role,download):
    meta=require(one(c,'''SELECT h.* FROM audio_assets h JOIN active_recordings r ON r.id=h.recording_id
        WHERE r.withdrawn_at IS NULL AND h.recording_id=? AND h.role=?''',(rid,role)),'录音不可用',404)
    path=DATA/meta['storage_key']
    require(path.is_file(),'音频文件缺失',404)
    require(digest(path.read_bytes())==meta['sha256'],'音频文件校验失败，请重新检测',409)
    return FileResponse(path,media_type=meta['mime'],filename=f'{rid}_{role}.{meta["format"]}',
                        content_disposition_type='attachment' if download else 'inline')

@router.get('/recordings/{rid}/{role}')
def fetch_asset(rid:str,role:str,download:bool=False,user=Depends(admin)):
    with db() as c:
        return deliver(c,rid,role,download)

@router.get('/c/{token}/audio/{rid}/{role}')
def personal(token:str,rid:str,role:str,req:Request):
    with db() as c:
        s=require(session(c,req,task(c,token)),'请先领取任务',403)
        require(one(c,'SELECT id FROM active_recordings WHERE id=? AND consent_id=?',(rid,s['consent_id'])),'无录音访问权限',403)
        return deliver(c,rid,role,False)
