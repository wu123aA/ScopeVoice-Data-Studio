import os
"""Archive obsolete English examples and enqueue a local Emma replacement batch."""
from pathlib import Path
import sqlite3,shutil,hashlib,json,sys,datetime
from uuid import uuid4
root=Path(__file__).resolve().parents[1]
assert root==Path(os.environ['SCOPEVOICE_EXPECTED_ROOT']).resolve()
sys.path.insert(0,str(root))
from backend import batches
from backend.db import db,now,digest
store=root/'data/examples'
backup=root/'backups'/('before-emma-replace-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S'))
backup.mkdir()
with sqlite3.connect(root/'data/studio.sqlite3',timeout=20) as src,sqlite3.connect(backup/'studio.sqlite3') as dst:
    src.backup(dst)
    assert dst.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
    old=[(r[0],r[1],r[2]) for r in dst.execute("""SELECT d.id,d.status,d.wav_hash FROM demos d
        JOIN item_revisions i ON i.id=d.revision_id JOIN items x ON x.id=i.item_id
        WHERE i.language='en' AND d.status IN ('pending','queued','ready') AND (d.source LIKE 'Zira%' OR d.source LIKE '暂停 · Zira%')""")]
    refs={r[0] for r in dst.execute('SELECT demo_id FROM demo_snapshot WHERE demo_id IS NOT NULL')}
    refs|={r[0] for r in dst.execute('SELECT asset FROM voice_choices WHERE asset IS NOT NULL')}
    for row in dst.execute('SELECT output,previous,prior_ready FROM voice_jobs'):
        refs.update(x for x in row if x)
    refs|={r[0] for r in dst.execute('SELECT output FROM voice_inspections')}
    ids_to_remove={i for i,s,h in old if s in ('pending','queued') and i not in refs}
    assets={h for _,s,h in old if h}
    assert len(ids_to_remove)==4704 and len(refs)==1, (len(ids_to_remove),len(refs))
    assert len([1 for _,s,_ in old if s=='ready'])==1
    (backup/'examples').mkdir()
    for h in assets:
        source=store/(h+'.wav')
        if not source.is_file() or digest(source.read_bytes())!=h:raise RuntimeError('示范音缺失或校验不一致 '+h)
        shutil.copy2(source,backup/'examples'/(h+'.wav'))
        if digest((backup/'examples'/(h+'.wav')).read_bytes())!=h:raise RuntimeError('示范音备份校验失败')
    report=dict(backup=backup.name,old_records=len(old),removed_records=len(ids_to_remove),original_files=len(assets),retained_referenced=1)
    (backup/'manifest.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
ids_sorted=sorted(ids_to_remove)
batchid=uuid4().hex
with db(True) as c:
    present={r[0] for r in c.execute("SELECT id FROM demos WHERE id IN (SELECT value FROM json_each(?))",(json.dumps(ids_sorted),))}
    if present!=ids_to_remove:raise RuntimeError('示范音状态变化，请重新检查')
    for table,column in [('demo_snapshot','demo_id'),('voice_choices','asset'),('voice_jobs','output'),('voice_jobs','previous'),('voice_jobs','prior_ready'),('voice_inspections','output')]:
        if c.execute('SELECT 1 FROM '+table+' WHERE '+column+' IN (SELECT value FROM json_each(?)) LIMIT 1',(json.dumps(ids_sorted),)).fetchone():
            raise RuntimeError('发现新的示范音引用，未删除')
    c.execute('DELETE FROM demos WHERE id IN (SELECT value FROM json_each(?))',(json.dumps(ids_sorted),))
    revisions=[r[0] for r in c.execute("SELECT revision_id FROM current_items WHERE language='en' ORDER BY position")]
    assert len(revisions)==4704
    body=batches.Request(ids=revisions,request_id=batchid,include_ready=True,sound={'voice':'bf_emma','version':'v2'})
    proposal=batches.proposal(c,body)
    plan=batches.preview_of(proposal,body)
    if (plan['total'],plan['valid'],plan['raw'])!=(4704,4702,2):raise RuntimeError('语料范围已变化，未提交')
    settings=json.dumps(dict(body.model_dump(exclude={'ids','preview_hash','request_id'}),lex_version=plan['lex_version']),ensure_ascii=False)
    actor=c.execute('SELECT id FROM admins ORDER BY rowid LIMIT 1').fetchone()[0]
    c.execute("INSERT INTO voice_batches VALUES(?,?,?,?,?,'running')",(batchid,digest(body.model_dump_json()),now(),actor,settings))
    c.executemany("INSERT INTO voice_jobs(batch_id,rev,text,spoken,previous,prior_ready,state,note,risk) VALUES(?,?,?,?,?,?,?,?,?)",
        [(batchid,x['rev'],x['text'],x['spoken'],x['previous'],x['prior_ready'],'skipped' if x['note'] else 'queued',x['note'],x['risk']) for x in proposal])
    orphan_hashes={h for _,s,h in old if h and not c.execute('SELECT 1 FROM demos WHERE wav_hash=? OR original_hash=? LIMIT 1',(h,h)).fetchone()}
    report.update(batch=batchid,total=plan['total'],queued=plan['valid'],skipped=plan['skip'],risks=plan['risks'],orphan_files=len(orphan_hashes))
    (backup/'manifest.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
# Remove only unreferenced old assets and recheck under the same write lock as new asset commits.
removed=0
for h in orphan_hashes:
    with db(True) as c:
        if not c.execute('SELECT 1 FROM demos WHERE wav_hash=? OR original_hash=? LIMIT 1',(h,h)).fetchone():
            p=store/(h+'.wav')
            if p.exists():
                if digest(p.read_bytes())!=h:raise RuntimeError('旧文件校验异常，已停止清理')
                p.unlink();removed+=1
report['removed_files']=removed
(backup/'manifest.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
print(json.dumps(report,ensure_ascii=False))
