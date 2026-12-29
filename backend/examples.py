"""Private, versioned examples, referenced only by frozen campaign items."""
import base64, json, re, subprocess, tempfile, platform, threading, os
from pathlib import Path
from collections import Counter
from typing import Literal
from fastapi import APIRouter, Depends, Request, UploadFile, Form
from fastapi.responses import FileResponse
from pydantic import BaseModel,Field
from .security import admin,require
from .db import ROOT,DATA,uid,now,db,one,rows,digest
from .readings import language,reading

router=APIRouter(prefix='/api')
STORE=DATA/'examples'
ENGINE='Zira Desktop / SAPI '+platform.version()+' / rate0 v1'
class Options(BaseModel):
    mode:Literal['off','en','mixed']='en'
    local:bool=False
    delay:int=Field(300,ge=200,le=3000)
    terms:dict[str,str]=Field(default_factory=dict,max_length=100)
    overrides:dict[str,str]=Field(default_factory=dict,max_length=50000)

def plan(c,items,opt,kind='read',purpose='unknown',version='v2',regenerate=False):
    if kind!='read' or purpose in ('test','validation') or opt.mode=='off':return {}
    require(all(re.fullmatch('[A-Za-z][A-Za-z0-9²_-]{0,39}',k) and 0<len(v.strip())<=80 for k,v in opt.terms.items()),'请检查术语和读法')
    from .lexicon import active
    _,rules=active(c)
    selected={x['revision_id']:x for x in items if language(x)=='en' or (language(x)=='mixed' and opt.mode=='mixed')}
    if not selected:return {}
    args=(json.dumps(list(selected)),)
    hints={x['revision_id']:x for x in rows(c,'SELECT * FROM demo_hints WHERE revision_id IN (SELECT value FROM json_each(?))',args)}
    latest={};prior={};approved={};failed=set()
    choices=dict(c.execute('SELECT rev,asset FROM voice_choices WHERE rev IN (SELECT value FROM json_each(?))',args))
    for r in rows(c,"""SELECT rev,state FROM voice_jobs WHERE rowid IN (SELECT max(rowid) FROM voice_jobs GROUP BY rev)"""):
        if r['state']=='failed':failed.add(r['rev'])
    for v in rows(c,'SELECT d.* FROM demos d LEFT JOIN voice_jobs j ON j.output=d.id WHERE d.revision_id IN (SELECT value FROM json_each(?)) AND (j.output IS NULL OR j.adopted=1) ORDER BY d.rowid',args):
        key=v['revision_id']
        if v['source'].startswith('Batch') and choices.get(key)!=v['id']:continue
        if v['status']=='ready' and (key not in choices or choices[key]==v['id']):approved[key]=v
        latest[key,v['spoken']]=v
        if v['status'] in ('ready','pending'):prior[v['revision_id']]=v
    duplicates=Counter(x['external_id'] for x in items if x['external_id'])
    out={}
    for rid,x in selected.items():
        lang=language(x)
        hint=hints.get(rid,{})
        accepted=approved.get(rid,{})
        default_text=accepted.get('spoken') if not regenerate and not opt.terms and rid in choices else ''
        spoken=(opt.overrides.get(rid) or hint.get('spoken') or default_text or (reading(x['text'],opt.terms,version,rules) if lang=='en' else x['text'])).strip()
        require(0<len(spoken)<=12000,'整句读法为空或过长')
        v=latest.get((rid,spoken),{})
        if accepted.get('spoken')==spoken and (not v or v.get('status')=='ready'):v=accepted
        status=v.get('status','missing')
        if status in ('pending','ready') and not (STORE/(v['wav_hash']+'.wav')).is_file():status='failed'
        last=accepted or prior.get(rid,{})
        out[rid]=dict(terms=x.get('terms') or '',previous=last.get('spoken',''),previous_id=last.get('id'),ready_id=accepted.get('id'),last_failed=rid in failed or status=='failed',ready_match=accepted.get('id') if accepted.get('spoken')==spoken else None,revision_id=rid,text=x['text'],language=lang,spoken=spoken,demo_file=hint.get('demo_file',''),
            conflict=duplicates[x['external_id']]>1,external_id=x['external_id'],status=status,
            id=v.get('id'),source=v.get('source',''),fallback=bool(opt.local and lang=='en'))
    return out

def freeze(c,vid,items,opt,kind,purpose):
    config=opt.model_dump()
    c.execute('INSERT INTO demo_settings VALUES(?,?)',(vid,json.dumps(config,ensure_ascii=False)))
    selected=plan(c,items,opt,kind,purpose)
    for ci,rid in c.execute('SELECT id,item_revision_id FROM campaign_items WHERE campaign_revision_id=?',(vid,)):
        if rid not in selected:continue
        row=selected[rid]
        asset=row['id'] if row['status']=='ready' else row['ready_match']
        if asset:row['source']=one(c,'SELECT source FROM demos WHERE id=?',(asset,))['source']
        info=dict(spoken=row['spoken'],source=row['source'] if asset else 'browser' if row['fallback'] else 'text',
                  version=asset or digest(rid+'\n'+row['spoken']),delay=opt.delay)
        c.execute('INSERT INTO demo_snapshot VALUES(?,?,?)',(ci,asset,json.dumps(info,ensure_ascii=False)))

