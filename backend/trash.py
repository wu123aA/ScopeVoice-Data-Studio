"""Reversible revocation. Lifecycle operations serialize with upload admission and commit."""
import json,secrets,sqlite3,time
from typing import Literal
from fastapi import APIRouter,Depends
from pydantic import BaseModel,Field
from .db import db,one,rows,uid,digest,now,DATA
from .security import admin,require
router=APIRouter(prefix='/api/trash',dependencies=[Depends(admin)])
CLOSED='任务已关闭，原邀请已失效。请保留本地草稿并联系发布者。'

def retired(c,token):
    return one(c,'SELECT 1 FROM retired_invites WHERE hash=?',(digest(token),))

def admit(token):
    with db(True) as c:
        if retired(c,token):return False
        t=one(c,'SELECT id FROM campaigns WHERE token=?',(token,))
        if not t:return None
        key=uid()
        c.execute('INSERT INTO in_flight VALUES(?,?,?)',(key,t['id'],int(time.time())))
        return key

def finish(key):
    if key:
        with db(True) as c:c.execute('DELETE FROM in_flight WHERE id=?',(key,))

def snapshot(c,vid,cid):
    signature=[]
    for statement,arg in [
        ('SELECT * FROM campaign_revisions WHERE id=?',vid),
        ('SELECT * FROM campaign_sources WHERE campaign_revision_id=? ORDER BY rowid',vid),
        ('SELECT i.*,d.demo_id,d.info FROM campaign_items i LEFT JOIN demo_snapshot d ON d.campaign_item_id=i.id WHERE i.campaign_revision_id=? ORDER BY position',vid),
        ('SELECT s.id,s.participant_id,a.id,a.campaign_item_id FROM consents s LEFT JOIN assignments a ON s.id=a.consent_id WHERE s.campaign_id=? ORDER BY s.id,a.id',cid),
        ('SELECT r.id FROM recordings r JOIN assignments a ON a.id=r.assignment_id JOIN consents s ON s.id=a.consent_id WHERE s.campaign_id=? ORDER BY r.id',cid)]:
        signature.append(digest(repr([tuple(row) for row in c.execute(statement,(arg,))])))
    return digest(''.join(signature))

def details(c,cid):
    t=one(c,"""SELECT t.id,t.status,v.name,v.id vid,coalesce(b.stage,'active') stage,b.stamp
       FROM campaigns t JOIN campaign_revisions v ON v.campaign_id=t.id LEFT JOIN trash_state b ON b.campaign_id=t.id WHERE t.id=?""",(cid,))
    if not t:return dict(id=cid,stage='gone',reason='任务不存在或已彻底删除')
    def n(query):return c.execute(query,(cid,)).fetchone()[0]
    assignments=' FROM assignments a JOIN consents s ON s.id=a.consent_id WHERE s.campaign_id=?'
    t.update(people=n('SELECT count(*) FROM consents WHERE campaign_id=?'),
             complete=n('SELECT count(*)'+assignments+' AND a.current_playable_recording_id IS NOT NULL'),
             takes=n('SELECT count(*) FROM recordings WHERE assignment_id IN (SELECT a.id'+assignments+')'),
             uploads=n('SELECT count(*) FROM in_flight WHERE started>unixepoch()-1800 AND campaign_id=?'),
             datasets=n('SELECT count(distinct dataset_version_id) FROM dataset_members WHERE campaign_id=?'),
             failures=n('SELECT count(*) FROM failed_attempts WHERE assignment_id IN (SELECT a.id'+assignments+')'),
             actions=n('SELECT count(*) FROM consent_actions WHERE consent_id IN (SELECT id FROM consents WHERE campaign_id=?)'))
    has_file=any(any(folder.rglob('*.*')) for folder in (DATA/'audio/raw'/cid,DATA/'audio/standard'/cid) if folder.is_dir())
    t['protected']=bool(t['takes'] or t['datasets'] or t['failures'] or t['actions'] or has_file)
    t['reason']='上传处理中，请稍后重试' if t['uploads'] else ('仅回收 · 有录音、文件或数据集' if t['takes'] or t['datasets'] or has_file else '仅回收 · 有失败尝试或授权处理记录' if t['protected'] else '空任务 · 回收后可彻底删除')
    return t

