import asyncio, os, shutil, time, tempfile, logging
from contextlib import asynccontextmanager
from urllib.parse import urlsplit
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from . import lan,examples,trash,batches,network_policy
VERSION=network_policy.version()
PARTICIPANT=os.getenv('SCOPEVOICE_PARTICIPANT_ONLY')=='1'
from .db import initialize, DATA, DIST, db
from .security import admin, auth, ORIGIN
from .corpus import router as corpus
from .campaigns import router as campaigns
from .audio import router as audio
from .datasets import router as datasets
from .reviews import router as reviews

@asynccontextmanager
async def lifespan(app):
    if PARTICIPANT:
        tempfile.tempdir=str(DATA/'temporary')
        yield
        return
    initialize()
    tempfile.tempdir=str(DATA/'temporary')
    for f in (DATA/'previews').glob('*.json'):
        if f.stat().st_mtime<time.time()-3600:
            f.unlink(missing_ok=True)
    stop=threading.Event()
    with db(True) as c:c.execute("UPDATE demos SET status='failed' WHERE status='queued' AND source NOT LIKE 'Zira%' AND source NOT LIKE 'Batch%'")
    threading.Thread(target=batches.worker,args=(stop,),daemon=True).start()
    threading.Thread(target=examples.worker,args=(stop,),daemon=True).start()
    if DATA==lan.ROOT/'data' and ORIGIN=='http://127.0.0.1:8768':
        threading.Thread(target=lan.schedule,args=(stop,),daemon=True).start()
        from . import network_monitor
        threading.Thread(target=network_monitor.run,args=(stop,),daemon=True).start()
    try:yield
    finally:stop.set()

legacy=os.getenv("SCOPEVOICE_IP_FALLBACK","") if PARTICIPANT else ""
lan_net=lan.ipaddress.ip_network(os.environ['SCOPEVOICE_LAN_NETWORK']) if PARTICIPANT else None
app=FastAPI(title='ScopeVoice',lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None)
if PARTICIPANT:
    # Select explicit participant routes only, even before the HTTP allowlist.
    for router in (campaigns,audio,examples.router):
        for route in router.routes:
            if route.path.startswith('/api/c/{token}'):
                app.router.routes.append(route)
else:
    from . import networks,lexicon
    for route in (auth,corpus,campaigns,audio,datasets,reviews,examples.router,trash.router,batches.router,networks.router,lexicon.router):
        app.include_router(route)

@app.exception_handler(RequestValidationError)
async def invalid(request,exc):
    field=' / '.join(str(v) for v in exc.errors()[0]['loc'][1:])
    return JSONResponse({'detail':'请检查必填内容、长度或格式 '+field},422)

@app.middleware('http')
async def guard(req:Request,call_next):
    old=legacy and req.headers.get('host')==urlsplit(legacy).netloc
    if PARTICIPANT and not lan.permitted(req,legacy if old else ORIGIN,lan_net):
        return JSONResponse({'detail':'仅限采集入口'},403)
    if old and req.scope['path'].endswith('/join'):
        return JSONResponse({'detail':'旧入口仅供同步已有任务，请使用新域名领取。'},409)
    allowed={'localhost','127.0.0.1','::1','testserver'}
    if ORIGIN:
        allowed.add(urlsplit(ORIGIN).hostname)
    if legacy:allowed.add(urlsplit(legacy).hostname)
    if req.url.hostname not in allowed:
        return JSONResponse({'detail':'未授权访问地址'},403)
    if req.method not in ('GET','HEAD','OPTIONS'):
        if req.headers.get('x-scopevoice')!='1' or req.headers.get('origin',str(req.base_url).rstrip('/'))!=str(req.base_url).rstrip('/'):
            return JSONResponse({'detail':'请从本平台页面操作'},403)
        length=req.headers.get('content-length','')
        if not length.isdigit() or int(length)>34*1024*1024:
            return JSONResponse({'detail':'请求体过大或长度未知'},413)
    ticket=None
    if req.method=='POST' and req.url.path.startswith('/api/c/') and req.url.path.endswith('/upload'):
        ticket=await asyncio.to_thread(trash.admit,req.url.path.split('/')[3])
        if ticket is False:return JSONResponse({'detail':trash.CLOSED,'code':'CAMPAIGN_CLOSED'},410)
    try:response=await call_next(req)
    finally:
        if ticket:await asyncio.shield(asyncio.to_thread(trash.finish,ticket))
    response.headers.update({
        'X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer',
        'Permissions-Policy':'microphone=(self), camera=(), geolocation=()',
        'Content-Security-Policy':"default-src 'self'; base-uri 'none'; object-src 'none'; frame-ancestors 'none'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; media-src 'self' blob:; worker-src 'self' blob:",
        'Cache-Control':'public, max-age=3600' if req.url.path.startswith('/assets/') else 'private, no-store'
    })
    if req.url.path.startswith('/assets/capture-worker-'):
        response.headers['Service-Worker-Allowed']='/c/'
    return response

@app.get('/api/health')
def health():
    with db() as c:
        c.execute('SELECT 1').fetchone()
    return {'ok':True,'service':'scopevoice','version':VERSION}

