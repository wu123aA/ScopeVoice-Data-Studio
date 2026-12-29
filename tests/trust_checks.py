"""Run using the isolated ACME environment. No DNS writes, real tokens, service control or live database."""
from pathlib import Path
import sys,secrets,datetime as dt
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts import trust_manager as m
from scripts import trust_store as store
from scripts.issue_lab import issue

@pytest.fixture
def env(tmp_path,monkeypatch):
    for field in ('LAN','CANDIDATE','PENDING','ORIGINAL','PREVIOUS','RENEW','EVENT','SETTINGS'):
        monkeypatch.setattr(m,field,tmp_path/field)
    cfg=dict(ip='192.168.20.5',host='test-only.duckdns.org',provider='duckdns',terms=m.TOS)
    monkeypatch.setattr(m,'site',lambda:cfg)
    monkeypatch.setattr(m,'HOME',tmp_path)
    monkeypatch.setattr(m,'local_address',lambda ip:None)
    monkeypatch.setattr(m.requests.Session,'get',lambda *a,**k:pytest.fail('network call'))
    monkeypatch.setattr(m,'control',lambda *_:pytest.fail('real process control'))
    monkeypatch.setattr(m,'lookup',lambda *a:pytest.fail('live DNS'))
    m.save(m.LAN,dict(hostname='old',bind=cfg['ip']))
    return cfg

def test_windows_dpapi():
    x=secrets.token_bytes(36)
    enc=store.protect(x,'one')
    assert x not in enc and store.unprotect(enc,'one')==x
    with pytest.raises(Exception):store.unprotect(enc,'different')

def test_scope(env,monkeypatch):
    for bad in ['a,other.duckdns.org','test.duckdns.org.attacker.tld','a.b.duckdns.org','http://test.duckdns.org','foo.duckdns.org?ip=']:
        with pytest.raises(m.Problem):store.domain(bad)
    monkeypatch.setattr(m,'token',lambda cfg:secrets.token_hex(16))
    with pytest.raises(m.Problem):m.update(dict(env,host='other.duckdns.org'),ip=env['ip'])
    with pytest.raises(m.Problem):m.update(env,ip='192.168.20.11')
    with pytest.raises(m.Problem):m.update(env,ip=env['ip'],txt='x')

def test_no_credential_in_error(env,monkeypatch):
    secret=secrets.token_hex(16)
    monkeypatch.setattr(m,'token',lambda cfg:secret)
    def failure(self,url,**kwargs):
        assert url.startswith('https://') and not self.trust_env and not kwargs['allow_redirects']
        raise ValueError(secret)
    monkeypatch.setattr(m.requests.Session,'get',failure)
    with pytest.raises(m.Problem) as r:m.update(env,ip=env['ip'])
    assert secret not in str(r.value) and r.value.__suppress_context__

def test_txt_cleanup_and_collision(env,monkeypatch):
    txt=set()
    monkeypatch.setattr(m,'lookup',lambda host,k:txt.copy())
    def update(cfg,txt=None,clear=False):
        if clear:records.clear()
        else:records.add(txt)
    records=txt
    monkeypatch.setattr(m,'update',update)
    with pytest.raises(ValueError):
        with m.dns01(env,'challenge'):
            assert txt=={'challenge'}
            raise ValueError('simulated validation error')
    assert not txt and not m.PENDING.exists()
    txt.add('existing')
    with pytest.raises(m.Problem):
        with m.dns01(env,'challenge'):pass
    assert txt=={'existing'}

def test_staging_mandatory(env,monkeypatch):
    calls=[]
    monkeypatch.setattr(m,'check_a',lambda *a,**kw:None)
    monkeypatch.setattr(m,'matches',lambda x:True)
    def fail(mode,cfg):calls.append(mode);raise RuntimeError
    monkeypatch.setattr(m,'request_cert',fail)
    with pytest.raises(RuntimeError):m.issue(env)
    assert calls==['staging']
    calls.clear()
    monkeypatch.setattr(m,'request_cert',lambda mode,cfg:calls.append(mode))
    m.issue(env)
    assert calls==['staging','production']