class Selection(BaseModel):
    ids:list[str]=Field(min_length=1,max_length=500)
class Action(Selection):
    action:Literal['trash','restore','purge']
    request_id:str=Field(pattern='^[a-zA-Z0-9_-]{12,80}$')
    confirm:str=''

@router.get('')
def listing():
    with db() as c:return [details(c,r[0]) for r in c.execute("SELECT campaign_id FROM trash_state WHERE stage='trash' ORDER BY stamp DESC")]

@router.post('/preview')
def preview(body:Selection):
    with db() as c:return [details(c,x) for x in dict.fromkeys(body.ids)]

def apply(c,x,action,actor):
    cid=x['id']
    if x['stage']=='gone':return x['reason']
    if x['uploads']:return x['reason']
    vid=x['vid']
    if action=='trash':
        if x['stage']=='trash':return '已在回收站'
        token=one(c,'SELECT token FROM campaigns WHERE id=?',(cid,))['token']
        c.execute('INSERT OR IGNORE INTO retired_invites VALUES(?,?)',(digest(token),now()))
        c.execute("UPDATE campaigns SET status='ended',token=? WHERE id=?",('!'+uid(),cid))
        c.execute("INSERT OR REPLACE INTO trash_state VALUES(?,'trash',?,?)",(cid,now(),snapshot(c,vid,cid)))
        return '已移入回收站'
    if x['stage']!='trash':return '任务不在回收站'
    expected=one(c,'SELECT fingerprint FROM trash_state WHERE campaign_id=?',(cid,))['fingerprint']
    if snapshot(c,vid,cid)!=expected:return '快照或关联变化，请核查'
    if action=='restore':
        c.execute("UPDATE trash_state SET stage='restored' WHERE campaign_id=?",(cid,))
        c.execute("UPDATE campaigns SET status='paused' WHERE id=?",(cid,))
        assert snapshot(c,vid,cid)==expected
        return '已恢复 · 暂停中'
    if x['protected']:return x['reason']
    c.execute('DELETE FROM in_flight WHERE campaign_id=?',(cid,))
    c.execute('INSERT INTO retained_consents SELECT id,participant_id,campaign_id,version,terms,accepted_at,withdrawn_at,deleted_at FROM consents WHERE campaign_id=?',(cid,))
    for table in ('assignments','recording_sessions'):
        c.execute('DELETE FROM '+table+' WHERE consent_id IN (SELECT id FROM consents WHERE campaign_id=?)',(cid,))
    for table in ('consents','campaign_events','trash_state'):
        c.execute('DELETE FROM '+table+' WHERE campaign_id=?',(cid,))
    c.execute('DELETE FROM demo_snapshot WHERE campaign_item_id IN (SELECT id FROM campaign_items WHERE campaign_revision_id=?)',(vid,))
    for table in ('demo_settings','campaign_sources','campaign_items'):
        c.execute('DELETE FROM '+table+' WHERE campaign_revision_id=?',(vid,))
    c.execute('DELETE FROM campaign_revisions WHERE id=?',(vid,))
    c.execute('DELETE FROM campaigns WHERE id=?',(cid,))
    return '已彻底删除空任务'

@router.post('/apply')
def execute(body:Action,user=Depends(admin)):
    require(body.action!='purge' or body.confirm=='彻底删除','彻底删除需要二次确认')
    signature=digest(body.model_dump_json())
    with db(True) as c:
        old=one(c,'SELECT * FROM task_audit WHERE request_id=?',(body.request_id,))
        if old:
            require(old['signature']==signature and old['actor']==user['id'],'操作编号冲突',409)
            return json.loads(old['result'])
        result=[]
        for cid in dict.fromkeys(body.ids):
            x=details(c,cid)
            c.execute('SAVEPOINT change_task')
            try:message=apply(c,x,body.action,user['id'])
            except sqlite3.IntegrityError:
                c.execute('ROLLBACK TO change_task')
                message='有关联依赖，未删除'
            c.execute('RELEASE change_task')
            result.append(dict(id=cid,name=x.get('name',''),message=message,takes=x.get('takes',0),datasets=x.get('datasets',0)))
        c.execute('INSERT INTO task_audit VALUES(?,?,?,?,?,?)',(body.request_id,user['id'],now(),body.action,signature,json.dumps(result,ensure_ascii=False)))
        return result
