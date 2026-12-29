"""No real network, DNS writes, real data or listening ports."""
import time,threading
from types import SimpleNamespace
from test_api import TEST_DATA,HEADERS,ok
from network_v054 import card,body
import pytest

def test_identity_dhcp_unauthorized(application,monkeypatch):
    from backend import network_policy as n
    a=n.describe([card()])[0]
    book=dict(selected=a['id'],profiles=[body(a)|dict(auto_dns=True)])
    changed=n.describe([card(ip='10.89.99.42')])[0]
    assert changed['id']==a['id'] and n.choose([changed],book)[1]
    for fields in (dict(guid='other'),dict(gateway='10.89.0.2'),
                   dict(gateway_mac='01-02-03-04-05-06'),dict(profile='guest'),
                   dict(category='Private'),dict(ip='172.28.1.1',gateway='172.28.0.1')):
        assert not n.choose(n.describe([card(**fields)]),book)[1]

def test_supervisor_conditions(application,monkeypatch):
    from backend import network_policy as n,network_monitor as m
    a=n.describe([card()])[0];p=body(a)|dict(auto_dns=True)
    monkeypatch.setattr(n,'inventory',lambda:[a])
    monkeypatch.setattr(n,'choose',lambda cards:(a,p))
    monkeypatch.setattr(n,'read',lambda path,default=None:({'hostname':'test.invalid','bind':'10.89.2.4','port':8443,'network':'10.89.0.0/16'} if path==m.lan.CONFIG else {}))
    monkeypatch.setattr(m.lan,'resolve',lambda _: {'10.89.2.4'})
    result=m.observe()
    assert result['allowed'] and not result['healthy'] and result['reason']=='局域网地址已变化'
    changed=result|{'ip':'10.89.3.9'}
    assert m.stable(result,result) and not m.stable(result,changed)
    monkeypatch.setattr(n,'choose',lambda cards:(a,None))
    assert not m.observe()['allowed']
    monkeypatch.setattr(n,'choose',lambda cards:(a,p|{'auto_start':False}))
    assert '未启用' in m.observe()['reason']

def test_retry_and_debounce(application,monkeypatch):
    from backend import network_monitor as m
    healthy=dict(allowed=True,id='a',ip='10.89.2.6',network='10.89.0.0/16',port=8443,auto_dns=True,healthy=False,reason='局域网地址已变化')
    monkeypatch.setattr(m,'observe',lambda:healthy)
    events=[];calls=[]
    monkeypatch.setattr(m,'state',lambda kind,message:events.append((kind,message)))
    monkeypatch.setattr(m.net,'idle',lambda:None)
    monkeypatch.setattr(m.subprocess,'run',lambda *a,**k:(calls.append(a) or SimpleNamespace(returncode=1,stdout='DNS 查询暂时失败')))
    class Stop:
        def __init__(self):self.calls=0
        def wait(self,n):
            self.calls+=1
            return self.calls>=5
    m.run(Stop())
    assert len(calls)==1 and any(s=='FAIL' for s,_ in events)
    assert any('等待重试' in s for _,s in events)
    events.clear();calls.clear()
    sequence=iter([healthy,healthy|{'ip':'10.89.2.7'}])
    monkeypatch.setattr(m,'observe',lambda:next(sequence))
    class Once:
        def __init__(self):self.n=0
        def wait(self,n):self.n+=1;return self.n>=3
    m.run(Once())
    assert not calls and any('网络仍在变化' in x for _,x in events)

def test_busy_and_manual(application,monkeypatch,admin):
    from backend import network_monitor as m,networks
    a=dict(allowed=True,id='a',ip='10.89.2.6',network='10.89.0.0/16',port=8443,auto_dns=True,healthy=False,reason='手机 HTTPS 服务未启动或健康检查失败')
    monkeypatch.setattr(m,'observe',lambda:a)
    events=[];calls=[]
    monkeypatch.setattr(m,'state',lambda k,v:events.append((k,v)))
    monkeypatch.setattr(m.net,'idle',lambda:(_ for _ in ()).throw(ValueError('正在录音')))
    monkeypatch.setattr(m.subprocess,'run',lambda *a,**k:calls.append(1))
    class Once:
        def __init__(self):self.n=0
        def wait(self,n):self.n+=1;return self.n>=3
    m.run(Once())
    assert not calls and ('FAIL','正在录音') in events
    assert admin.post('/api/networks/apply',json=dict(action='repair',confirm=True)).status_code==409

def test_unavailable_reason(application,monkeypatch):
    from backend import lan,network_policy
    monkeypatch.setattr(lan,'STATE',TEST_DATA/'missing-state')
    monkeypatch.setattr(lan,'diagnostics',lambda _: {})
    monkeypatch.setattr(network_policy,'report',lambda:dict(message='网络已授权，手机服务尚未启动'))
    assert lan.status()['message']=='网络已授权，手机服务尚未启动'

def test_manual_stop_blocks_supervisor(application,monkeypatch):
    from backend import network_monitor as m
    monkeypatch.setattr(m.net,'read',lambda path,default=None:{'paused':True})
    monkeypatch.setattr(m.net,'inventory',lambda:(_ for _ in ()).throw(AssertionError('should not start')))
    assert m.observe()==dict(allowed=False,reason='手机服务已由管理员停止')

def test_unauthorized_never_repairs(application,monkeypatch):
    from backend import network_monitor as m
    monkeypatch.setattr(m,'observe',lambda:dict(allowed=False,reason='当前网络未授权'))
    events=[];calls=[]
    monkeypatch.setattr(m,'state',lambda k,v:events.append((k,v)))
    monkeypatch.setattr(m.subprocess,'run',lambda *a,**kw:calls.append(1))
    class Stop:
        def __init__(self):self.n=0
        def wait(self,n):self.n+=1;return self.n>=2
    m.run(Stop())
    assert events==[('WAIT','当前网络未授权')] and not calls
