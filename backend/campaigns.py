from typing import Literal
import secrets,json
from . import examples,trash
from fastapi import APIRouter,Depends,Request,Response
from pydantic import BaseModel, Field
from .security import admin,require,set_cookie
from .db import uid,now,db,digest,one,rows
from .corpus import corpus

router=APIRouter(prefix='/api')
VERSION="adult-internal-1"
TERMS=("仅面向受邀成年人。项目管理员收集你提交的录音、任务记录、匿名编号及设备和浏览器音频参数，用于内部语音研究、评估和模型微调。"
       "录音可能包含可识别的声音，仅授权人员可访问。保留期暂定最长 24 个月。不录入个人敏感信息或他人谈话。"
       "参与自愿，可随时退出。申请撤回或删除请通过邀请渠道联系任务发布者并提供参与编号。浏览器会保存身份凭据和待提交录音，建议使用个人设备。")

class Publish(BaseModel):
    demo:examples.Options=examples.Options()
    name:str=Field(max_length=180)
    description:str=Field('',max_length=3000)
    corpus_id:str=''
    corpus_version:int|None=None
    item_ids:list[str]|None=None
    kind:Literal['read','free']='read'
    per_person:int=Field(ge=1,le=50000)
    target_people:int=Field(ge=1,le=100000)
    allow_skip:bool=True
    allow_retake:bool=True
    min_seconds:float=Field(0.2,ge=0.1,lt=60)
    max_seconds:float=Field(30,gt=0.1,le=60)

    corpus_ids:list[str]=[]
    corpus_versions:dict[str,int]={}
    mode:Literal['normal','quick']='normal'
    allocation:Literal['sequence','balanced','random']='sequence'
    goal:Literal['people','coverage','total','open']='people'
    allow_trial:bool=True
    total:int=Field(1,ge=1,le=10000000)
    coverage:int=Field(1,ge=1,le=100000)
    purpose:Literal['unknown','train','validation','test','diagnostic','functional']='unknown'
    label_policy:Literal['auto','prompt','custom','manual']='auto'
    short_seconds:float=Field(.22,ge=.05,le=60)
    sentence_seconds:float=Field(.7,ge=.05,le=60)
    lease_minutes:int=Field(1440,ge=5,le=43200)

class State(BaseModel):
    status:Literal['open','paused','ended']

class Join(BaseModel):
    consent_version:str

class Skip(BaseModel):
    assignment_id:str

import random,time,math
from collections import Counter

def pool(c,data):
    ids=list(dict.fromkeys(data.corpus_ids or [data.corpus_id]))
    require(ids and data.name.strip(),'请填写名称并选择语料库')
    require(data.max_seconds>data.min_seconds,'最长时长应大于最短时长')
    wanted=set(data.item_ids) if data.item_ids is not None else None
    sources={}
    result=[]
    for cid in ids:
        v=corpus(c,cid)['version']
        expected=data.corpus_versions.get(cid,data.corpus_version if cid==data.corpus_id else None)
        require(expected in (None,v),'语料已变更，请刷新后重新预览',409)
        sources[cid]=v
        for r in rows(c,'SELECT * FROM current_items WHERE enabled=1 AND corpus_id=? ORDER BY position',(cid,)):
            if wanted is None or r['id'] in wanted:
                result.append(r)
    require(wanted is None or len(result)==len(data.item_ids),'部分指令已停用、重复或不在所选库，请重新选择')
    require(result and data.per_person<=len(result),f'仅有 {len(result)} 条指令，请减少每人数量或扩大候选范围')
    return result,sources