def test_recovery(env,monkeypatch):
    original=m.read(m.LAN)
    new=dict(original,hostname=env['host'])
    calls=[]
    def fake(op):
        calls.append(op)
        if op=='start' and len(calls)==2:raise m.Problem('simulated')
    monkeypatch.setattr(m,'precheck',lambda cfg:None)
    monkeypatch.setattr(m,'control',fake)
    with pytest.raises(m.Problem,match='已恢复'):m.activate(new)
    assert calls==['stop','start','stop','start']
    assert m.read(m.LAN)==original==m.read(m.ORIGINAL)==m.read(m.PREVIOUS)

def test_due_and_untrusted(env,tmp_path):
    folder=tmp_path/'tls'
    issue(folder,env['ip'],days=90)
    assert not m.due(dict(certificate=str(folder/'server.pem')))
    assert not list(folder.glob('*root*key*'))
    cfg=dict(opts=dict(ssl_certfile=str(folder/'server.pem'),ssl_keyfile=str(folder/'server.key')),origin='https://'+env['ip'])
    m.handshake(cfg,m.ssl.create_default_context(cafile=str(folder/'root.pem')))
    with pytest.raises(m.ssl.SSLCertVerificationError):m.handshake(cfg,m.ssl.create_default_context())

@pytest.fixture
def renewal(env,tmp_path,monkeypatch):
    import contextlib
    monkeypatch.setattr(m,'guard',contextlib.nullcontext)
    monkeypatch.setattr(m.lan,'STATE',tmp_path/'state')
    monkeypatch.setattr(m,'check_a',lambda cfg:None)
    monkeypatch.setattr(m,'due',lambda x:x['certificate']=='old')
    m.save(m.SETTINGS,env)
    old=dict(hostname=env['host'],bind=env['ip'],renewal='duckdns',certificate='old',ip_fallback={'hostname':env['ip']})
    new=dict(old,certificate='new')
    m.save(m.LAN,old)
    monkeypatch.setattr(m,'request_cert',lambda mode,cfg: new if mode=='production' else pytest.fail(mode))
    return old,new

def test_due_no_listener(renewal,monkeypatch):
    old,new=renewal
    probes=[]
    monkeypatch.setattr(m,'precheck',lambda item:probes.append(item))
    m.main('renew')
    assert m.read(m.LAN)==new and m.read(m.PREVIOUS)==old
    assert probes==[new] and m.read(m.RENEW)['status']=='PASS'
    assert not m.lan.STATE.exists()
    m.main('renew')
    assert probes==[new] and m.read(m.PREVIOUS)==old

def test_due_corrupt_cached_candidate(renewal,monkeypatch):
    old,new=renewal
    m.save(m.CANDIDATE,new)
    def invalid(candidate):raise m.Problem('invalid chain')
    monkeypatch.setattr(m,'precheck',invalid)
    with pytest.raises(m.Problem,match='invalid chain'):m.main('renew')
    assert m.read(m.LAN)==old and not m.RENEW.exists()

def test_due_listener(renewal,monkeypatch):
    old,new=renewal
    m.lan.STATE.touch()
    calls=[]
    monkeypatch.setattr(m,'precheck',lambda cfg:calls.append('verify'))
    monkeypatch.setattr(m,'control',calls.append)
    monkeypatch.setattr(m.lan,'config',lambda cfg=None:cfg or m.read(m.LAN))
    monkeypatch.setattr(m.lan,'probe',lambda cfg:calls.append('probe'))
    m.main('renew')
    assert calls==['verify','stop','start','probe']
    assert m.read(m.LAN)==new and m.read(m.PREVIOUS)==old
    assert new['ip_fallback']==old['ip_fallback']

def test_renewal_dns_failure(renewal,monkeypatch):
    def blocked(cfg):raise m.Problem('DNS mismatch')
    monkeypatch.setattr(m,'check_a',blocked)
    with pytest.raises(m.Problem,match='DNS mismatch'):m.main('renew')
    assert m.read(m.LAN)==renewal[0] and not m.PREVIOUS.exists()

