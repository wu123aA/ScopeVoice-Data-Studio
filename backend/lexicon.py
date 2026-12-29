"""Administrator-controlled, immutable pronunciation revisions. No ASR writes."""
import csv,io,json,tempfile,zipfile
from pathlib import Path
from typing import Literal
from fastapi import APIRouter,Depends,Response,UploadFile,HTTPException
from pydantic import BaseModel,ConfigDict,Field,ValidationError,model_validator
import openpyxl
from .security import admin,require
from .db import DATA,db,one,rows,now
from .readings import SEED,matches,reading,language,spoken_form

router=APIRouter(prefix='/api/lexicon',dependencies=[Depends(admin)])

class Entry(BaseModel):
    model_config=ConfigDict(str_strip_whitespace=True,str_max_length=200,extra='forbid')
    term:str=Field(min_length=1,max_length=60)
    en:str=Field(min_length=1)
    zh:str=''
    mixed:str=''
    mode:Literal['spell','natural','custom']='custom'
    alternatives:str=''
    phonemes:str=''
    sensitive:bool=True
    languages:str='en,zh,mixed'
    context:str=''
    priority:int=Field(default=100,ge=0,le=1000)
    enabled:bool=True

    @model_validator(mode='after')
    def validate_rule(self):
        self.languages=','.join(dict.fromkeys(v.strip() for v in self.languages.replace('，',',').split(',')))
        if set(self.languages.split(','))-{'en','zh','mixed'}:raise ValueError('language')
        if self.mode=='spell' and not any(ch.isalnum() for ch in self.term):raise ValueError('spelling')
        for field in self.model_dump().values():
            if isinstance(field,str) and ('\x00' in field or '\n' in field or '\r' in field):raise ValueError('single line')
        if self.term.lower()=='can' and self.term!='CAN' and not self.sensitive:raise ValueError('CAN')
        return self

class Draft(BaseModel):
    version:int=Field(ge=0)
    entries:list[Entry]=Field(max_length=1000)
    reason:str=Field(default='',max_length=150)
    def plain(self):
        require(len({(x.term,x.context,x.languages) for x in self.entries})==len(self.entries),'同一术语、语言与语境有重复配置')
        return [x.model_dump() for x in self.entries]

def active(c):
    row=one(c,'SELECT id,entries FROM lexicon_versions ORDER BY id DESC LIMIT 1')
    return (row['id'],json.loads(row['entries'])) if row else (0,SEED)

def at(c,version):
    if not version:return SEED
    item=require(one(c,'SELECT entries FROM lexicon_versions WHERE id=?',(version,)),'找不到此版本',404)
    return json.loads(item['entries'])

@router.get('')
def index():
    with db() as c:
        v,entries=active(c)
        history=rows(c,'SELECT l.id,l.stamp,l.reason,a.username FROM lexicon_versions l LEFT JOIN admins a ON a.id=l.actor ORDER BY l.id DESC')
        history.append(dict(id=0,reason='项目候选读法',stamp='',username=''))
        return dict(version=v,entries=entries,history=history)

@router.get('/revision/{version}')
def revision(version:int):
    with db() as c:return at(c,version)

@router.post('/save')
def save(body:Draft,user=Depends(admin)):
    entries=body.plain()
    with db(True) as c:
        v,old=active(c)
        require(v==body.version,'词典已被修改，请重新载入后核对',409)
        require(old!=entries,'词典没有变化')
        c.execute('INSERT INTO lexicon_versions(stamp,actor,reason,entries) VALUES(?,?,?,?)',
                  (now(),user['id'],body.reason.strip() or '管理员保存词典',json.dumps(entries,ensure_ascii=False)))
    return index()

class Impact(Draft):
    term:Entry|None=None
    compare:int|None=None