def estimate(data,items):
    n,k=len(items),data.per_person
    slots={'people':data.target_people*k,'total':data.total,'coverage':n*data.coverage,'open':k}[data.goal]
    fixed=data.allocation=='sequence' and data.goal!='coverage'
    used=Counter()
    warnings=[]
    if fixed:
        for j in range(min(k,slots)):used[j]=slots//k+(j<slots%k)
        if k<n:warnings.append(f'固定顺序只分配前 {k} 条，另有 {n-k} 条不会分配。')
    elif data.allocation=='random' and data.goal!='coverage':
        rng=random.Random(53)
        for start in range(0,min(slots,200000),k):
            used.update(rng.sample(range(n),min(k,slots-start)))
        if slots>200000:
            extra=slots-sum(used.values())
            for j in range(n):used[j]+=extra//n+(j<extra%n)
            warnings.append('大任务采用抽样及均值外推。')
    else:
        for j in range(min(n,slots)):used[j]=slots//n+(j<slots%n)
    if data.goal=='open':warnings.append('长期开放按首位参与者模拟，不设结束总量。')
    if data.goal=='coverage' and data.allocation=='sequence':
        warnings.append('覆盖模式按顺序跳过已满员指令，每人数量是上限。')
    secs=max(data.min_seconds,min(data.max_seconds,4.0))
    def group(key):
        result=Counter()
        for j,num in used.items(): result[items[j][key] or '未分类']+=num
        return result
    distribution=Counter(used.values())
    if n>len(used): distribution[0]=n-len(used)
    return dict(candidates=n,distinct=len(used),positions=slots,min_people=math.ceil(slots/k),
        distribution=distribution,languages=group('language'),categories=group('category'),
        minutes=round(slots*(secs+3)/60,2),bytes=round(slots*secs*128000),
        estimated=not fixed or data.goal=='open',warnings=warnings,
        sample=[dict(id=items[j]['id'],text=items[j]['text'],position=i+1) for i,j in enumerate(list(used)[:min(100,k)])])

@router.post('/campaigns/preview')
def preview(data:Publish,user=Depends(admin)):
    with db() as c:
        items,_=pool(c,data)
        planned=examples.plan(c,items,data.demo,data.kind,data.purpose)
        result=estimate(data,items)
        result['demo']=dict(total=len(planned),ready=sum(r['status']=='ready' for r in planned.values()),
            local=sum(r['status']!='ready' and r['fallback'] for r in planned.values()))
        return result

def insert(c,table,fields):
    c.execute(f"INSERT INTO {table} ({','.join(fields)}) VALUES ({','.join('?' for _ in fields)})",tuple(fields.values()))

def create(c,user,fields,sources,revisions,opt=None,clone=None):
    cid,vid=uid(),uid()
    insert(c,'campaigns',dict(id=cid,token=secrets.token_urlsafe(24),status='open',created_at=now()))
    fields.update(id=vid,campaign_id=cid,corpus_id=next(iter(sources)),corpus_version=next(iter(sources.values())))
    insert(c,'campaign_revisions',fields)
    c.executemany('INSERT INTO campaign_sources VALUES(?,?,?)',[(vid,k,v) for k,v in sources.items()])
    c.executemany('INSERT INTO campaign_items VALUES(?,?,?,?)',((uid(),vid,r,n) for n,r in enumerate(revisions,1)))
    c.execute("INSERT INTO campaign_events VALUES(?,?,?,'open',?)",(uid(),cid,user['id'],now()))
    if opt is not None:
        examples.freeze(c,vid,examples.catalogue(c,revisions),opt,fields['kind'],fields['purpose'])
    elif clone:
        c.execute('INSERT INTO demo_settings SELECT ?,settings FROM demo_settings WHERE campaign_revision_id=?',(vid,clone))
        c.execute('''INSERT INTO demo_snapshot SELECT b.id,s.demo_id,s.info FROM demo_snapshot s
         JOIN campaign_items a ON a.id=s.campaign_item_id JOIN campaign_items b ON b.item_revision_id=a.item_revision_id
         WHERE a.campaign_revision_id=? AND b.campaign_revision_id=?''',(clone,vid))
    return present(campaign_list(c,cid)[0])

