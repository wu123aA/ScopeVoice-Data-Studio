import os
"""Read-only survey of the baseline in an isolated copy."""
from pathlib import Path
import sqlite3,json,sys,re,csv,collections,hashlib
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from backend.readings import reading,ambiguities,SEED,matches
out=root/'artifacts/v054'
backup=json.loads((out/'baseline.json').read_text('utf8'))['backup']
db=root/'backups'/backup/'data/studio.sqlite3'
assert db.resolve().is_relative_to(root/'backups')
with sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True) as c:
    texts=c.execute("select revision_id,text from current_items where language='en' order by position").fetchall()
from backend.lexicon import HEADERS
with (out/'lexicon.csv').open('w',encoding='utf-8-sig',newline='') as f:
    csv.writer(f).writerows([HEADERS.values(),*[[e[k] for k in HEADERS] for e in SEED]])
sources=Path(os.environ['SCOPEVOICE_HISTORICAL_PROJECTS_ROOT'])
refs=['tts_dataset_studio/docs/TERM_READINGS_AND_COLLECTION_20261130.md','tts_dataset_studio/docs/EXCEL_TERM_PRONUNCIATION_AUDIT.md','tts_dataset_studio/studio/term_readings_v3.json','sensevoice_finetune/english_emergency_metrics.py']
versions={k:hashlib.sha256((sources/k).read_bytes()).hexdigest() for k in refs}
report={'historical_sources':versions,'total':len(texts),'rules':len(SEED),'occurrences':{r['term']:sum(any(matches(r,t)) for _,t in texts) for r in SEED}}
with (out/'lex-scan.csv').open('w',encoding='utf-8-sig',newline='') as f:
    w=csv.writer(f);w.writerow(['revision_id','屏幕原文','候选读法','待核对'])
    counts=collections.Counter()
    for rid,t in texts:
        s=reading(t,{})
        warn=ambiguities(s)
        counts[warn or '未触发符号检查']+=1
        w.writerow([rid,*[("'"+x if x.startswith(('=','+','-','@')) else x) for x in (t,s,warn)]])
    report['signals']=counts
samples=json.loads((root/'artifacts/v053/comparison-v2.json').read_text('utf8'))
report['sample_matches']=sum(reading(r['text'],{})==r['spoken'] for r in samples)
print(report)
(out/'lex-scan.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
