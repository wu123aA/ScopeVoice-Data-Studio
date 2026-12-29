"""Read only the existing isolated comparison pack. All reports remain in artifacts/v054/quality."""
from pathlib import Path
import csv, json, re, sys, statistics as st, collections, hashlib, difflib
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from backend.voice_qc import inspect_wav
src=ROOT/'artifacts/v053'
pack=src/'试听包'
dest=ROOT/'artifacts/v054/quality'
dest.mkdir(parents=True,exist_ok=True)
def read(p):return json.loads(p.read_text(encoding='utf8'))
def write(p,obj):(dest/p).write_text(json.dumps(obj,indent=1,ensure_ascii=False),encoding='utf8')
def save(p,rows):
    with (dest/p).open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]))
        w.writeheader();w.writerows(rows)
def normal(s):
    # Independent, narrow expansion for the supplied comparisons, with case-sensitive prefixes.
    defs={'V':'volts','mV':'millivolts','ms':'milliseconds','kHz':'kilohertz','MHz':'megahertz','GHz':'gigahertz'}
    def unit(m):
        v=m[1];u=defs[m[2]]
        return v+' '+(u.rstrip('s') if v=='1' and u.endswith('s') else u)
    s=re.sub(r'(\d+(?:\.\d+)?)\s*(V|mV|ms|kHz|MHz|GHz)\b',unit,s)
    words={'1.25':'one point two five','2.5':'two point five','0.05':'zero point zero five','0.5':'zero point five','500':'five hundred','1':'one','2':'two','5':'five','10':'ten','20':'twenty','100':'one hundred'}
    s=re.sub(r'(?<!\w)(\d+(?:\.\d+)?)(?!\w)',lambda m:words.get(m[1],m[1]),s)
    s=re.sub(r'\bM\s+OSI\b','MOSI',s)
    s=re.sub(r'\bC,\s+AN\b','CAN',s)
    s=re.sub(r'\b[A-Z](?:[ -][A-Z])+\b',lambda m:re.sub(r'[- ]','',m[0]),s)
    s=re.sub(r'(?<=\w)-(?=\w)',' ',s)
    return re.findall(r"[\w']+|[−+-]",s.casefold())
def diff(a,b):
    a=normal(a);b=normal(b)
    return ' · '.join({'insert':'疑增','delete':'疑漏','replace':'差异'}[op]+' '+' '.join(a[i:j])+' → '+' '.join(b[k:l]) for op,i,j,k,l in difflib.SequenceMatcher(None,a,b,autojunk=False).get_opcodes() if op!='equal')
tracks=read(src/'player.json')['tracks']
asr=read(dest/'whisper.json') if (dest/'whisper.json').exists() else {'results':{}}
metadata={r['id']:r for r in read(src/'comparison-v2.json')}
with (pack/'读法核对.csv').open(encoding='utf-8-sig') as f:sheet={r[0]:r for r in list(csv.reader(f))[1:]}
assert len(metadata)==len(sheet)==36 and len(tracks)==218
with (src/'samples.csv').open(encoding='utf-8-sig') as f:samples={r[0]:r for r in list(csv.reader(f))[1:]}
notes={
'DEMO-14-zira':'听到 one 和接近 ji-ga-hertz 的音。Whisper 对单位有疑问，需确认偏好的 giga 首音。',
'DEMO-18-zira':'可辨 S P I，decoding 的起首紧接字母，易被拆成 SPID coding。',
'DEMO-19-zira':'可辨 C A N，紧接 decoding，D 边界需要听审。',
'DEMO-19-af_heart-v2':'开头 Can 自然连读，后段 C 与 A N 有停顿。',
'DEMO-20-af_bella-v2':'可听到 M O S I，中间 O S 连得紧。',
'DEMO-21-af_bella-v2':'可听到 M I S O，建议与 20 连续对听。',
'LOCAL-04-JennyNeural':'Disable 起首能辨，high refresh 与 mode 衔接快，句中停顿短。',
'LOCAL-04-af_heart-v2':'mode 与 on 之间停顿可辨，前后分组便于跟读。',
'LOCAL-04-af_bella-v2':'high refresh 段较连贯，mode 后有停顿。',
'LOCAL-04-am_michael-v2':'男声节奏较慢，mode 后分组明显。',
'DEMO-05-bf_emma-v2':'minus、one point two five 和 volts 可辨。',
'DEMO-08-am_michael-v2':'ten 后停一下，microseconds per division 可辨。'}
if (Path(__file__).with_name('quality_notes.json')).exists():notes.update(read(Path(__file__).with_name('quality_notes.json')))
records=[]
for key,v,f,s in tracks:
    assert Path(f).name==f
    item=metadata[key];row=sheet[key];spoken=item['spoken']
    text_ok=row[1]==item['text'] and row[2]==row[4]==item['generated']==spoken and (key not in samples or samples[key][1:3]==row[1:3])
    q=inspect_wav(pack/'audio'/f,spoken,expected_sha=s,revision_ok=text_ok and item['files'][v][0]==f)
    hyp=asr['results'].get(q['sha256'],{}).get('text','')
    delta=diff(spoken,hyp) if hyp else 'NOT RUN'
    records.append(dict(id=key,voice=v,file=f,text=item['text'],spoken=spoken,focus=row[5],text_match=text_ok,**q,
                        asr=hyp,asr_difference=delta,listen=notes.get(Path(f).stem,'')))
