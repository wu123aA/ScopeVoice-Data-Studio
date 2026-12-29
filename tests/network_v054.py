"""Use only temporary stores. No physical interfaces, no DNS requests, no production workers."""
from test_api import ROOT,TEST_DATA,HEADERS,ok,TestClient
import socket,contextlib,sys,time,json,os
from types import SimpleNamespace
import pytest

def card(**kw):
    return dict(name='WLAN',ip='10.89.2.5',prefix=16,gateway='10.89.0.1',gateway_mac='02-03-04-05-06-07',
      guid='aaa',metric=40,physical=True,online=True,category='Public',profile='lab',dns=['192.168.2.1'],
      model='WiFi adapter')|kw

def body(x):
    return dict(id=x['id'],network=x['network'],name='Lab',port=8443,auto_start=True,auto_dns=False,confirm=True)

def test_policy(admin,application,monkeypatch):
    from backend import network_policy as n
    assert not n.LIVE and n.PROFILES.is_relative_to(TEST_DATA)
    cards=n.describe([card(physical=False,model='VMware',metric=1,guid='bbb'),card(model='Clash VPN',metric=0,guid='ccc'),card()])
    monkeypatch.setattr(n,'inventory',lambda:cards)
    monkeypatch.setattr(n.lan,'resolve',lambda h:{'10.89.2.5'})
    with TestClient(application,headers=HEADERS) as c:
        assert c.get('/api/networks').status_code==401
    def report():return ok(admin.get('/api/networks'))
    assert not report()['authorized'] and cards[0]['model']=='WiFi adapter' and not any(a['eligible'] for a in cards[1:])
    profile=body(cards[0])
    assert admin.post('/api/networks/profile',json=profile|dict(network='172.16.0.0/12')).status_code==409
    assert admin.post('/api/networks/profile',json=profile|dict(confirm=False)).status_code==422
    ok(admin.post('/api/networks/profile',json=profile))
    assert report()['authorized']
    assert admin.post('/api/networks/apply',json=dict(action='dns',confirm=True)).status_code==409
    switched=n.describe([card(ip='10.89.2.9')])
    a,p=n.choose(switched)
    assert p and n.candidate(dict(network='10.89.0.0/16',bind='10.89.2.5',port=8443,ip_fallback={}),a,p)['bind']==a['ip']
    for change in [dict(category='Private'),dict(guid='xxx'),dict(gateway_mac='01-02-03-04-05-06'),dict(profile='guest'),
       dict(gateway='10.89.2.1'),dict(ip='172.28.2.5',gateway='172.28.0.1')]:
        assert n.choose(n.describe([card(**change)]))[1] is None
    n.lan.heartbeat()
    with pytest.raises(ValueError):n.idle()
    mark=n.lan.STATE.with_name('recording.heartbeat')
    os.utime(mark,(1,1))
    ok(admin.post('/api/networks/revoke',json=dict(id=profile['id'],confirm=True)))
    assert not report()['authorized']

def test_dns_conditions(application,monkeypatch):
    from backend import network_policy as n
    a=n.describe([card()])[0]
    raw=dict(hostname='test.invalid',renewal='duckdns',bind='10.89.2.4',network=a['network'],port=8443)
    monkeypatch.setattr(n.lan,'diagnostics',lambda target:dict(dns_match=False))
    with pytest.raises(ValueError,match='未授权自动更新'):n.migrate(raw,a,body(a),'automatic')
    with pytest.raises(ValueError,match='隔离环境'):n.migrate(raw,a,body(a),'explicit')

def test_inplace_recovery(application,monkeypatch):
    from scripts import studio as s
    assert not s.net.LIVE
    key='c'*64
    root=TEST_DATA/'network-rollback'
    monkeypatch.setattr(s,'LOGS',root)
    f=root/'releases'/key/'VERSION'
    f.parent.mkdir(parents=True)
    f.write_text('previous')
    active=dict(release=key,origin='https://invalid.test',bind='192.168.1.3')
    monkeypatch.setattr(s,'instance',lambda:active or None)
    monkeypatch.setattr(s,'stop',active.clear)
    monkeypatch.setattr(s,'bundle',lambda phone:'d'*64)
    monkeypatch.setattr(s,'config',lambda phone,port:({'host':'192.168.1.3'},'https://invalid.test'))
    monkeypatch.setattr(s.net,'frontend_ready',lambda phone:None)
    def launch(args):
        if args.release!=key:raise RuntimeError('fixture error')
        active.update(release=key)
    monkeypatch.setattr(s,'launch',launch)
    with pytest.raises(RuntimeError,match='上一次可用程序构建'):s.sync(True)
    assert active==dict(release=key)

def test_meta(application):
    from backend import network_policy as n
    folder=TEST_DATA/'meta'
    (folder/'assets').mkdir(parents=True)
    (folder/'index.html').write_text('<meta name="scopevoice-version" content="0.5.4"><script src="/assets/active-hash.js"></script>')
    with pytest.raises(ValueError):n.build(folder)
    (folder/'assets/active-hash.js').write_text('ok')
    assert n.build(folder)=='0.5.4'

def test_release_data(application):
    import subprocess
    code="""
from scripts import studio
from pathlib import Path
import os
assert not studio.net.LIVE
assert studio.LOGS.parent==Path.cwd()/'artifacts/api-tests'
key=studio.bundle(False)
path=studio.LOGS/'releases'/key
(path/'VERSION').write_text('test-previous')
assert studio.mount_release(key)=='test-previous'
from backend import db,main
assert main.VERSION=='test-previous'
assert db.DATA==studio.LOGS
assert db.ROOT==Path.cwd()
assert db.DIST==path/'frontend/dist'
assert db.DB==studio.LOGS/'studio.sqlite3'
assert db.DB.exists()
assert main.health()['version']=='test-previous'
"""
    subprocess.run([sys.executable,'-B','-X','utf8','-c',code],cwd=ROOT,check=True,timeout=30)