def catalogue(c,ids):
    require(0<len(ids)<=50000,'请先选择语料')
    records=rows(c,'''SELECT id revision_id,text,language,external_id,terms FROM item_revisions
                    WHERE id IN (SELECT value FROM json_each(?))''',(json.dumps(ids),))
    require(len(records)==len(set(ids)),'指令版本不存在')
    by_id={r["revision_id"]:r for r in records}
    return [by_id[k] for k in dict.fromkeys(ids)]

class Batch(BaseModel):
    ids:list[str]=Field(min_length=1,max_length=50000)
    options:Options=Options()
    force:bool=False

@router.post('/demos/plan',dependencies=[Depends(admin)])
def inspect(data:Batch):
    with db() as c:return list(plan(c,catalogue(c,data.ids),data.options).values())

def queue(c,row,source,cache):
    key=uid()
    c.execute("INSERT INTO demos(id,revision_id,spoken,source,cache,status,created_at) VALUES(?,?,?,?,?,'queued',?)",
              (key,row['revision_id'],row['spoken'],source,cache,now()))
    return key

def synth(folder,spoken):
    from .readings import RAW
    require(not RAW.search(spoken),'原始字节长串需指定单条完整读法')
    require(len(spoken)<=1500 and not re.search('[一-鿿]',spoken),'此读法请使用人工示范')
    subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-File',str(ROOT/'scripts/speak.ps1')],
        cwd=folder,input=base64.b64encode(spoken.encode())+b'\n',capture_output=True,timeout=30,
        check=True,creationflags=subprocess.CREATE_NO_WINDOW)
    return (folder/'speech.wav').read_bytes()

def render(key,blob=None,force=False):
    from .audio import prepare
    try:
        with db() as c:
            v=one(c,'SELECT * FROM demos WHERE id=?',(key,))
            prior=one(c,"SELECT wav_hash,original_hash FROM demos WHERE cache=? AND status IN ('pending','ready') LIMIT 1",(v['cache'],))
        STORE.mkdir(exist_ok=True)
        if prior and not force and (STORE/(prior['wav_hash']+'.wav')).is_file() and digest((STORE/(prior['wav_hash']+'.wav')).read_bytes())==prior['wav_hash']:
            sha,raw=prior['wav_hash'],prior['original_hash']
        else:
            with tempfile.TemporaryDirectory(dir=DATA/'temporary') as d:
                folder=Path(d)
                if blob is None:blob=synth(folder,v['spoken'])
                raw=digest(blob)
                assets=prepare(folder,blob,dict(min_seconds=.12,max_seconds=60))
                require(assets[0][1]['format']=='wav','请上传有效 WAV')
                wav,meta,_=assets[1]
                sha=meta['sha256']
                os.replace(wav,STORE/(sha+'.wav'))
        with db(True) as c:
            require(not one(c,"SELECT id FROM audio_assets WHERE sha256 IN (?,?)",(sha,raw)),'禁止将已有真人录音作为示范')
            c.execute("UPDATE demos SET status='pending',wav_hash=?,original_hash=? WHERE id=?",(sha,raw,key))
    except Exception:
        with db(True) as c:c.execute("UPDATE demos SET status='failed' WHERE id=?",(key,))
        return False
    return True

def worker(stop):
    while not stop.is_set():
        with db() as c:job=one(c,"SELECT id,source FROM demos WHERE status='queued' AND source LIKE 'Zira%' ORDER BY rowid LIMIT 1")
        if job:render(job['id'],force=job['source'].endswith(' *'))
        else:stop.wait(1)

@router.post('/demos/generate',dependencies=[Depends(admin)])
def generate(data:Batch):
    with db(True) as c:
        result=[]
        for r in plan(c,catalogue(c,data.ids),data.options).values():
            if r['language']!='en' or r['status']=='queued' or (not data.force and r['status'] not in ('missing','failed')):continue
            result.append(queue(c,r,ENGINE+(' *' if data.force else ''),digest(ENGINE+'\n'+r['spoken'])))
        return dict(queued=len(result))

