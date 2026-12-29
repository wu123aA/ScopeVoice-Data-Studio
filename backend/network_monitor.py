"""Supervise authorized participant service while the local administrator is running."""
from pathlib import Path
import datetime,json,subprocess,threading,time,os
from . import network_policy as net,lan

def state(kind,message,previous=None):
    old=net.read(net.DIR/'network-monitor.json',{})
    v=dict(status=kind,message=str(message)[:220],checked_at=datetime.datetime.now().astimezone().isoformat(timespec='seconds'),
           last_success=old.get('last_success',''),last_failure=old.get('last_failure',''))
    if kind=='PASS':v['last_success']=v['checked_at']
    if kind=='FAIL':v['last_failure']=v['checked_at']+' '+v['message']
    net.atomic(net.DIR/'network-monitor.json',v)
    return v

def observe():
    if net.read(net.DIR/'network-manual-stop.json',{}).get('paused'):
        return dict(allowed=False,reason='手机服务已由管理员停止')
    a,p=net.choose(net.inventory())
    if not p:return dict(allowed=False,reason='当前网络未授权，仅本机管理可用')
    if not p.get('auto_start'):return dict(allowed=False,reason='当前网络未启用自动启动')
    raw=net.read(lan.CONFIG,{})
    if not raw:return dict(allowed=False,reason='尚未设置 HTTPS 证书')
    target=net.candidate(raw,a,p)
    try:dns=sorted(lan.resolve(raw['hostname']))
    except OSError:dns=[]
    running=net.read(lan.STATE,{})
    good=False
    if (running.get('bind'),running.get('port'))==(a['ip'],int(p['port'])) and dns==[a['ip']]:
        try:good=bool(lan.status().get('verified'))
        except Exception:pass
    reason=('' if good else
            '局域网地址已变化' if raw.get('bind')!=a['ip'] else
            '域名尚未解析到当前地址' if dns!=[a['ip']] else
            '手机 HTTPS 服务未启动或健康检查失败')
    return dict(allowed=True,id=a['id'],ip=a['ip'],network=p['network'],port=p['port'],
                auto_dns=bool(p.get('auto_dns')),healthy=good,reason=reason)

def stable(a,b):
    return bool(a.get('allowed') and b.get('allowed') and
                all(a.get(k)==b.get(k) for k in ('id','ip','network','port','auto_dns')))

def run(stop):
    delay=0
    next_retry=0.
    failures=0
    while not stop.wait(delay):
        delay=30
        try:
            first=observe()
            if not first.get('allowed'):
                state('WAIT',first['reason']);continue
            if first['healthy']:
                failures=0;next_retry=0.
                state('PASS','授权网络、域名和手机 HTTPS 已验证');continue
            if not first['auto_dns'] and ('地址' in first['reason'] or '域名' in first['reason']):
                state('WAIT','IP 或域名变化，自动 DNS 更新未启用');continue
            if time.monotonic()<next_retry:
                state('WAIT','上次修复失败，等待重试');continue
            state('WAIT',first['reason']+'，等待网络稳定')
            if stop.wait(5):return
            second=observe()
            if not stable(first,second):
                state('WAIT','网络仍在变化，等待下一次检测');continue
            if second['healthy']:
                state('PASS','网络已自动恢复');continue
            net.idle()
            proc=subprocess.run([str(net.ROOT/'.venv/Scripts/python.exe'),'-I','-B','-X','utf8',
               'scripts/studio.py','network','auto','-NoBrowser','-NoPause'],cwd=net.ROOT,
               stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=230,
               creationflags=subprocess.CREATE_NO_WINDOW,encoding='utf8',errors='replace')
            if proc.returncode:raise ValueError((proc.stdout.strip().splitlines() or ['自动修复失败'])[-1][:180])
            state('PASS','手机服务已自动恢复')
            failures=0;next_retry=0.
        except Exception as exc:
            state('FAIL',str(exc) if isinstance(exc,ValueError) else '网络检查或恢复失败')
            # Bounded backoff; a new healthy observation resets it.
            failures=min(failures+1,4)
            next_retry=time.monotonic()+min(30*(2**(failures-1)),240)