@router.post('/impact')
def impact(body:Impact):
    new=body.plain()
    focus=body.term.model_dump() if body.term else None
    with db() as c:
        v,old=active(c)
        require(v==body.version,'请先刷新词典',409)
        if body.compare is not None:old=at(c,body.compare)
        prompts=rows(c,"""SELECT i.revision_id,i.text,i.language,i.enabled,b.name corpus,h.spoken hint
            FROM current_items i JOIN corpora b ON i.corpus_id=b.id
            LEFT JOIN demo_hints h ON h.revision_id=i.revision_id ORDER BY b.name,i.position""")
    result=[]
    for r in prompts:
        lang=language(r)
        if focus and not any(matches(focus,r['text'])):continue
        before=r['hint'] or reading(r['text'],{},rules=old,lang=lang)
        spoken=r['hint'] or reading(r['text'],{},rules=new,lang=lang)
        if focus or spoken!=before:
            result.append(dict(r,language=lang,previous=before,spoken=spoken,changed=spoken!=before,status='',source=''))
    return result

class Listen(Draft):
    text:str=Field(min_length=1,max_length=400)
    voice:Literal['zira','af_heart','af_bella','am_michael','bf_emma']='zira'
    lang:Literal['en','zh','mixed']='en'
    isolated:Entry|None=None

@router.post('/listen')
def listen(body:Listen):
    from . import examples,voices
    spoken=spoken_form(body.isolated.model_dump(),body.lang) if body.isolated else reading(body.text,{},rules=body.plain(),lang=body.lang)
    payload={'spoken':spoken}
    if body.lang!='en':return payload
    require(0<len(spoken)<=800,'试听文本过长')
    import base64
    try:
        if body.voice=='zira':
            with tempfile.TemporaryDirectory(dir=DATA/'temporary') as f:
                blob=examples.synth(Path(f),spoken)
        else:blob=voices.render(spoken,body.voice,1)
    except Exception:raise HTTPException(422,'所选本地音色不可用或含不支持的文字')
    return dict(payload,wav=base64.b64encode(blob).decode('ascii'))

HEADERS={'term':'术语','en':'英文读法','zh':'中文读法','mixed':'混合读法','mode':'模式','alternatives':'备选读法','phonemes':'音素','sensitive':'区分大小写','languages':'语言','context':'语境','priority':'优先级','enabled':'启用'}
@router.get('/export')
def export():
    with db() as c:v,entries=active(c)
    buf=io.StringIO(newline='')
    w=csv.writer(buf)
    w.writerow(HEADERS.values())
    for e in entries:
        w.writerow([("'"+val if isinstance(val,str) and val.startswith(('=','+','-','@',"'")) else val) for val in (e[k] for k in HEADERS)])
    return Response(buf.getvalue().encode('utf-8-sig'),media_type='text/csv',headers={'Content-Disposition':f'attachment; filename="lexicon-{v}.csv"'})

@router.post('/import')
def read_file(file:UploadFile):
    raw=file.file.read(2_000_001)
    require(len(raw)<=2_000_000,'词典文件须小于 2 MB')
    try:
        if (file.filename or '').lower().endswith('.xlsx'):
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                require(len(z.infolist())<200 and sum(x.file_size for x in z.infolist())<12_000_000,'解压后词典过大')
            book=openpyxl.load_workbook(io.BytesIO(raw),read_only=True,data_only=True,keep_links=False)
            try:lines=list(book.active.iter_rows(max_col=20,max_row=1002,values_only=True))
            finally:book.close()
        elif (file.filename or '').lower().endswith('.csv'):
            lines=list(csv.reader(io.StringIO(raw.decode('utf-8-sig'))))
        else:raise ValueError()
        labels={v:k for k,v in HEADERS.items()}|{k:k for k in HEADERS}
        keys=[labels.get(str(v).strip()) for v in lines[0]]
        require('term' in keys and 'en' in keys,'文件需要术语、英文读法两列，可参考导出 CSV')
        result=[]
        for n,row in enumerate(lines[1:],2):
            if not any(str(x or '').strip() for x in row):continue
            require(n<=1001,'最多导入 1000 条')
            data={k:str(x).strip().removeprefix("'") for k,x in zip(keys,row) if k and x is not None and str(x).strip()}
            try:result.append(Entry(**data).model_dump())
            except ValidationError:raise HTTPException(400,f'第 {n} 行内容不合法，请核对语言、模式和读法')
        require(result,'未发现可导入术语')
        return result
    except HTTPException:raise
    except Exception:raise HTTPException(400,'请检查 XLSX 或 UTF-8 CSV 文件')
