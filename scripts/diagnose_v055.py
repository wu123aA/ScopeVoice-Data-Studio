"""Read-only connectivity checks. Do not print or persist invitation tokens."""
from pathlib import Path
import os,sys,json,ssl,socket,http.client,urllib.request,urllib.error,sqlite3,io,base64
import zxingcpp
from PIL import Image
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend import lan
root=Path.cwd();port=8443
settings=json.loads(lan.CONFIG.read_text('utf-8-sig'))
host=settings['hostname']
def attempt(fn):
 try:return fn()
 except Exception as e:return type(e).__name__+': '+str(e)[:80]
def ip_conn():
 with socket.create_connection((settings['bind'],port),timeout=4) as s:
  with ssl.create_default_context().wrap_socket(s,server_hostname=host) as tls:
   c=http.client.HTTPConnection(host,port,timeout=4);c.sock=tls;c.request('GET','/api/lan/ping',headers={'Host':host+':8443'})
   r=c.getresponse();v=r.read();return {'status':r.status,'payload':json.loads(v)}
def direct_ip():
 c=http.client.HTTPSConnection(settings['bind'],port,context=ssl.create_default_context(),timeout=4)
 try:c.request('GET','/api/lan/ping');r=c.getresponse();return r.status
 finally:c.close()
def urllib_check(proxy):
 handler=urllib.request.ProxyHandler() if proxy else urllib.request.ProxyHandler({})
 op=urllib.request.build_opener(handler,urllib.request.HTTPSHandler(context=ssl.create_default_context()))
 with op.open('https://'+host+':8443/api/lan/ping',timeout=6) as r:return {'status':r.status,'payload':json.loads(r.read())}
def task_qr():
 from backend.db import db
 with db() as c:
  row=c.execute("SELECT token FROM campaigns WHERE status='open' AND id NOT IN (SELECT campaign_id FROM trash_state WHERE stage='trash') LIMIT 1").fetchone()
  if not row:return 'NO OPEN TASK'
  uri='/c/'+row[0];cfg=lan.config()
  lan.probe(cfg)
  share=lan.sharing(cfg,uri)
  png=base64.b64decode(share['qr'].split(',')[1])
  assert zxingcpp.read_barcode(Image.open(io.BytesIO(png))).text==share['url']
  return {'decoded_matches':True,'domain_matches':share['url'].startswith(cfg['origin']+'/c/'),'task_path':'redacted'}
values={'ip_with_hostname_sni':attempt(ip_conn),'ip_as_hostname_certificate':attempt(direct_ip),
        'system_proxy':attempt(lambda:urllib_check(True)),'direct':attempt(lambda:urllib_check(False)),
        'task_qr':attempt(task_qr),'proxy_setting_present':bool(urllib.request.getproxies())}
(root/'artifacts/v055/real-initial.json').write_text(json.dumps(values,ensure_ascii=False,indent=2),encoding='utf8')
print(json.dumps(values,ensure_ascii=False))
