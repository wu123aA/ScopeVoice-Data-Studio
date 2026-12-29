"""Verify live HTTPS/QR under the active proxy and in a separate browser context.
Reads only the public self-check; neither accounts nor microphone are needed."""
from playwright.sync_api import sync_playwright
from pathlib import Path
import json,sys,winreg,re
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from backend import lan
out=root/'artifacts/trust'
out.mkdir(exist_ok=True,parents=True)
s=lan.status()
if not s.get('public_trust') or not s.get('verified'):
    sys.exit('请先检查域名解析与公开证书链，当前入口无法验证。')
host=s['hostname']
url=s['url']
modes=[('system',[])]
try:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r'Software\Microsoft\Windows\CurrentVersion\Internet Settings') as key:
        enabled=winreg.QueryValueEx(key,'ProxyEnable')[0]
        endpoint=winreg.QueryValueEx(key,'ProxyServer')[0]
    if enabled and re.fullmatch(r'(?:127\.0\.0\.1|localhost):[0-9]{1,5}',endpoint):
        modes.append(('only_this_host_direct',['--proxy-server=http://'+endpoint,'--proxy-bypass-list='+host]))
except OSError:pass
report={}
with sync_playwright() as p:
    for name,args in modes:
        b=p.chromium.launch(channel='chrome',headless=True,args=['--disable-background-networking',*args])
        try:
            ctx=b.new_context(locale='zh-CN',viewport={'width':390,'height':844},is_mobile=True,has_touch=True)
            page=ctx.new_page()
            page.set_default_timeout(9000)
            response=page.goto(url,wait_until='domcontentloaded',timeout=15000)
            assert response and response.ok and page.url==url
            security=response.security_details()
            page.get_by_text('采集服务可达',exact=False).first.wait_for()
            flags=page.evaluate('''() => ({secure:isSecureContext,media:!!navigator.mediaDevices?.getUserMedia,width:document.documentElement.scrollWidth})''')
            assert flags['secure'] and flags['media'] and flags['width']<=390
            page.screenshot(path=out/('chrome-'+name+'.png'),full_page=True)
            report[name]=dict(status='PASS',browser=b.version,security=security,**flags)
        except Exception as exc:
            reason=re.search(r'net::ERR_[A-Z_]+',str(exc))
            report[name]=dict(status='FAIL',error=reason.group() if reason else type(exc).__name__)
        finally:b.close()
        if report[name]['status']=='PASS':break
print(report)
(out/'chrome-validation.json').write_text(json.dumps(report,indent=2))
if not any(r['status']=='PASS' for r in report.values()):sys.exit(1)
