"""SQLite queue. The administrator process owns a single consumer."""
import json,re,subprocess,threading,time
from typing import Literal
from pydantic import BaseModel,Field
from fastapi import APIRouter,Depends
from . import examples as ex, voices,lexicon,voice_qc,readings
from .db import db,one,rows,now,uid,digest
from .security import admin,require

router=APIRouter(prefix='/api/voice',dependencies=[Depends(admin)])
class Sound(BaseModel):
    voice:Literal['zira','af_heart','af_bella','am_michael','bf_emma']='zira'
    speed:float=Field(default=1,ge=.75,le=1.25,allow_inf_nan=False)
    version:Literal['v1','v2']='v2'
class Preset(Sound):
    name:str=Field(min_length=1,max_length=60)
    default:bool=False
    terms:dict[str,str]={}
class Request(ex.Batch):
    request_id:str=Field(pattern='^[a-zA-Z0-9_-]{12,80}$')
    sound:Sound=Sound()
    include_ready:bool=False
    scope:Literal['all','changed','failed','missing']='all'
    preview_hash:str=''
    trial:bool=False

@router.get('/presets')
def presets():
    with db() as c:
        return dict(kokoro=voices.available(),voices=voices.VOICES,presets=[json.loads(x[0])|{'default':bool(x[1])} for x in c.execute('SELECT config,chosen FROM voice_presets ORDER BY rowid DESC')])

@router.post('/presets')
def save_preset(p:Preset):
    require(p.name.strip(),'预设名称不能为空')
    with db(True) as c:
        if p.default:c.execute('UPDATE voice_presets SET chosen=0')
        c.execute('INSERT OR REPLACE INTO voice_presets VALUES(?,?,?)',(p.name,p.model_dump_json(),int(p.default)))
    return presets()

def source(sound):
    return ('Zira Desktop / SAPI' if sound.voice=='zira' else 'Kokoro-82M v1.0 / '+sound.voice)+f' · {sound.speed:g}× · '+sound.version

def proposal(c,b):
    require(len(set(b.ids))==len(b.ids),'勾选有重复，请重新选择')
    items=ex.catalogue(c,b.ids)
    plan=ex.plan(c,items,b.options,version=b.sound.version,regenerate=True)
    out=[]
    version=lexicon.active(c)[0] if b.sound.version!='v1' else -1
    for x in items:
        key=x['revision_id']
        row=plan.get(key,{})
        prior=row.get('ready_id')
        old=prior or row.get('previous_id')
        reason=''
        if row.get('language')!='en':reason='非英文固定句'
        elif prior and not b.include_ready:reason='保护已确认版本'
        elif b.scope=='missing' and old:reason='已有示范音'
        elif b.scope=='changed' and (not old or row['previous']==row['spoken']):reason='读法未改变'
        elif b.scope=='failed' and not row['last_failed']:reason='上次未失败'
        spoken=row.get('spoken','')
        risk=''
        if re.search(r'[/\\−µμ]|(?<![A-Za-z])\d|\b[A-Z]{2,}\b|[一-鿿]',spoken) or len(spoken)>600:
            risk='数字、单位或术语需听审'
        elif key not in b.options.overrides and any(t not in b.options.terms for t in re.findall(r'\b(?:MISO|MOSI|CAN)\b',x['text'])):
            risk='请确认术语拼读，或配置术语读法后重生成'
        risk=readings.ambiguities(spoken) or risk
        if readings.RAW.search(spoken):reason='含原始字节，需指定单条完整读法'
        out.append(dict(lex_version=version,rev=key,text=x['text'],spoken=spoken,previous=old,prior_ready=prior,note=reason,risk=risk))
    return out