@app.get('/api/overview')
def overview(_=Depends(admin)):
    with db() as c:
        counts={k:c.execute(f'SELECT count(*) FROM {k}').fetchone()[0]
                for k in ['corpora','items','campaigns','participants','recordings']}
        counts['campaigns']=c.execute("SELECT count(*) FROM campaigns WHERE id NOT IN (SELECT campaign_id FROM trash_state WHERE stage='trash')").fetchone()[0]
        counts.update(dict(c.execute("""SELECT count(*) FILTER(WHERE r.audio_status='pending' and r.is_current) pending,
            count(*) FILTER(WHERE r.id=r.approved_recording_id) approved,
            count(distinct r.item_id) FILTER(WHERE r.id=r.approved_recording_id) covered,
            coalesce(sum(h.duration) FILTER(WHERE r.id=r.approved_recording_id),0) approved_seconds
            FROM active_recordings r JOIN audio_assets h ON h.id=r.standard_asset_id""").fetchone()))
        size=c.execute('SELECT coalesce(sum(size),0) FROM audio_assets').fetchone()[0]
    return dict(counts=counts,status=dict(database=True,version=VERSION,ffmpeg=bool(shutil.which('ffmpeg')),
                ffprobe=bool(shutil.which('ffprobe')),disk_free=shutil.disk_usage(DATA).free,audio_bytes=size))

@app.get('/')
def home():
    return RedirectResponse('/admin')

@app.get('/check-device')
@app.get('/admin')
@app.get('/c/{token}')
def spa():
    return FileResponse(DIST/'index.html',media_type='text/html')

@app.get('/voice.svg')
def logo():
    return FileResponse(DIST/'voice.svg',media_type='image/svg+xml')

app.mount('/assets',StaticFiles(directory=DIST/'assets',check_dir=False))


from pydantic import BaseModel,Field
from .security import require
from typing import Literal
import threading,json

@app.get('/api/lan/ping')
def ping():
    return dict(mode='participant' if PARTICIPANT else 'local',version=VERSION)

@app.post('/api/c/{token}/heartbeat')
def heartbeat(token:str,req:Request):
    from .campaigns import task,session
    with db() as c:
        t=task(c,token)
        require(t['status']=='open' and session(c,req,t),'任务未开放或未领取',403)
    if PARTICIPANT:lan.heartbeat()
    return {'ok':True}

@app.get('/api/lan')
def lan_state(_=Depends(admin)):
    return lan.status()

class Share(BaseModel):
    path:str=Field(max_length=1024)

@app.post('/api/lan/share')
def share(body:Share,_=Depends(admin)):
    cfg=lan.status()
    require(cfg['verified'],cfg['message'],409)
    if body.path.startswith('/c/'):
        with db() as c:
            require(c.execute("SELECT 1 FROM campaigns WHERE token=? AND status='open'",(urlsplit(body.path).path[3:],)).fetchone(),'任务已关闭或邀请已失效',410)
    try:return lan.sharing(cfg,body.path)
    except ValueError: require(False,'请核对参与者链接',400)

class Evidence(BaseModel):
    browser:Literal['Android Chrome','Android 微信','iPhone Safari','iPhone 微信']
    stage:Literal['connected','recorded']
    device:str=Field(min_length=1,max_length=60)
    recording_id:str=Field('',max_length=80)

evidence_lock=threading.Lock()
@app.post('/api/lan/confirm')
def confirm(body:Evidence,_=Depends(admin)):
    cfg=lan.config()
    lan.probe(cfg)
    require(body.device.strip(),'请填设备型号与系统版本')
    if body.stage=='recorded':
        with db() as c:
            require(c.execute("""SELECT r.id FROM active_recordings r JOIN annotations n ON r.id=n.recording_id
              WHERE r.id=? AND r.withdrawn_at IS NULL AND r.raw_asset_id IS NOT NULL AND r.standard_asset_id IS NOT NULL""",
              (body.recording_id,)).fetchone(),'找不到具有原音、WAV 及标注记录的有效录音')
    path=lan.STATE.with_name('phone-evidence.json')
    with evidence_lock:
        events=json.loads(path.read_text('utf8')) if path.is_file() else []
        events.append(dict(browser=body.browser,stage=body.stage,device=body.device.strip(),time=lan.dt.datetime.now().astimezone().isoformat(timespec='seconds'),
             version=VERSION,bind=cfg['opts']['host'],origin=cfg['origin'],fingerprint=cfg['fingerprint']))
        tmp=path.with_suffix('.tmp')
        tmp.write_text(json.dumps(events,ensure_ascii=False),encoding='utf8')
        tmp.replace(path)
    return lan.status()

if PARTICIPANT:
    allowed={'/check-device','/c/{token}','/api/lan/ping','/voice.svg','/assets'}
    app.router.routes[:]=[r for r in app.router.routes if r.path in allowed or r.path.startswith('/api/c/{token}')]
    if not ORIGIN.startswith('https://') or DIST.name!='dist-lan' or not any(r.path.endswith('/upload') for r in app.router.routes):
        raise RuntimeError('手机服务启动条件不完整，拒绝监听')
