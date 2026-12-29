"""Extra startup guard checks. No listener, trust store or actual LAN config is changed."""
import datetime,json,os,socket
from pathlib import Path
import pytest
from test_api import TEST_DATA,ROOT

def test_config_mismatch_and_expiry(application,monkeypatch):
    from backend import lan
    from scripts.issue_lab import issue
    from tempfile import TemporaryDirectory
    with TemporaryDirectory(dir=TEST_DATA) as tmp:
        p=Path(tmp)
        file=p/'fake.json'
        monkeypatch.setattr(lan,'CONFIG',file)
        address='192.168.31.51'
        def test_config(folder,ip=address,network='192.168.31.0/24'):
            file.write_text(json.dumps(dict(bind=ip,network=network,hostname=ip,port=8443,certificate=str(folder/'server.pem'),private_key=str(folder/'server.key'),ca=str(folder/'root.pem'))))
            return lan.config()
        # Ignore interface ownership only in this fixture. The actual launcher checks OS bind.
        monkeypatch.setattr(socket.socket,'bind',lambda self,addr:None)
        issue(p/'first',address)
        assert test_config(p/'first')['origin']=='https://192.168.31.51:8443'
        with pytest.raises(ValueError,match='SAN'):test_config(p/'first','192.168.31.52')
        with pytest.raises(ValueError,match='私网'):test_config(p/'first','0.0.0.0','0.0.0.0/0')
        issue(p/'expired',address,days=0)
        with pytest.raises(ValueError,match='过期'):test_config(p/'expired')
        with pytest.raises(ValueError):lan.sharing({'origin':'https://192.168.31.51:8443'},'/admin')
        with pytest.raises(ValueError):lan.sharing({'origin':'https://192.168.31.51:8443'},'//localhost:8768/c/123456789abcdefgh')

def test_no_phone_assertions_on_local_requests(admin,application):
    from backend import lan
    from test_api import ok,TestClient,HEADERS
    assert lan.STATE.is_relative_to(TEST_DATA)
    s=ok(admin.get('/api/lan'))
    assert not s['events'] and not s['verified'] and not s['origin']
    with TestClient(application,headers=HEADERS) as guest:
        assert guest.get('/api/lan').status_code==401
        assert guest.post('/api/lan/confirm',json={'stage':'connected','browser':'Android Chrome','device':'mock'}).status_code==401
    assert admin.post('/api/lan/share',json={'path':'/check-device'}).status_code==409
