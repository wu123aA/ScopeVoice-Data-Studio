"""Exercise the participant app and configured certificate on loopback, without DNS changes."""
import sys,os,socket,subprocess,json,ssl,time,http.client,shutil
from test_api import ROOT,TEST_DATA,publish,ok
from operations_v053 import action,OUT
def test_lan_origin(admin):
    from backend import lan
    shutil.copytree(ROOT/'frontend/dist-055-lan',TEST_DATA/'dist-lan')
    settings=json.loads(lan.CONFIG.read_text('utf-8-sig'))
    host=settings['hostname']
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        port=sock.getsockname()[1]
    origin=f'https://{host}:{port}'
    code="""
import sys,json,os
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
from backend import db,lan
db.DIST=db.DATA/'dist-lan'
from backend import main
import uvicorn
assert main.PARTICIPANT and db.DATA.parent==Path.cwd()/'artifacts/api-tests'
cfg=json.loads(lan.CONFIG.read_text('utf-8-sig'))
uvicorn.run(main.app,host='127.0.0.1',port=int(sys.argv[1]),access_log=False,log_level='error',proxy_headers=False,
    ssl_certfile=str(db.ROOT/cfg['certificate']),ssl_keyfile=str(db.ROOT/cfg['private_key']))
"""
    env=dict(os.environ,SCOPEVOICE_PUBLIC_ORIGIN=origin,SCOPEVOICE_PARTICIPANT_ONLY='1',SCOPEVOICE_LAN_NETWORK='127.0.0.0/8')
    with subprocess.Popen([sys.executable,'-B','-I','-X','utf8','-c',code,str(port)],cwd=ROOT,env=env,creationflags=subprocess.CREATE_NO_WINDOW) as p:
        try:
            context=ssl.create_default_context()
            def get(path,method='GET'):
                with socket.create_connection(('127.0.0.1',port),timeout=4) as s:
                    with context.wrap_socket(s,server_hostname=host) as tls:
                        conn=http.client.HTTPConnection(host,port)
                        conn.sock=tls
                        conn.request(method,path,headers={'Origin':origin,'X-ScopeVoice':'1'})
                        r=conn.getresponse()
                        return r.status,r.read()
            for i in range(100):
                if p.poll() is not None:raise RuntimeError('手机测试服务启动失败 '+str(p.returncode))
                try:
                    status,document=get('/check-device')
                    assert status==200 and b'content="0.5.5"' in document
                    break
                except ConnectionRefusedError:time.sleep(.1)
            else:raise TimeoutError()
            assert all(get(path)[0]==403 for path in ['/api/trash','/api/voice/batches','/admin','/api/auth/status'])
            cid,link=publish(admin)
            assert get(link)[0]==200
            action(admin,'trash',[cid])
            assert get(link)[0]==410
            status,body=get(link+'/upload','POST')
            assert status==410 and json.loads(body)['code']=='CAMPAIGN_CLOSED'
            action(admin,'restore',[cid])
            assert get(link)[0]==410
            (OUT/'tls-loopback.json').write_text(json.dumps(dict(version='0.5.5',system_trust=True,hostname=host,bind='127.0.0.1',phone=False,blocked_management=4,revoked=410,upload=410)))
        finally:
            p.terminate()
            p.wait(6)
