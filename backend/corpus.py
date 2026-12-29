import csv, io, json, time, zipfile, re
from fastapi import APIRouter, Depends, UploadFile, File, Form, HTTPException
from pydantic import BaseModel, Field
import openpyxl
from .security import admin, require
from .db import DATA, db, one, rows, uid, now, digest

router=APIRouter(prefix='/api',dependencies=[Depends(admin)])
ALIASES={
'spoken':'整句读法 示范读法 spoken demo_text',
'demo_file':'示范音文件名 demo_file demo_filename',
'terms':'术语 关键词 term terms keywords',
'reading':'读法 指定读法 发音 reading pronunciation',
'custom_label':'备用标签 自定义标签 custom_label',
'text':'朗读文本 指令 指令内容 文本 内容 句子 text prompt prompt_text spoken_prompt original_text sentence',
'asr':'asr asr标签 训练标签 标签 label source_asr_label reference_asr_text training_label',
'language':'语种 语言 language lang',
'external_id':'id 编号 指令编号 指令id 原始id 外部编号 command_id external_id',
'category':'类别 分类 category',
'scpi':'scpi scpi指令 scpi_command'
}

class Corpus(BaseModel):
    name:str=Field(max_length=128)

class Item(BaseModel):
    text:str
    asr:str=''
    external_id:str=''
    language:str=''
    category:str=''
    scpi:str=''
    terms:str=''
    reading:str=''
    spoken:str=''
    demo_file:str=''
    custom_label:str=''

class Commit(BaseModel):
    token:str=Field(pattern=r'^[a-f0-9]{32}$')
    mapping:dict[str,int]

def clean(value):
    return '' if value is None else str(value).strip()

def corpus(c,cid):
    return require(one(c,'SELECT *, (SELECT count(*) FROM items WHERE corpus_id=corpora.id) item_count FROM corpora WHERE id=?',(cid,)),'找不到语料库',404)

@router.get('/corpora')
def list_corpora():
    with db() as c:
        return rows(c,'SELECT *, (SELECT count(*) FROM items WHERE corpus_id=corpora.id) item_count FROM corpora ORDER BY created_at DESC,rowid DESC')

@router.post('/corpora')
def add(data:Corpus):
    name=require(data.name.strip(),'请填写语料库名称')
    with db(True) as c:
        cid=uid()
        c.execute('INSERT INTO corpora(id,name,created_at) VALUES(?,?,?)',(cid,name,now()))
        return corpus(c,cid)

@router.get('/corpora/{cid}/items')
def list_items(cid:str,q:str='',language:str=''):
    with db() as c:
        corpus(c,cid)
        result=rows(c,"""SELECT * FROM current_items WHERE corpus_id=? AND
         (?='' OR instr(lower(text||' '||external_id||' '||asr||' '||category||' '||scpi),lower(?))>0)
         AND (?='' OR language=?) ORDER BY position""",(cid,q,q,language,language))

        counts={r["item_id"]:r for r in rows(c,'''SELECT item_id,SUM(is_current) received,SUM(id=approved_recording_id) approved
            FROM active_recordings WHERE corpus_id=? GROUP BY item_id''',(cid,))}
        hints={r['revision_id']:r for r in rows(c,'SELECT * FROM demo_hints')}
        for item in result:
            item.update(hints.get(item['revision_id'],dict(spoken='',demo_file='')))
            stat=counts.get(item['id'],{})
            item.update(enabled=bool(item['enabled']),received=stat.get('received') or 0,approved=stat.get('approved') or 0)
        return result

class Batch(BaseModel):
    ids:list[str]=Field(min_length=1,max_length=50000)
    enabled:bool

@router.post('/items/batch')
def batch(data:Batch):
    with db(True) as c:
        arg=(json.dumps(list(set(data.ids))),)
        found=rows(c,'SELECT corpus_id,id FROM items WHERE id IN (SELECT value FROM json_each(?))',arg)
        require(len(found)==len(set(data.ids)),'部分指令已失效，请刷新')
        c.execute('UPDATE items SET enabled=? WHERE id IN (SELECT value FROM json_each(?))',(data.enabled,*arg))
        for cid in {r['corpus_id'] for r in found}: bump(c,cid)
    return {'updated':len(found)}