@router.post('/campaigns')
def publish(data:Publish,user=Depends(admin)):
    with db(True) as c:
        items,sources=pool(c,data)
        fields=data.model_dump(exclude={'demo','item_ids','corpus_ids','corpus_versions'})
        fields['name']=data.name.strip()
        return create(c,user,fields,sources,[i['revision_id'] for i in items],data.demo)

@router.post('/campaigns/{cid}/copy')
def duplicate(cid:str,opt:examples.Options|None=None,user=Depends(admin)):
    with db(True) as c:
        require(not one(c,"SELECT 1 FROM trash_state WHERE campaign_id=? AND stage='trash'",(cid,)),'请先恢复任务',409)
        v=require(one(c,'SELECT * FROM campaign_revisions WHERE campaign_id=?',(cid,)),'任务不存在',404)
        sources=dict(c.execute('SELECT corpus_id,version FROM campaign_sources WHERE campaign_revision_id=? ORDER BY rowid',(v['id'],)))
        rev=[x[0] for x in c.execute('SELECT item_revision_id FROM campaign_items WHERE campaign_revision_id=? ORDER BY position',(v['id'],))]
        v['name']=v['name'][:94]+' · 副本'
        return create(c,user,v,sources,rev,opt,v['id'])

def progress_rows(c,cid):
    return rows(c,"""SELECT p.code participant_code, count(*) assigned,
        sum((SELECT count(*) FROM recordings r WHERE r.assignment_id=a.id)) versions,
        count(a.current_playable_recording_id) received, sum(coalesce(q.audio_status='pending',0)) pending,
        sum(coalesce(q.audio_status='returned',0)) returned,count(a.approved_recording_id) approved,
        sum(EXISTS(SELECT 1 FROM dataset_members m JOIN dataset_versions dv ON dv.id=m.dataset_version_id
             JOIN recordings r ON r.id=m.recording_id WHERE r.assignment_id=a.id AND dv.status='published')) exported
        FROM active_consents s JOIN participants p ON p.id=s.participant_id JOIN assignments a ON a.consent_id=s.id
        LEFT JOIN recording_reviews q ON q.recording_id=a.current_playable_recording_id
        WHERE s.campaign_id=? GROUP BY s.id ORDER BY s.accepted_at""",(cid,))

def campaign_list(c,cid=None,include_trash=False):
    result=rows(c,"""SELECT v.*,t.id campaign_key,t.created_at,t.status,'/c/'||t.token link,
      (SELECT count(*) FROM campaign_items WHERE campaign_revision_id=v.id) item_count
      FROM campaigns t JOIN campaign_revisions v ON v.campaign_id=t.id WHERE (? IS NULL OR t.id=?) AND (? OR t.id NOT IN (SELECT campaign_id FROM trash_state WHERE stage='trash'))
      ORDER BY t.created_at DESC,t.rowid DESC""",(cid,cid,include_trash))
    for r in result:
        refs=rows(c,'SELECT b.name,b.id,s.version FROM campaign_sources s JOIN corpora b ON s.corpus_id=b.id WHERE campaign_revision_id=? ORDER BY s.rowid',(r['id'],))
        r.update(corpus_name='、'.join(b['name'] for b in refs),corpus_ids=[b['id'] for b in refs],corpus_versions={b['id']:b['version'] for b in refs})
        if r['link'].startswith('/c/!'):r['link']=''
        people=progress_rows(c,r['campaign_key'])
        r['participant_count']=len(people)
        for key in ['received','pending','returned','approved','exported']:
            r[key]=sum(p[key] for p in people)
        stats=one(c,"""SELECT count(distinct a.campaign_item_id) covered,coalesce(sum(h.duration),0) approved_seconds FROM assignments a
          JOIN active_consents s ON a.consent_id=s.id JOIN audio_assets h ON h.recording_id=a.approved_recording_id AND h.role='standard'
          WHERE s.campaign_id=?""",(r['campaign_key'],))
        r.update(stats)
        r['planned']={'people':r['per_person']*r['target_people'],'total':r['total'],'coverage':r['item_count']*r['coverage'],'open':0}[r['goal']]
        r['completed']=bool(r['planned'] and r['approved']>=r['planned'])
        if r['goal']=='people':r['completed']=sum(p['approved']>=r['per_person'] for p in people)>=r['target_people']
        if r['goal']=='coverage':
            r['completed']=not one(c,'''SELECT ci.id FROM campaign_items ci LEFT JOIN assignments a ON a.campaign_item_id=ci.id
              LEFT JOIN active_consents s ON s.id=a.consent_id WHERE ci.campaign_revision_id=? GROUP BY ci.id
              HAVING count(DISTINCT s.participant_id) FILTER(WHERE a.approved_recording_id IS NOT NULL)<? LIMIT 1''',(r['id'],r['coverage']))
    return result