by_hash=collections.defaultdict(list);by_id=collections.defaultdict(list);by_voice=collections.defaultdict(list)
for t in records:
    if t['sha256']:by_hash[t['sha256']].append(t)
    by_id[t['id']].append(t);by_voice[t['voice']].append(t)
for t in records:
    same=by_hash.get(t['sha256'],[])
    ts=[x['duration_s'] for x in by_id[t['id']] if x['decoded']]
    t.update(duplicate=len(same)>1,same_files=' | '.join(x['file'] for x in same if x!=t),span_s=round(max(ts)-min(ts),3) if ts else None,
             vs_median=round(t['duration_s']/st.median(ts),3) if ts else None,
             spoken_span_s=round(t['duration_s']-t['lead_s']-t['tail_s'],3) if t['effective_s'] else 0)
    if len({x['spoken'] for x in same})>1:t['warnings'].append('不同读法重复音频')
    if ts and not .6<=t['vs_median']<=1.6:t['warnings'].append('同句时长离群')
    if t['warnings'] and not t['errors']:t['status']='REVIEW'
    for k in ('warnings','errors'):t[k]=' · '.join(t[k])
    t['priority']=bool(t['asr_difference'] or t['errors'] or t['suspect_cut'] or '重复' in t['warnings'])
summary=[]
for v,group in by_voice.items():
    def median(k,g=group):
        a=[x[k] for x in g if x[k] is not None]
        return round(st.median(a),5) if a else None
    overlap=[x for x in group if x['id'].startswith('LOCAL-')]
    summary.append(dict(voice=v,n=len(group),tech_pass=sum(t['status']=='PASS' for t in group),
        tech_review=sum(t['status']=='REVIEW' for t in group),tech_fail=sum(t['status']=='FAIL' for t in group),
        duplicate_refs=sum(t['duplicate'] for t in group),asr_differences=sum(bool(t['asr'] and t['asr_difference']) for t in group),
        heard=sum(bool(t['listen']) for t in group),local12_median_body=median('spoken_span_s',overlap),
        **{'median_'+k:median(k) for k in 'duration_s effective_s lead_s tail_s max_pause_s rms_dbfs peak_dbfs clip_ratio silence_ratio'.split()}))
agg=dict(total=len(records),distinct=len(by_hash),duplicates=sum(len(x)-1 for x in by_hash.values()),different_readings=sum(len(set(r['spoken'] for r in x))>1 for x in by_hash.values()),
    text_matches=sum(t['text_match'] for t in records),heard=sum(bool(t['listen']) for t in records),asr=sum(bool(t['asr']) for t in records),
    asr_flags=sum(bool(t['asr'] and t['asr_difference']) for t in records),status=dict(collections.Counter(t['status'] for t in records)),
    warnings=dict(collections.Counter(t['warnings'] for t in records if t['warnings'])),errors=dict(collections.Counter(t['errors'] for t in records if t['errors'])))
write('summary.json',dict(metrics=agg,voices=summary))
write('tracks.json',records);save('逐条检测.csv',records);save('分音色汇总.csv',summary)
print(agg)
for row in summary:print(row['voice'],row['asr_differences'],row['local12_median_body'],row['median_tail_s'])
for t in records:
    if t['asr_difference']:print(t['file'],t['asr_difference'])
tpl=Path(__file__).with_name('quality_review.html')
if tpl.exists():
    content=tpl.read_text(encoding='utf8').replace('__TRACKS__',json.dumps(records,ensure_ascii=False).replace('<',r'\u003c')).replace('__SUMMARY__',json.dumps(summary,ensure_ascii=False))
    (dest/'听审与评分.html').write_text(content,encoding='utf8')