def preview_of(data,body):
    sig=digest(json.dumps([data,body.sound.model_dump(),body.options.model_dump()],sort_keys=True))
    valid=[r for r in data if not r['note']]
    representatives=[valid[i*len(valid)//min(8,len(valid))] for i in range(min(8,len(valid)))]
    return dict(lex_version=data[0]['lex_version'],total=len(data),old=sum(bool(r['previous']) for r in data),skip=len(data)-len(valid),valid=len(valid),
        raw=sum('原始字节' in r['note'] for r in data),risks=sum(bool(r['risk']) for r in valid),source=source(body.sound),sample=representatives,hash=sig)

@router.post('/preview')
def preview(body:Request):
    with db() as c:
        c.execute('BEGIN')
        return preview_of(proposal(c,body),body)

@router.post('/batches')
def enqueue(body:Request,user=Depends(admin)):
    key=body.request_id
    sig=digest(body.model_dump_json())
    with db() as c:
        old=one(c,'SELECT * FROM voice_batches WHERE id=?',(key,))
        if old:
            require(old['signature']==sig,'请求编号冲突',409)
            return dict(id=key)
        c.execute('BEGIN')
        data=proposal(c,body)
        plan=preview_of(data,body)
    require(plan['valid'],'没有可执行的条目，请核对筛选及已确认保护')
    require(body.preview_hash==plan['hash'],'语料状态或设置已变化，请重新预览',409)
    require(body.sound.voice=='zira' or voices.available(),'Kokoro 不可用，未自动切换引擎')
    if body.trial:data=plan['sample']
    settings=json.dumps(dict(body.model_dump(exclude={'ids','preview_hash','request_id'}),lex_version=plan['lex_version']),ensure_ascii=False)
    with db(True) as c:
        old=one(c,'SELECT * FROM voice_batches WHERE id=?',(key,))
        if old:
            require(old['signature']==sig,'请求编号冲突',409)
            return dict(id=key)
        require(plan['lex_version'] in (-1,lexicon.active(c)[0]),'词典已变化，请重新预览',409)
        c.execute("INSERT INTO voice_batches VALUES(?,?,?,?,?,'running')",(key,sig,now(),user['id'],settings))
        c.executemany("INSERT INTO voice_jobs(batch_id,rev,text,spoken,previous,prior_ready,state,note,risk) VALUES(?,?,?,?,?,?,?,?,?)",
            [(key,x['rev'],x['text'],x['spoken'],x['previous'],x['prior_ready'],'skipped' if x['note'] else 'queued',x['note'],x['risk']) for x in data])
    return dict(id=key)

@router.get('/batches')
def batches():
    with db() as c:
        data=rows(c,"""SELECT b.id,b.created_at,b.state,b.settings,count(*) total,sum(j.state='success') success,
        sum(j.state='failed') failed,sum(j.state='skipped') skipped,sum(j.state='cancelled') cancelled,
        sum(j.state IN ('queued','running')) remaining,sum(j.adopted) adopted,sum(j.identical) identical,avg(q.seconds) elapsed_avg,max(CASE WHEN j.state='running' THEN j.text END) processing,sum(CASE WHEN json_extract(q.report,'$.status')='REVIEW' THEN 1 ELSE 0 END) review_count
        FROM voice_batches b JOIN voice_jobs j ON j.batch_id=b.id LEFT JOIN voice_inspections q ON q.output=j.output GROUP BY b.id ORDER BY b.rowid DESC""")
        for x in data:
            settings=json.loads(x.pop('settings'))
            x['source']=source(Sound(**settings['sound']))+(' · GPU CUDA' if settings.get('backend')=='cuda' else ' · CPU')
            x['trial']=settings['trial']
            x['lex_version']=settings.get('lex_version')
            x['eta']=round(x['remaining']*x['elapsed_avg']) if x['elapsed_avg'] else None
            x['terms']=settings['options']['terms']
        return data

@router.get('/batches/{key}')
def detail(key:str):
    with db() as c:
        return rows(c,"""SELECT j.*,d.spoken old_text,d.source old_source,q.seconds,json_extract(q.report,'$.status') qc,
            json_extract(q.report,'$.rms_dbfs') rms,json_extract(q.report,'$.duration_s') duration FROM voice_jobs j
            LEFT JOIN voice_inspections q ON q.output=j.output
            LEFT JOIN demos d ON d.id=j.previous WHERE j.batch_id=? ORDER BY j.rowid""",(key,))

class Control(BaseModel):
    action:Literal['pause','resume','cancel','retry','adopt','rollback','keep']
    ids:list[str]=[]
    reviewed:bool=False
    terms:dict[str,str]|None=None

def active(c,rev):
    row=one(c,'SELECT asset FROM voice_choices WHERE rev=?',(rev,))
    if row:return row['asset']
    found=one(c,"""SELECT d.id FROM demos d LEFT JOIN voice_jobs j ON j.output=d.id
       WHERE d.revision_id=? AND d.status='ready' AND j.output IS NULL ORDER BY d.rowid DESC LIMIT 1""",(rev,))
    return found and found['id']

@router.post('/batches/{key}')
def control(key:str,cmd:Control):
    targets=set(cmd.ids)
    verified={}
    if cmd.action in ('adopt','rollback'):
        # Read content-addressed assets before taking a write lock. Recheck IDs at commit.
        field='output' if cmd.action=='adopt' else 'prior_ready'
        with db() as c:
            assets=rows(c,f"""SELECT j.rev,d.id,d.wav_hash FROM voice_jobs j JOIN demos d ON d.id=j.{field}
                WHERE j.batch_id=? AND j.state='success' AND d.status IN ('ready','pending')""",(key,))
        for a in assets:
            if targets and a['rev'] not in targets:continue
            try:
                if digest((ex.STORE/(a['wav_hash']+'.wav')).read_bytes())==a['wav_hash']:
                    verified[a['rev']]=a['id']
            except OSError:pass
    with db(True) as c:
        b=require(one(c,'SELECT * FROM voice_batches WHERE id=?',(key,)),'批次不存在',404)
        action=cmd.action
        if action in ('pause','resume','cancel','retry'):
            if action=='cancel':
                c.execute("UPDATE voice_jobs SET state='cancelled',note='未启动，已取消' WHERE batch_id=? AND state='queued'",(key,))
                c.execute("UPDATE voice_batches SET state='cancelled' WHERE id=? AND state IN ('paused','running')",(key,))
            elif action=='retry':
                n=c.execute("UPDATE voice_jobs SET state='queued',note='',output=NULL WHERE batch_id=? AND state='failed'",(key,)).rowcount
                if n:c.execute("UPDATE voice_batches SET state='running' WHERE id=?",(key,))
            else:
                prev,new=('running','paused') if action=='pause' else ('paused','running')
                c.execute("UPDATE voice_batches SET state=? WHERE id=? AND state=?",(new,key,prev))
            return dict(ok=True)
        cfg=json.loads(b['settings'])
        if action=='adopt':
            require(cfg.get('lex_version',0) in (-1,lexicon.active(c)[0]),'词典版本已变化，请重新预览并生成受影响的条目',409)
            require(cmd.terms is None or cmd.terms==cfg['options']['terms'],'词典已改变，请恢复该预设或重新生成',409)
        count=0;blocked=[]
        for j in rows(c,"SELECT * FROM voice_jobs WHERE batch_id=? AND state='success'",(key,)):
            rev=j['rev']
            if targets and rev not in targets:continue
            if action=='keep':
                if not j['adopted']:c.execute("UPDATE voice_jobs SET note='保留旧版' WHERE output=?",(j['output'],))
                continue
            if action=='rollback':
                if not j['adopted']:continue
                if active(c,rev)!=j['output'] or verified.get(rev)!=j['prior_ready']:blocked.append(rev);continue
                c.execute('INSERT OR REPLACE INTO voice_choices VALUES(?,?)',(rev,j['prior_ready']))
                c.execute("UPDATE voice_jobs SET adopted=0,note='已回滚' WHERE output=?",(j['output'],))
            else:
                if j['adopted'] or (not targets and j['note']=='保留旧版'):continue
                reason=''
                qc=one(c,"SELECT json_extract(report,'$.status') status FROM voice_inspections WHERE output=?",(j['output'],))
                if qc and qc['status']=='FAIL':reason='自动质检失败'
                elif verified.get(rev)!=j['output']:reason='候选音频缺失或校验失败'
                elif not one(c,'SELECT 1 FROM current_items WHERE revision_id=?',(rev,)):reason='语料版本已改变'
                elif active(c,rev)!=j['prior_ready']:reason='当前版本已改变'
                elif j['risk'] and not(cmd.reviewed and len(targets)==1):reason='需单独核对'
                if reason:
                    blocked.append(rev)
                    c.execute('UPDATE voice_jobs SET note=? WHERE output=?',(reason,j['output']))
                    continue
                c.execute("UPDATE demos SET status='ready',confirmed_at=? WHERE id=?",(now(),j['output']))
                c.execute("UPDATE voice_jobs SET adopted=1,note='已采用' WHERE output=?",(j['output'],))
                c.execute('INSERT OR REPLACE INTO voice_choices VALUES(?,?)',(rev,j['output']))
            count+=1
        return dict(changed=count,blocked=len(blocked))

def recover():
    with db(True) as c:
        # A file may already have been saved before interruption. Reuse only this job's
        # own output and complete the interrupted inspection before offering adoption.
        c.execute("""UPDATE voice_jobs SET state=CASE WHEN batch_id IN (SELECT id FROM voice_batches WHERE state='cancelled')
              THEN 'cancelled' ELSE 'queued' END WHERE state='running'""")

def step():
    with db() as c:
        if not one(c,"SELECT 1 FROM voice_batches WHERE state='running'"):return False
    with db(True) as c:
        for b in rows(c,"""SELECT id FROM voice_batches WHERE state='running' AND NOT EXISTS
            (SELECT 1 FROM voice_jobs WHERE batch_id=voice_batches.id AND state IN ('queued','running'))"""):
            c.execute("UPDATE voice_batches SET state='done' WHERE id=?",(b['id'],))
            c.execute("INSERT INTO voice_events(stamp,batch_id,kind,detail) VALUES(?,?,'done','批次生成结束，请查看质检结果')",(now(),b['id']))
        j=one(c,"""SELECT j.*,b.settings FROM voice_jobs j JOIN voice_batches b ON b.id=j.batch_id
              WHERE b.state='running' AND j.state='queued' ORDER BY j.rowid LIMIT 1""")
        if not j:return False
        cfg=json.loads(j['settings'])
        sound=Sound(**cfg['sound'])
        key=j['output'] or ex.queue(c,dict(revision_id=j['rev'],spoken=j['spoken']),'Batch · '+source(sound)+(' · GPU CUDA' if cfg.get('backend')=='cuda' else ' · CPU'),uid())
        saved=one(c,"SELECT 1 FROM demos WHERE id=? AND status='pending' AND wav_hash IS NOT NULL",(key,))
        c.execute("INSERT OR REPLACE INTO voice_inspections(output,started) VALUES(?,?)",(key,time.time()))
        c.execute("UPDATE voice_jobs SET output=?,state='running' WHERE batch_id=? AND rev=?",(key,j['batch_id'],j['rev']))
    reason=''
    started=time.monotonic()
    qc=None
    try:
        if len(j['spoken'])>1500 or re.search('[一-鿿]',j['spoken']):raise ValueError()
        if saved:pass
        elif sound.voice=='zira':
            with ex.tempfile.TemporaryDirectory(dir=ex.DATA/'temporary') as f:
                blob=ex.synth(ex.Path(f),j['spoken'])
                if sound.speed!=1:
                    wav=ex.Path(f)/'adjusted.wav'
                    subprocess.run(['ffmpeg','-nostdin','-v','error','-i',str(ex.Path(f)/'speech.wav'),'-af',f'atempo={sound.speed}',str(wav)],
                        check=True,capture_output=True,timeout=20,creationflags=subprocess.CREATE_NO_WINDOW)
                    blob=wav.read_bytes()
        else:blob=voices.render(j['spoken'],sound.voice,sound.speed,cfg.get('backend','cpu'))
        if not saved and not ex.render(key,blob,True):reason='解码、存储或音频隔离检查失败'
        if not reason:
            with db() as c:
                d=one(c,"SELECT revision_id,wav_hash,spoken FROM demos WHERE id=?",(key,))
                duplicate=bool(one(c,"SELECT 1 FROM demos WHERE wav_hash=? AND spoken<>? AND status IN ('ready','pending') LIMIT 1",(d['wav_hash'],j['spoken'])))
                intact=(j['rev']==d['revision_id'] and j['spoken']==d['spoken'] and
                        bool(one(c,'SELECT 1 FROM item_revisions WHERE id=? AND text=?',(j['rev'],j['text']))))
            qc=voice_qc.inspect_wav(ex.STORE/(d['wav_hash']+'.wav'),j['spoken'],expected_sha=d['wav_hash'],duplicate=duplicate,revision_ok=intact)
            if qc['errors']:reason=' · '.join(qc['errors'])
            if qc['warnings']:j['risk']=' · '.join(filter(None,[j['risk'],*qc['warnings']]))
    except voices.BackendUnavailable:
        with db(True) as c:
            c.execute("UPDATE voice_jobs SET state='queued',note='GPU 推理不可用，请检查后继续' WHERE output=?",(key,))
            c.execute("UPDATE voice_batches SET state='paused' WHERE id=? AND state='running'",(j['batch_id'],))
            c.execute("UPDATE voice_inspections SET seconds=?,report=?,finished=? WHERE output=?",
                      (time.monotonic()-started,json.dumps(dict(status='REVIEW',warnings=['GPU 不可用，批次暂停']),ensure_ascii=False),now(),key))
            c.execute("INSERT INTO voice_events(stamp,batch_id,rev,kind,detail) VALUES(?,?,?,'failed',?)",
                      (now(),j['batch_id'],j['rev'],'GPU 推理不可用，已暂停，未自动转为 CPU'))
        return True
    except ValueError:reason='请检查读法及长度'
    except Exception:reason=source(sound)+' 合成失败，请检查离线环境'
    with db(True) as c:
        c.execute('UPDATE voice_inspections SET seconds=?,report=?,finished=? WHERE output=?',
            (time.monotonic()-started,json.dumps(qc or dict(status='FAIL',errors=[reason]),ensure_ascii=False),now(),key))
        if reason:
            c.execute("UPDATE demos SET status='failed' WHERE id=?",(key,))
            c.execute("INSERT INTO voice_events(stamp,batch_id,rev,kind,detail) VALUES(?,?,?,'failed',?)",(now(),j['batch_id'],j['rev'],reason))
        elif j['risk']:c.execute('UPDATE voice_jobs SET risk=? WHERE output=?',(j['risk'],key))
        same=bool(not reason and one(c,'SELECT 1 FROM demos a,demos b WHERE a.id=? AND b.id=? AND a.wav_hash=b.wav_hash',(key,j['previous'])))
        c.execute('UPDATE voice_jobs SET state=?,note=?,identical=? WHERE output=?',
              ('failed' if reason else 'success',reason or ('已重新生成，内容相同' if same else '候选新版'),int(same),key))
    return True

@router.get('/status')
def status():
    with db() as c:
        preset=one(c,"SELECT config FROM voice_presets WHERE chosen=1")
        selected=json.loads(preset['config']) if preset else {}
        last=one(c,"SELECT seconds,finished FROM voice_inspections WHERE finished IS NOT NULL ORDER BY finished DESC LIMIT 1")
        failure=one(c,"SELECT stamp,detail FROM voice_events WHERE kind='failed' ORDER BY id DESC LIMIT 1")
        event=one(c,"SELECT stamp,detail,batch_id FROM voice_events ORDER BY id DESC LIMIT 1")
    current=next((b for b in batches() if b['state']=='running'),None)
    return dict(default=source(Sound(**{k:selected[k] for k in ('voice','speed','version') if k in selected})),
                loaded=voices.loaded(),available=voices.available(),backend=('GPU · CUDAExecutionProvider' if current and 'GPU CUDA' in current['source'] else 'CPU · ONNX Runtime · 3 线程'),last=last,failure=failure,event=event,current=current)

@router.post('/release')
def release():
    require(not any(b['state']=='running' for b in batches()),'请先暂停生成队列',409)
    return dict(released=voices.release(0))

def worker(stop):
    recover()
    while not stop.is_set():
        try:
            if not step():
                if voices.loaded():voices.release()
                stop.wait(.8)
        except Exception:
            stop.wait(2)
            recover()