def bump(c,cid):
    c.execute('UPDATE corpora SET version=version+1 WHERE id=?',(cid,))
    return corpus(c,cid)['version']

def revise(c,ident,version,rev,f,src=None,line=None,original=None):
    require(0<len(f['text'])<=2000 and all(len(a)<=2000 for a in f.values()),'朗读文本不能为空，每个字段最多 2000 字')
    rid=uid()
    c.execute('INSERT INTO item_revisions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
        (rid,ident,rev,version,src,line,original,f['text'],f['language'],f['asr'],f['external_id'],f['category'],f['scpi'],now(),f['terms'],f['reading'],f['custom_label']))
    if f.get('spoken') or f.get('demo_file'):c.execute('INSERT INTO demo_hints VALUES(?,?,?)',(rid,f.get('spoken',''),f.get('demo_file','')))

@router.post('/corpora/{cid}/items')
def append(cid:str,item:Item):
    with db(True) as c:
        count=corpus(c,cid)['item_count']
        ident=uid()
        c.execute('INSERT INTO items(id,corpus_id,position) VALUES(?,?,?)',(ident,cid,count+1))
        revise(c,ident,bump(c,cid),1,{k:clean(v) for k,v in item.model_dump().items()})
        return one(c,'SELECT * FROM current_items WHERE id=?',(ident,))

@router.put('/items/{iid}')
def edit(iid:str,item:Item):
    with db(True) as c:
        old=require(one(c,'SELECT * FROM current_items WHERE id=?',(iid,)),'找不到指令',404)
        old.update(one(c,'SELECT * FROM demo_hints WHERE revision_id=?',(old['revision_id'],)) or {})
        f={k:old.get(k,'') for k in ALIASES}
        f.update({k:clean(v) for k,v in item.model_dump(exclude_unset=True).items()})
        revise(c,iid,bump(c,old['corpus_id']),old['revision']+1,f)
        return one(c,'SELECT * FROM current_items WHERE id=?',(iid,))

def materialize(stream):
    result=[]
    size=0
    for i,row in enumerate(stream,1):
        size+=len(row)
        require(i<=50001 and len(row)<=128 and size<1500000,'单次导入最多 5 万行、128 列及 150 万单元格，请分批')
        result.append(list(map(clean,row)))
    return result

def read_source(raw,name,sheet,pasted,issues):
    if pasted:
        return [],'',materialize(([r] for r in raw.decode().splitlines()))
    if name.lower().endswith('.csv'):
        try:
            body=raw.decode('utf-8-sig')
        except UnicodeDecodeError:
            body=raw.decode('gb18030')
        try:
            sep=csv.Sniffer().sniff(body[:4096],delimiters=',;\t').delimiter
        except csv.Error:
            sep=','
        return [],'',materialize(csv.reader(io.StringIO(body,newline=''),delimiter=sep))
    require(name.lower().endswith('.xlsx'),'请使用 .xlsx 或 .csv 文件')
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        require(len(z.infolist())<2048 and sum(f.file_size for f in z.infolist())<128*1024**2,'Excel 解压后过大，请拆分')
    book=openpyxl.load_workbook(io.BytesIO(raw),read_only=True,data_only=False,keep_links=False)
    try:
        sheet=sheet or book.sheetnames[0]
        require(sheet in book.sheetnames,'请选择有效工作表')
        ws=book[sheet]
        ws.reset_dimensions()
        def records():
            for idx,row in enumerate(ws.iter_rows(),1):
                if any(cell.data_type in {'e','f'} for cell in row):
                    issues[idx]='公式或错误值，跳过。请粘贴为纯文本后再导入'
                    yield ['']*len(row)
                else:
                    yield [cell.value for cell in row]
        return book.sheetnames,sheet,materialize(records())
    finally:
        book.close()