def present(row):
    row['revision_id']=row['id']
    row['id']=row.pop('campaign_key')
    for k in ('allow_skip','allow_retake','allow_trial'):row[k]=bool(row[k])
    return row

@router.get('/campaigns')
def all_tasks(include_trash:bool=False,user=Depends(admin)):
    with db() as c:
        result=[present(x) for x in campaign_list(c,include_trash=include_trash)]
        if include_trash:
            retired={r[0] for r in c.execute("SELECT campaign_id FROM trash_state WHERE stage='trash'")}
            for t in result:
                if t['id'] in retired:t.update(name=t['name']+' · 回收站',link='')
        return result

@router.get('/campaigns/{cid}/progress')
def progress(cid:str,user=Depends(admin)):
    with db() as c:return progress_rows(c,cid)

@router.get('/campaigns/{cid}/items')
def snapshot(cid:str,user=Depends(admin)):
    with db() as c:
        return rows(c,"""SELECT ci.id,ci.item_revision_id revision_id,ci.position,i.text,i.asr,i.language,b.name corpus_name,b.id corpus_id,
        count(s.id) assigned,count(s.id) FILTER(WHERE a.current_playable_recording_id IS NOT NULL) received,
        count(s.id) FILTER(WHERE a.approved_recording_id IS NOT NULL) approved
        FROM campaign_items ci JOIN campaign_revisions v ON ci.campaign_revision_id=v.id JOIN item_revisions i ON i.id=ci.item_revision_id
        JOIN items x ON x.id=i.item_id JOIN corpora b ON b.id=x.corpus_id LEFT JOIN assignments a ON a.campaign_item_id=ci.id
        LEFT JOIN active_consents s ON s.id=a.consent_id WHERE v.campaign_id=? GROUP BY ci.id ORDER BY ci.position""",(cid,))
@router.post('/campaigns/{cid}/state')
def transition(cid:str,data:State,user=Depends(admin)):
    with db(True) as c:
        t=require(one(c,'SELECT * FROM campaigns WHERE id=?',(cid,)),'任务不存在',404)
        require(t['status']!='ended','已结束的任务不能重新开放',409)
        if data.status=='open' and one(c,"SELECT 1 FROM trash_state WHERE campaign_id=? AND stage='restored'",(cid,)):
            c.execute("DELETE FROM trash_state WHERE campaign_id=?",(cid,))
            c.execute('UPDATE campaigns SET token=? WHERE id=?',(secrets.token_urlsafe(24),cid))
        c.execute('UPDATE campaigns SET status=? WHERE id=?',(data.status,cid))
        c.execute('INSERT INTO campaign_events VALUES(?,?,?,?,?)',(uid(),cid,user['id'],data.status,now()))
        return present(campaign_list(c,cid)[0])

def task(c,token):
    require(not trash.retired(c,token) and not token.startswith('!'),trash.CLOSED,410)
    return require(one(c,"""SELECT v.*,t.status FROM campaigns t JOIN campaign_revisions v
        ON t.id=v.campaign_id WHERE t.token=?""",(token,)),'采集链接无效，请向发布者索取新链接',404)

