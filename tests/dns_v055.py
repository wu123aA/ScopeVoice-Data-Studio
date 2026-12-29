"""Simulated DNS recovery. All writes and DNS operations are mocked."""
import sys,json,types
from pathlib import Path
import pytest
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'.venv-acme/Lib/site-packages'))
@pytest.fixture(autouse=True)
def load_dns_module(monkeypatch):
    monkeypatch.setitem(sys.modules,'win32crypt',types.ModuleType('win32crypt'))
    global d
    from scripts import network_dns as module
    d=module
old=dict(hostname='scopevoice-test.duckdns.org',bind='10.89.2.4',port=8443,network='10.89.0.0/16',renewal='duckdns')
site=dict(host='scopevoice-test.duckdns.org',ip='10.89.2.4')
a=dict(id='abc',ip='10.89.2.5')
p=dict(network='10.89.0.0/16',port=8443,auto_start=True,auto_dns=True)
def fixture(monkeypatch,dns_match=False):
    monkeypatch.setattr(d.net,'LIVE',True)
    current={'site':site.copy(),'lan':old.copy(),'published':[],'saved':[]}
    monkeypatch.setattr(d,'read',lambda path:current['lan'])
    monkeypatch.setattr(d,'site',lambda:current['site'])
    monkeypatch.setattr(d,'domain',lambda h:h)
    monkeypatch.setattr(d.net,'selected',lambda *args:(a,p))
    monkeypatch.setattr(d.net,'candidate',lambda raw,a,p:dict(raw,bind=a['ip']))
    monkeypatch.setattr(d.lan,'diagnostics',lambda t:dict(valid=True,match=True,dns_match=dns_match,dns=['10.89.2.4']))
    monkeypatch.setattr(d.net,'idle',lambda:None)
    monkeypatch.setattr(d.net,'require_binding',lambda t:None)
    monkeypatch.setattr(d,'preflight_port',lambda *x:None)
    monkeypatch.setattr(d,'precheck',lambda t:None)
    monkeypatch.setattr(d.time,'sleep',lambda n:None)
    monkeypatch.setattr(d,'publish',lambda cfg,ip:current['published'].append(ip))
    monkeypatch.setattr(d.lan,'resolve',lambda host:{'10.89.2.5'})
    def save(path,value):
        current['saved'].append(value)
        if path==d.SETTINGS:current['site']=value
        if path==d.LAN:current['lan']=value
    monkeypatch.setattr(d,'save',save)
    return current

def test_success_update(monkeypatch):
    state=fixture(monkeypatch)
    calls=[]
    def authoritative(*args):
        calls.append(1)
        return len(calls)>1
    monkeypatch.setattr(d,'authority',authoritative)
    d.switch('automatic','abc','10.89.2.5')
    assert state['published']==['10.89.2.5']
    assert state['lan']['bind']=='10.89.2.5'

def test_identical_no_update(monkeypatch):
    state=fixture(monkeypatch,True)
    monkeypatch.setattr(d,'authority',lambda *x:True)
    d.switch('automatic','abc','10.89.2.5')
    assert not state['published']

def test_cache_stale_no_repeat(monkeypatch):
    state=fixture(monkeypatch)
    monkeypatch.setattr(d,'authority',lambda *x:True)
    monkeypatch.setattr(d.lan,'resolve',lambda host:{'10.89.2.4'})
    with pytest.raises(d.Problem,match='DNS'):
        d.switch('automatic','abc','10.89.2.5')
    assert not state['published'] and not state['saved']

def test_network_changed(monkeypatch):
    state=fixture(monkeypatch)
    monkeypatch.setattr(d.net,'selected',lambda *args:(a|{'ip':'10.89.2.6'},p))
    with pytest.raises(d.Problem):d.switch('automatic','abc','10.89.2.5')
    assert not state['published']

def test_permission_and_cert_and_port(monkeypatch):
    state=fixture(monkeypatch)
    monkeypatch.setattr(d.net,'selected',lambda *args:(a,p|{'auto_dns':False}))
    with pytest.raises(d.Problem,match='未授权'):d.switch('automatic','abc','10.89.2.5')
    assert not state['published']
    monkeypatch.setattr(d.net,'selected',lambda *args:(a,p))
    monkeypatch.setattr(d.lan,'diagnostics',lambda t:dict(valid=False,match=True,dns_match=False,dns=[]))
    with pytest.raises(d.Problem,match='证书'):d.switch('automatic','abc','10.89.2.5')
    monkeypatch.setattr(d.lan,'diagnostics',lambda t:dict(valid=True,match=True,dns_match=False,dns=[]))
    monkeypatch.setattr(d,'preflight_port',lambda *args:(_ for _ in ()).throw(d.Problem('端口不可用')))
    with pytest.raises(d.Problem,match='端口'):d.switch('automatic','abc','10.89.2.5')
    assert not state['published']

def test_authority_unknown_no_update(monkeypatch):
    state=fixture(monkeypatch)
    monkeypatch.setattr(d,'authority',lambda *x:None)
    with pytest.raises(d.Problem,match='权威 DNS'):
        d.switch('automatic','abc','10.89.2.5')
    assert not state['published'] and not state['saved']


def test_authoritative_consensus(monkeypatch):
    import dns.rrset,dns.message,dns.flags
    from types import SimpleNamespace
    monkeypatch.setattr(d.dns.resolver,'resolve',lambda host,kind,lifetime: (
        [SimpleNamespace(target='ns1.'),SimpleNamespace(target='ns2.')] if kind=='NS' else
        ['192.0.2.1' if host=='ns1.' else '192.0.2.2']))
    answers={'192.0.2.1':'10.89.2.4','192.0.2.2':'10.89.2.5'}
    def response(q,addr,timeout):
        r=d.dns.message.make_response(q)
        r.flags|=dns.flags.AA
        if q.question[0].rdtype==d.dns.rdatatype.A:
            r.answer.append(dns.rrset.from_text(q.question[0].name,60,'IN','A',answers[addr]))
        return r
    monkeypatch.setattr(d.dns.query,'udp',response)
    assert d.authority('scopevoice-test.duckdns.org','10.89.2.5') is None
    answers['192.0.2.1']='10.89.2.5'
    assert d.authority('scopevoice-test.duckdns.org','10.89.2.5') is True
    answers['192.0.2.2']='10.89.2.4'
    answers['192.0.2.1']='10.89.2.4'
    assert d.authority('scopevoice-test.duckdns.org','10.89.2.5') is False


def test_actual_port_conflict_only_loopback(monkeypatch):
    import socket
    monkeypatch.setattr(d.net,'read',lambda *args:{})
    with socket.socket() as occupied:
        occupied.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        occupied.bind(('127.0.0.1',0))
        occupied.listen(1)
        port=occupied.getsockname()[1]
        with pytest.raises(d.Problem,match='端口不可用'):
            d.preflight_port({},dict(bind='127.0.0.1',port=port,hostname='test.invalid'))
