"""Admin-only network management; no provider secrets or invite URLs."""
from typing import Literal
from fastapi import APIRouter,Depends
from pydantic import BaseModel,Field
import datetime,subprocess,sys,json,socket
from . import lan,network_policy as net
from .security import admin,require
router=APIRouter(prefix='/api/networks',dependencies=[Depends(admin)])
class Action(BaseModel):
    confirm:Literal[True]
    action:Literal['restart','dns','stop','repair']
class Selection(BaseModel):
    confirm:Literal[True]
    id:str=Field(min_length=1,max_length=60)
class Profile(Selection):
    name:str=Field(min_length=1,max_length=60)
    network:str=Field(max_length=30)
    port:int=Field(ge=1,le=65535)
    auto_start:bool=False
    auto_dns:bool=False

def run(action):
    require(net.LIVE,'隔离环境不能操作正式监听与 DNS',409)
    try:
        result=subprocess.run([sys.executable,'-I','-B','-X','utf8','scripts/studio.py','network',action,'-NoBrowser','-NoPause'],
          cwd=net.ROOT,creationflags=subprocess.CREATE_NO_WINDOW,encoding='utf8',errors='replace',capture_output=True,timeout=250)
    except subprocess.TimeoutExpired:
        require(False,'服务更新超时，请重新检测后再操作',409)
    lines=result.stdout.strip().splitlines()
    message=lines[-1][:190] if lines else '启动器未返回结果，请查看本机运行日志'
    require(not result.returncode,message,409)
    return dict(message=message)

@router.get('')
def details():
    return net.report()

@router.post('/profile')
def profile(body:Profile):
    try:
        with net.control():
            net.idle()
            net.save_profile(body.model_dump())
    except ValueError as exc:require(False,str(exc),409)
    return dict(message='已保存当前网络授权。若要立即开放，请点更新手机服务。')

@router.post('/revoke')
def revoke(body:Selection):
    try:
        if net.read(lan.STATE,{}).get('network_id')==body.id:run('stop')
        with net.control():
            net.revoke(body.id)
    except ValueError as exc:require(False,str(exc),409)
    return dict(message='已撤销网络授权')


@router.get('/proxy')
def proxy_check():
    import urllib.request
    raw=net.read(lan.CONFIG,{})
    url='https://'+raw.get('hostname','')+':'+str(raw.get('port',8443))+'/api/lan/ping'
    if not raw.get('hostname'):return dict(direct='NOT RUN',system='NOT RUN',message='尚未配置域名')
    def test(proxy):
        opener=urllib.request.build_opener(urllib.request.ProxyHandler() if proxy else urllib.request.ProxyHandler({}),
                                           urllib.request.HTTPSHandler(context=__import__('ssl').create_default_context()))
        try:
            with opener.open(url,timeout=4) as response:
                body=json.loads(response.read(4096))
                return 'PASS' if response.status==200 and body.get('mode')=='participant' else 'FAIL'
        except Exception:return 'FAIL'
    direct=test(False)
    system=test(True)
    msg=('系统代理可能影响此域名访问。请在代理软件中为该域名设置直连。' if direct=='PASS' and system=='FAIL'
         else '本机直连和系统代理路径可访问' if direct==system=='PASS'
         else '本机直连不可用，请先检查域名、证书和手机服务')
    return dict(direct=direct,system=system,message=msg)

@router.post('/apply')
def apply(body:Action):
    return run(body.action)