@router.post('/imports/preview')
def preview(file:UploadFile|None=File(None),text:str=Form(''),header:bool|None=Form(None),sheet:str=Form(''),user=Depends(admin)):
    raw=file.file.read(32*1024**2+1) if file else text.encode()
    require(0<len(raw)<=32*1024**2,'内容为空或超过 32 MB')
    name=(file.filename or '') if file else '粘贴文本'
    issues={}
    try:
        sheets,sheet,allrows=read_source(raw,name,sheet,not file,issues)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(400,'文件无法读取，请检查格式、编码和工作表内容')
    require(allrows,'未读到数据')
    n=max(map(len,allrows))
    require(n>0,'表格没有可读取的列')
    if header is None:
        known={alias for values in ALIASES.values() for alias in values.split()}
        header=bool(file) and len(allrows)>1 and any(col.lower().replace(' ','') in known for col in allrows[0])
    head=allrows[0] if header else []
    columns=[head[i] if i<len(head) and head[i] else f'第 {i+1} 列' for i in range(n)]
    mapping={}
    for i,col in enumerate(columns):
        for key,aliases in ALIASES.items():
            if col.lower().replace(' ','') in aliases.split():
                mapping.setdefault(key,i)
    if 'text' not in mapping:
        mapping['text']=0
    content=[dict(line=i+1,cells=row,issue=issues.get(i+1)) for i,row in enumerate(allrows) if not header or i>0]
    token=uid()
    for f in (DATA/'previews').glob('*.json'):
        if f.stat().st_mtime<time.time()-3600:
            f.unlink(missing_ok=True)
    (DATA/'previews'/f'{token}.json').write_text(json.dumps(dict(owner=user['id'],name=name,sha=digest(raw),rows=content,sheet=sheet,width=n),ensure_ascii=False),encoding='utf8')
    return dict(header=header,token=token,sheet=sheet,sheets=sheets,rows=content,columns=columns,mapping=mapping)

@router.post('/corpora/{cid}/import')
def commit(cid:str,data:Commit,user=Depends(admin)):
    path=DATA/'previews'/f'{data.token}.json'
    require(path.is_file() and time.time()-path.stat().st_mtime<3600,'预览已失效，请重新导入',409)
    src=json.loads(path.read_text(encoding='utf8'))
    require(src['owner']==user['id'],'无访问权限',403)
    m=data.mapping
    require('text' in m and all(k in ALIASES and 0<=v<src['width'] for k,v in m.items()),'请正确映射朗读文本及其他字段')
    issues=[]
    count=duplicates=skipped=0
    with db(True) as c:
        start=corpus(c,cid)['item_count']
        require(not one(c,'SELECT id FROM imports WHERE id=?',(data.token,)),'已经导入',409)
        c.execute('INSERT INTO imports VALUES(?,?,?,?,?,?,?)',(data.token,cid,src['name'],src['sha'],src['sheet'],json.dumps(m),now()))
        ver=bump(c,cid)
        external={r[0] for r in c.execute("SELECT external_id FROM current_items WHERE corpus_id=? AND external_id<>''",(cid,))}
        seen={r[0] for r in c.execute('SELECT text FROM current_items WHERE corpus_id=?',(cid,))}
        for row in src['rows']:
            vals=row['cells']
            f={k:vals[m[k]] if k in m and m[k]<len(vals) else '' for k in ALIASES}
            if not f['text'] or any(len(a)>2000 for a in f.values()):
                skipped+=1
                issues.append(dict(line=row['line'],reason=row.get('issue') or '朗读文本为空或字段超过 2000 字'))
                continue
            if f['text'] in seen:
                duplicates+=1
                issues.append(dict(line=row['line'],reason='重复文本，已独立保留'))
            if f['external_id'] and f['external_id'] in external:issues.append(dict(line=row['line'],reason='外部编号重复，请按内部指令版本关联示范'))
            external.add(f['external_id'])
            seen.add(f['text'])
            ident=uid()
            count+=1
            c.execute('INSERT INTO items(id,corpus_id,position) VALUES(?,?,?)',(ident,cid,start+count))
            revise(c,ident,ver,1,f,data.token,row['line'],json.dumps(vals,ensure_ascii=False))
        require(count,'没有可导入的有效指令，请检查列映射')
    path.unlink(missing_ok=True)
    return dict(added=count,skipped=skipped,duplicates=duplicates,issues=issues)