@router.post('/demos/upload',dependencies=[Depends(admin)])
def upload(revision_id:str=Form(),spoken:str=Form(max_length=12000),file:UploadFile=...,signature:str=Form('')):
    require(re.fullmatch(r'[^\\/:*?"<>|\x00-\x1f]{1,190}\.wav',file.filename or '',re.I) and '..' not in file.filename,'请选择安全文件名的 WAV')
    blob=file.file.read(16*1024**2+1)
    require(0<len(blob)<=16*1024**2 and blob[:4]==b'RIFF' and blob[8:12]==b'WAVE','仅允许不超过 16 MB 的 WAV')
    require(not signature or digest(blob)==signature,'文件与清单哈希不一致')
    require(spoken.strip(),'请填写整句读法')
    with db(True) as c:
        row=catalogue(c,[revision_id])[0]
        row.update(spoken=spoken.strip())
        key=queue(c,row,'manifest' if signature else 'upload',digest('upload:'+digest(blob)+spoken))
    require(render(key,blob),'示范音解码或保存失败，请检查 WAV 声道、时长和编码',422)
    return dict(id=key)

def deliver(c,key,confirmed=False):
    item=require(one(c,'SELECT * FROM demos WHERE id=?',(key,)),'示范不存在',404)
    require(item['status']=='ready' or (not confirmed and item['status']=='pending'),'示范尚不可用',404)
    path=(STORE/(item['wav_hash']+'.wav')).resolve()
    require(path.parent==STORE and path.is_file(),'示范文件缺失',404)
    blob=path.read_bytes()
    require(digest(blob)==item['wav_hash'],'示范校验失败',409)
    return FileResponse(path,media_type='audio/wav')

@router.get('/demos/{key}',dependencies=[Depends(admin)])
def listen(key:str):
    with db() as c:return deliver(c,key)

@router.post('/demos/{key}/confirm',dependencies=[Depends(admin)])
def confirm(key:str):
    with db(True) as c:
        require(not one(c,'SELECT 1 FROM voice_jobs WHERE output=?',(key,)),'请从批次核对并采用',409)
        deliver(c,key)
        c.execute("INSERT OR REPLACE INTO voice_choices SELECT revision_id,id FROM demos WHERE id=?",(key,))
        c.execute("UPDATE demos SET status='ready',confirmed_at=? WHERE id=? AND status='pending'",(now(),key))
    return dict(ok=True)

def access(c,req,token,aid):
    from .campaigns import authorized
    t,_,a=authorized(c,req,token,aid)
    require(t['status']=='open' and not a['released'],'示范暂不可用',403)
    return require(one(c,'SELECT * FROM demo_snapshot WHERE campaign_item_id=?',(a['campaign_item_id'],)),'未提供示范',404)

@router.get('/c/{token}/demo/{aid}')
def play(token:str,aid:str,req:Request):
    with db() as c:return deliver(c,access(c,req,token,aid)['demo_id'],True)

@router.post('/c/{token}/heard/{aid}')
def heard(token:str,aid:str,req:Request):
    with db(True) as c:
        access(c,req,token,aid)
        c.execute('INSERT OR IGNORE INTO demo_heard VALUES(?)',(aid,))
    return dict(ok=True)

def attempt(c,a,rid,metadata,raw,wav):
    require(not one(c,'SELECT id FROM demos WHERE wav_hash=? OR original_hash=? OR wav_hash=?',(wav,raw,raw)),
            '检测到示范音文件，请重新录制真人语音',422)
    snap=one(c,'SELECT info FROM demo_snapshot WHERE campaign_item_id=?',(a['campaign_item_id'],))
    info=json.loads(snap['info']) if snap else {}
    report=metadata.get('example')
    events=[]
    state='unavailable'
    count=complete=0
    if info and info['source']!='text':
        state='unknown'
        if isinstance(report,dict) and report.get('version')==info['version']:
            entries=report.get('events')
            if isinstance(entries,list) and all(isinstance(e,dict) and e.get('speed') in (1,.8) and type(e.get('full')) is bool for e in entries):
                events=[dict(speed=e['speed'],full=e['full']) for e in entries]
                count=len(events)
                complete=sum(e['full'] for e in events)
                state=('full' if complete else 'partial') if count else ('failed' if report.get('failed') else 'unclicked')
                if count or report.get('ever'):c.execute('INSERT OR IGNORE INTO demo_heard VALUES(?)',(a['id'],))
    ever=int(bool(one(c,'SELECT 1 FROM demo_heard WHERE assignment_id=?',(a['id'],))))
    c.execute('INSERT INTO demo_attempt VALUES(?,?,?,?,?,?,?,?,?)',(rid,state,count,complete,
              ','.join(str(e['speed']) for e in events),info.get('source',''),info.get('version',''),ever,json.dumps(events)))
    
def augment(c,r):
    meta=one(c,'SELECT * FROM demo_attempt WHERE recording_id=?',(r['id'],)) or dict(demo_state='unknown',demo_ever=0)
    r.update(meta)
    if one(c,'SELECT 1 FROM demo_heard WHERE assignment_id=?',(r['assignment_id'],)):r['demo_ever']=1