def session(c,req,t):
    return one(c,"""SELECT s.id session_id,s.consent_id,p.code FROM recording_sessions s
      JOIN active_consents a ON s.consent_id=a.id JOIN participants p ON a.participant_id=p.id
      WHERE a.campaign_id=? AND a.withdrawn_at IS NULL AND s.secret_hash=?""",
        (t['campaign_id'],digest(req.cookies.get('svp_'+t['campaign_id'],''))))

def page(c,t,s):
    data={k:t[k] for k in ('name','description','status','per_person','kind','mode','allocation','allow_trial','allow_retake','min_seconds','max_seconds')}
    data.update(allow_trial=bool(t["allow_trial"]),allow_retake=bool(t['allow_retake']),allow_skip=bool(t['allow_skip']),consent_version=VERSION,
                consent_text=TERMS,participant_code=s['code'] if s else None,items=[])
    if s:
        data['items']=rows(c,"""SELECT a.id,(SELECT info FROM demo_snapshot WHERE campaign_item_id=ci.id) demo,(EXISTS(SELECT 1 FROM demo_heard WHERE assignment_id=a.id)) heard,coalesce(a.order_no,ci.position) position,i.text,i.language,i.reading,a.skipped,
          (a.released OR coalesce(a.lease_until<unixepoch('now'),0)) released,
          coalesce(rr.audio_status='returned',0) returned,coalesce(rr.reason,'') reason,
          a.current_playable_recording_id playable_id,max(coalesce(r.take_no,0),coalesce((SELECT max(f.take_no) FROM failed_attempts f WHERE f.assignment_id=a.id),0)) latest_no
          FROM assignments a JOIN campaign_items ci ON a.campaign_item_id=ci.id
          JOIN item_revisions i ON ci.item_revision_id=i.id LEFT JOIN recordings r ON a.latest_take_id=r.id
          LEFT JOIN recording_reviews rr ON rr.recording_id=a.current_playable_recording_id WHERE a.consent_id=? ORDER BY coalesce(a.order_no,ci.position)""",(s['consent_id'],))
        for i in data['items']:
            if i['demo']:i['demo']=json.loads(i['demo'])
            i.update(done=bool(i['playable_id']),skipped=bool(i['skipped'] or i['released']),released=bool(i['released']),returned=bool(i['returned']),latest_attempt_no=i['latest_no'])
    return data

def usage(c,t,exclude=''):
    return rows(c,'''SELECT ci.id,ci.position,
        count(DISTINCT s.participant_id) FILTER(WHERE a.approved_recording_id IS NOT NULL) valid,
        count(s.id) FILTER(WHERE a.approved_recording_id IS NOT NULL OR
          (a.released=0 AND a.skipped=0 AND (a.lease_until IS NULL OR a.lease_until>=?) AND coalesce(q.audio_status,'pending')!='rejected')) occupied
        FROM campaign_items ci LEFT JOIN assignments a ON a.campaign_item_id=ci.id AND a.id!=?
        LEFT JOIN active_consents s ON s.id=a.consent_id LEFT JOIN recording_reviews q ON q.recording_id=a.current_playable_recording_id
        WHERE ci.campaign_revision_id=? GROUP BY ci.id ORDER BY ci.position''',(time.time(),exclude,t['id']))

def choose(c,t):
    choices=usage(c,t)
    k=t['per_person']
    if t['goal']=='total':
        k=min(k,t['total']-sum(x['occupied'] for x in choices))
    if t['goal']=='coverage':
        choices=[x for x in choices if x['occupied']<t['coverage']]
    if t['allocation']=='balanced':
        choices.sort(key=lambda x:(x['occupied'],x['valid'],x['position']))
    elif t['allocation']=='random':secrets.SystemRandom().shuffle(choices)
    require(k>0 and choices,'可用名额已满，请稍后或联系管理员',409)
    return [x['id'] for x in choices[:k]]

