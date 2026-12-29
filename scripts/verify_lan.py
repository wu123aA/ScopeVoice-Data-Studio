"""Read-only self check. No invitation, admin login, microphone, or unverified TLS."""
import sys,hashlib,json,ssl,socket,http.client,datetime
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from backend import lan

def check():
    result=lan.status()
    assert result['verified'],result['message']
    cfg=lan.config()
    ip,port=cfg['opts']['host'],cfg['opts']['port']
    host=lan.urlsplit(cfg['origin']).hostname
    def get(path,headers=None,expected=200):
        conn=http.client.HTTPSConnection(host,port,timeout=4,context=cfg['context'])
        try:
            conn.request('GET',path,headers=headers or {})
            response=conn.getresponse()
            assert response.status==expected,(path,response.status)
            return response.read()
        finally:conn.close()
    unauthorized=['/admin','/api/auth/status','/api/auth/setup','/api/auth/login','/api/campaigns',
        '/api/overview','/api/recordings','/api/datasets','/api/lan','/logs/server.log','/scripts/lan.json',
        '/data/studio.sqlite3','/docs','/openapi.json','/redoc','/']
    for path in unauthorized:get(path,expected=403)
    get('/check-device',{'Host':'localhost'},403)
    get('/check-device',{'X-Forwarded-Host':'localhost'},403)
    dist=root/'frontend/dist-lan'
    assert get('/check-device')==(dist/'index.html').read_bytes()
    assert get('/voice.svg')==(dist/'voice.svg').read_bytes()
    assets=list((dist/'assets').iterdir())
    assert assets and not any('admin' in f.name.lower() for f in assets)
    for f in assets:assert f.read_bytes()==get('/assets/'+f.name)
    local=http.client.HTTPConnection('127.0.0.1',8768,timeout=4)
    for path in ['/admin','/check-device','/api/health']:
        local.request('GET',path)
        resp=local.getresponse()
        assert resp.status==200
        content=resp.read()
    assert json.loads(content)['version']==(root/'VERSION').read_text('utf-8-sig').strip()
    local.close()
    import zxingcpp
    from PIL import Image
    out=root/'artifacts/v051'
    with Image.open(out/'phone-check.png') as img:assert zxingcpp.read_barcode(img).text==result['url']
    with socket.create_connection((ip,port),timeout=3) as sock:
        try:cfg['context'].wrap_socket(sock,server_hostname='wrong.invalid')
        except ssl.SSLCertVerificationError:pass
        else:raise AssertionError('Expected hostname rejection')
    printout=dict(time=datetime.datetime.now().astimezone().isoformat(),verified=result['verified'],url=result['url'],
        expires=result['expires'],client='PC + explicit CA file' if result.get('private_ca') else 'PC + system trust',public_trust=result['public_trust'],qr='decoded',management_denied=len(unauthorized),
        host_and_proxy_denied=True,wrong_name_rejected=True,local_admin=True,static_files=len(assets),phone='see manual acceptance record')
    (out/'local-https.json').write_text(json.dumps(printout,indent=2))
    print(printout)
if __name__=='__main__':check()
