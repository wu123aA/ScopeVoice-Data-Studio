import json
from typing import Literal
from fastapi import APIRouter,Depends
from pydantic import BaseModel,Field
from .db import db,uid,one,rows,now
from .security import admin,require
from .qc import inspect

router=APIRouter(prefix='/api/review',dependencies=[Depends(admin)])

class Decision(BaseModel):
    review_version:int
    action:Literal['approve','approve_audio','confirm','draft','return','reject','correct']
    actual_transcript:str|None=Field(None,max_length=2000)
    training_label:str|None=Field(None,max_length=2000)
    normalized_text:str|None=Field(None,max_length=2000)
    reason:str=Field('',max_length=1000)
    purpose:Literal['unknown','train','validation','test','diagnostic','functional']|None=None
    expected_playable:str|None=None

def get(c,rid):
    return require(one(c,'SELECT * FROM active_recordings WHERE id=?',(rid,)),'录音不可访问或授权已失效',404)

def check(rid):
    with db() as c:
        r=get(c,rid)
        rules=one(c,'SELECT * FROM campaign_revisions WHERE id=?',(r['campaign_revision_id'],))
        assets=rows(c,'SELECT * FROM audio_assets WHERE recording_id=?',(rid,))
    state,metrics=inspect(r,assets,rules)
    with db(True) as c:
        get(c,rid)
        c.execute('UPDATE recording_reviews SET qc_state=?,qc_json=? WHERE recording_id=?',(state,metrics,rid))
        if state=='damaged':
            c.execute('UPDATE assignments SET approved_recording_id=NULL WHERE approved_recording_id=?',(rid,))
    return state

@router.post('/{rid}/qc')
def recheck(rid:str):
    check(rid)
    return detail(rid)

@router.get('/{rid}')
def detail(rid:str):
    with db() as c:
        r=get(c,rid)
        from .examples import augment
        augment(c,r)
        r['qc']=json.loads(r.pop('qc_json'))
        r['history']=rows(c,'''SELECT e.*,n.label_revision,n.training_label,n.actual_transcript
            FROM review_events e JOIN annotations n ON n.id=e.annotation_id
            WHERE e.recording_id=? ORDER BY e.review_version DESC''',(rid,))
        r['latest_attempt_no']=c.execute('''SELECT max(coalesce((SELECT max(take_no) FROM recordings WHERE assignment_id=?),0),
            coalesce((SELECT max(take_no) FROM failed_attempts WHERE assignment_id=?),0))''',(r['assignment_id'],r['assignment_id'])).fetchone()[0]
        return r

@router.post('/{rid}')
def review(rid:str,data:Decision,user=Depends(admin)):
    action=data.action
    if action in ('approve','approve_audio','correct','confirm'):
        require(check(rid)!='damaged','音频完整性不通过，已隔离，请检查文件或退回重录',409)
    with db(True) as c:
        r=get(c,rid)
        require(data.review_version==r['review_version'],'审核版本已更新，请关闭后重新打开',409)
        if data.expected_playable:
            require(r['current_playable_recording_id']==data.expected_playable,'已有新录音，请重新打开',409)
        if action in ('approve','correct','approve_audio'):
            require(r['is_current'] or rid==r['approved_recording_id'],'已有较新录音，不能将旧尝试设为批准版本',409)
        if action in ('reject','return'):
            require(data.reason.strip(),'请填写原因')
        old=one(c,'SELECT * FROM annotations WHERE id=?',(r['annotation_id'],))
        def value(k):
            text=getattr(data,k)
            return text.strip() if text is not None else old[k]
        actual,label,norm=map(value,['actual_transcript','training_label','normalized_text'])
        if action=='correct':
            require(r['kind']=='read' and r['candidate_label'],'请人工转写并确认标签')
            actual,label=r['prompt_text'],r['candidate_label']
        status={'approve':'approved','correct':'approved','approve_audio':'approved','return':'returned','reject':'rejected'}.get(action,r['audio_status'])
        purpose=data.purpose or r['purpose']
        if purpose=='train' and r['campaign_purpose'] in ('test','validation','functional'):
            require(False,'受保护用途不可直接转训练，请使用独立训练任务',409)
        if action in ('approve','correct','confirm'):
            require(actual and label and not any(ch in label for ch in ('\r','\n','\0')),'请填写真实转写和单行训练标签')
            require(not (r['kind']=='free' and action=='correct'),'自由表达需人工转写')
        stamp=now()
        rev=r['review_version']+1
        aid=r['annotation_id']
        if action in ('approve','correct','confirm','draft'):
            if old['label_status']=='approved':
                c.execute("UPDATE annotations SET label_status='superseded' WHERE id=?",(aid,))
            aid=uid()
            c.execute('''INSERT INTO annotations(id,recording_id,label_revision,candidate_label,label_source,actual_transcript,
                      training_label,normalized_text,label_status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)''',
                (aid,rid,old['label_revision']+1,old['candidate_label'],old['label_source'],actual,label,norm,
                 'pending' if action=='draft' else 'approved',stamp))
        c.execute('''UPDATE recording_reviews SET review_version=?,audio_status=?,reviewer_id=?,reviewed_at=?,reason=?,purpose=?
            WHERE recording_id=?''',(rev,status,user['id'],stamp,data.reason.strip(),purpose,rid))
        c.execute('INSERT INTO review_events VALUES(?,?,?,?,?,?,?)',(rid,rev,user['id'],stamp,data.reason.strip(),action,aid))
        if action in ('reject','return'):
            c.execute('UPDATE assignments SET approved_recording_id=NULL WHERE id=? AND approved_recording_id=?',(r['assignment_id'],rid))
            if r['is_current']:
                c.execute('UPDATE assignments SET released=? WHERE id=?',(action=='reject',r['assignment_id']))
        elif action in ('approve','correct','approve_audio'):
            c.execute('UPDATE assignments SET approved_recording_id=? WHERE id=?',(rid,r['assignment_id']))
    return detail(rid)