def deadline(t):
    if t['allocation']=='balanced' or t['goal'] in ('coverage','total'):
        return time.time()+60*t['lease_minutes']

def occupying_people(c,t,exclude=''):
    # Abandoned leases alone should not consume a place in a balanced task.
    return c.execute("""SELECT count(DISTINCT s.id) FROM active_consents s
       JOIN assignments a ON a.consent_id=s.id WHERE s.campaign_id=? AND s.id!=?
       AND (a.current_playable_recording_id IS NOT NULL OR
       (a.skipped=0 AND a.released=0 AND (a.lease_until IS NULL OR a.lease_until>=?)))""",
       (t['campaign_id'],exclude,time.time())).fetchone()[0]

def check_available(c,t,a):
    if a['approved_recording_id']:return
    if not a['released'] and not a['skipped'] and (a['lease_until'] is None or a['lease_until']>=time.time()):return
    if t['goal']=='people' and t['allocation']=='balanced':
        require(occupying_people(c,t,a['consent_id'])<t['target_people'],'参与名额已释放并被他人领取，请联系管理员',409)
    if t['goal'] in ('total','coverage'):
        choices=usage(c,t,a['id'])
        if t['goal']=='total':
            require(sum(x['occupied'] for x in choices)<t['total'],'目标位置已被领取，请联系管理员',409)
        else:
            require(next(x['occupied'] for x in choices if x['id']==a['campaign_item_id'])<t['coverage'],'该指令名额已满，请联系管理员',409)

@router.get('/c/{token}')
def task_page(token:str,req:Request):
    with db() as c:
        t=task(c,token)
        return page(c,t,session(c,req,t))

@router.post('/c/{token}/join')
def join(token:str,req:Request,res:Response,data:Join):
    require(data.consent_version==VERSION,'录音说明有更新，请刷新后重新阅读',409)
    with db(True) as c:
        t=task(c,token)
        require(t['status']=='open','任务当前未开放',409)
        old=session(c,req,t)
        if old:
            return page(c,t,old)
        cid=t['campaign_id']
        key=secrets.token_urlsafe(32)
        # A random, HttpOnly browser credential supports the same speaker across invitations.
        stable=req.cookies.get('sv_speaker') or secrets.token_urlsafe(32)
        pid=digest(stable)
        existing=one(c,'SELECT * FROM consents WHERE participant_id=? AND campaign_id=?',(pid,cid))
        if existing:
            require(one(c,'SELECT id FROM active_consents WHERE id=?',(existing['id'],)),'授权已撤回或过期',403)
            consent=existing['id']
            c.execute('UPDATE recording_sessions SET secret_hash=? WHERE consent_id=?',(digest(key),consent))
        else:
            n=c.execute('SELECT count(*) FROM active_consents WHERE campaign_id=?',(cid,)).fetchone()[0]
            if t['allocation']=='balanced' and t['goal']=='people':
                n=occupying_people(c,t)
            require(t['goal']!='people' or n<t['target_people'],'本次邀请名额已满，请联系发布者',409)
            c.execute('INSERT OR IGNORE INTO participants VALUES(?,?,?)',(pid,'SPK-'+uid()[:10].upper(),now()))
            consent=uid()
            c.execute('INSERT INTO consents VALUES(?,?,?,?,?,?,NULL,NULL)',(consent,pid,cid,VERSION,TERMS,now()))
            c.execute('INSERT INTO recording_sessions VALUES(?,?,?,?)',(uid(),consent,digest(key),now()))
            selected=choose(c,t)
            until=deadline(t)
            c.executemany('INSERT INTO assignments(id,consent_id,campaign_item_id,order_no,lease_until) VALUES(?,?,?,?,?)',
                          ((uid(),consent,i,n,until) for n,i in enumerate(selected,1)))
        set_cookie(req,res,'sv_speaker',stable,86400*90)
        set_cookie(req,res,'svp_'+cid,key,86400*30)
        s=one(c,'SELECT code,? AS consent_id FROM participants WHERE id=?',(consent,pid))
        return page(c,t,s)


