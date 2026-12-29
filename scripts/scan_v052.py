"""Self-check QR and LAN traffic. No credentials or third-party scan service."""
from pathlib import Path
import sys,io,json,base64
from urllib.parse import urlsplit
import zxingcpp
from PIL import Image
from playwright.sync_api import sync_playwright
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from backend import lan
out=root/'artifacts/v052'
s=lan.status()
assert s['public_trust'] and s['verified'] and s['dns_match']
url=s['url']
for png in ((root/'artifacts/v051/phone-check.png').read_bytes(),base64.b64decode(s['qr'].split(',')[1])):
    assert zxingcpp.read_barcode(Image.open(io.BytesIO(png))).text==url
assert url==s['origin']+'/check-device' and urlsplit(url).scheme=='https'
external=[];downloads=[];responses=[]
with sync_playwright() as pw:
    b=pw.chromium.launch(channel='chrome',headless=True,args=['--no-proxy-server','--disable-background-networking'])
    p=b.new_page()
    def inspect(route):
        if urlsplit(route.request.url).netloc!=urlsplit(url).netloc:
            external.append(True)
            route.abort()
        else:route.continue_()
    p.route('**/*',inspect)
    p.on('download',lambda _:downloads.append(True))
    p.on('response',lambda res:responses.append(res.status))
    r=p.goto(url,wait_until='networkidle')
    assert p.url==url and r.status==200 and not r.request.redirected_from
    assert not downloads and not external and all(x==200 for x in responses)
    assert p.evaluate('window.isSecureContext')
    sec=r.security_details()
    assert sec['subjectName']==s['hostname']
    report=dict(url=url,ip=s['dns'],issuer=s['issuer'],tls=sec['protocol'],qr='PASS',redirects=0,
                secure=True,external_requests=len(external),downloads=len(downloads),responses=responses,
                phone='NOT RUN',scanner_warning='user reported, root cause unknown')
    print(report)
    (out/'qr-check.json').write_text(json.dumps(report,indent=2))
    b.close()