# Process-local, one-use handoff carries no global speaker credential.
import threading
handoffs={}
handoff_lock=threading.Lock()

class Resume(BaseModel):
    code:str=Field(min_length=12,max_length=24)

@router.post('/c/{token}/transfer')
def transfer(token:str,req:Request):
    with db() as c:
        t=task(c,token)
        s=require(session(c,req,t),'请在已领取的浏览器生成恢复码',403)
        require(t['status']=='open','任务未开放',409)
        sid=s['session_id']
        credential=digest(req.cookies['svp_'+t['campaign_id']])
    code=secrets.token_hex(8).upper()
    with handoff_lock:
        for k,entry in list(handoffs.items()):
            if entry[0]<time.monotonic() or entry[2]==sid:handoffs.pop(k)
        handoffs[digest(code)]=(time.monotonic()+300,t['campaign_id'],sid,credential)
    return {'code':code}

@router.post('/c/{token}/resume')
def resume(token:str,req:Request,res:Response,data:Resume):
    hashed=digest(data.code.strip().upper().replace('-',''))
    with db(True) as c:
        t=task(c,token)
        require(t['status']=='open' and not session(c,req,t),'当前浏览器已有参与记录或任务未开放，请勿混用身份',409)
        with handoff_lock:
            entry=handoffs.get(hashed)
            require(entry and entry[0]>=time.monotonic() and entry[1]==t['campaign_id'],'恢复码无效或已过期',403)
            handoffs.pop(hashed)
        s=require(one(c,'''SELECT a.id consent_id,p.code FROM recording_sessions r JOIN active_consents a ON r.consent_id=a.id
            JOIN participants p ON p.id=a.participant_id WHERE r.id=? AND r.secret_hash=? AND a.campaign_id=?''',entry[2:]+(entry[1],)),'授权或会话已失效',403)
        key=secrets.token_urlsafe(32)
        c.execute('UPDATE recording_sessions SET secret_hash=? WHERE id=?',(digest(key),entry[2]))
        set_cookie(req,res,'svp_'+t['campaign_id'],key,86400*30)
        return page(c,t,s)

def authorized(c,req,token,aid):
    t=task(c,token)
    s=require(session(c,req,t),'请重新打开任务并确认录音授权',403)
    a=require(one(c,"""SELECT a.*,i.text,i.asr,i.custom_label,rr.audio_status,coalesce(r.take_no,0) last_no
      FROM assignments a JOIN campaign_items ci ON a.campaign_item_id=ci.id
      JOIN item_revisions i ON ci.item_revision_id=i.id LEFT JOIN recordings r ON a.latest_take_id=r.id
      LEFT JOIN recording_reviews rr ON rr.recording_id=a.current_playable_recording_id WHERE a.id=? AND a.consent_id=? AND ci.campaign_revision_id=?""",(aid,s['consent_id'],t['id'])),'没有该指令的录音权限',403)
    return t,s,a


@router.post('/c/{token}/skip')
@router.post('/c/{token}/release')
@router.post('/c/{token}/reclaim')
def change_slot(token:str,req:Request,data:Skip):
    action=req.url.path.rsplit('/',1)[-1]
    with db(True) as c:
        t,s,a=authorized(c,req,token,data.assignment_id)
        require(t['status']=='open','任务已暂停或结束',409)
        if action=='reclaim':
            check_available(c,t,a)
            require(not a['current_playable_recording_id'] or a['audio_status']=='returned','已有提交记录',409)
            c.execute('UPDATE assignments SET skipped=0,released=0,lease_until=? WHERE id=?',(deadline(t),a['id']))
        else:
            require((action=='release' or t['allow_skip']) and not a['current_playable_recording_id'],'该指令暂时不能跳过',409)
            c.execute('UPDATE assignments SET skipped=1,released=1,lease_until=NULL WHERE id=?',(a['id'],))
        return {'ok':True}
