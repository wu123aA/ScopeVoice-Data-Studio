"""HTTPS participant boundary and authenticated loopback diagnostics."""
import base64,contextlib,datetime as dt,hashlib,http.client,io,ipaddress,json,os,re,socket,ssl,time
from pathlib import Path
from urllib.parse import urlsplit

ROOT=Path(__file__).resolve().parents[1]
CONFIG=ROOT/'scripts/lan.json'
STATE=ROOT/'logs/lan-instance.json'
if os.getenv('SCOPEVOICE_DATA_DIR') and Path(os.environ['SCOPEVOICE_DATA_DIR']).resolve()!=ROOT/'data':
    STATE=Path(os.environ['SCOPEVOICE_DATA_DIR'])/'lan-instance.json'
TOKEN=r'[a-zA-Z0-9_-]{16,96}'
GET=re.compile(r'/(?:check-device|voice\.svg|api/lan/ping|assets/[\w.-]+\.(?:css|js|svg|woff2)|c/'+TOKEN+r'|api/c/'+TOKEN+r'(?:/demo/[a-f0-9]{32}|/audio/[a-zA-Z0-9_-]{8,80}/(?:standard|raw))?)')
POST=re.compile('/api/c/'+TOKEN+'/(?:heartbeat|heard/[a-f0-9]{32}|join|skip|release|reclaim|upload|transfer|resume)')

def heartbeat():
    STATE.with_name('recording.heartbeat').touch()

def permitted(req,origin,network):
    if req.scope['scheme']!='https' or req.headers.getlist('host')!=[urlsplit(origin).netloc]:return False
    if not req.client or ipaddress.ip_address(req.client.host) not in network:return False
    if any(k=='forwarded' or k.startswith('x-forwarded-') for k in req.headers):return False
    path=req.scope['path']
    if req.scope['raw_path']!=path.encode() or '..' in path:return False
    if req.method in ('GET','HEAD'):return bool(GET.fullmatch(path))
    return req.method=='POST' and req.headers.getlist('origin')==[origin] and bool(POST.fullmatch(path))

def config(settings=None):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    cfg=settings if settings is not None else json.loads(CONFIG.read_text('utf-8-sig'))
    host=cfg['hostname']
    ip=ipaddress.IPv4Address(cfg['bind'])
    net=ipaddress.IPv4Network(cfg['network'])
    if ip not in net or not any(net.subnet_of(ipaddress.ip_network(n)) for n in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16')):
        raise ValueError('请检查私网监听 IP 与 network 实际前缀')
    if not re.fullmatch('[a-zA-Z0-9.-]+',host) or resolve(host)!={str(ip)}:
        raise ValueError('域名没有唯一解析到选定的局域网地址')
    port=int(cfg['port'])
    if not 1<=port<=65535 or port==8768:raise ValueError('请指定独立 HTTPS 端口')
    try:
        with socket.socket() as s:s.bind((str(ip),0))
    except OSError:raise ValueError('当前网卡已没有配置的 IP。先同步旧地址草稿，再核对 DHCP、证书和二维码')
    cert=(ROOT/cfg['certificate']).resolve(strict=True)
    key=(ROOT/cfg['private_key']).resolve(strict=True)
    if key.is_relative_to(ROOT/'frontend'):raise ValueError('禁止把私钥放进前端目录')
    server=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(cert,key,password='')
    leaf=x509.load_pem_x509_certificate(cert.read_bytes())
    san=leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    if not (ip in san.get_values_for_type(x509.IPAddress) if host==str(ip) else host in san.get_values_for_type(x509.DNSName)):
        raise ValueError('SAN 与网址不匹配，停止分享旧链接')
    now=dt.datetime.now(dt.timezone.utc)
    if not leaf.not_valid_before_utc<=now<leaf.not_valid_after_utc:raise ValueError('证书已过期或尚未生效，请核对时钟及证书')
    ca=ROOT/cfg['ca'] if cfg.get('ca') else None
    context=ssl.create_default_context(cafile=str(ca) if ca else None)
    context.hostname_checks_common_name=False
    origin='https://'+host+(':'+str(port) if port!=443 else '')
    return dict(origin=origin,network=net,context=context,expires=leaf.not_valid_after_utc.isoformat(),
        fingerprint=leaf.fingerprint(hashes.SHA256()).hex(),opts=dict(host=str(ip),port=port,ssl_certfile=str(cert),ssl_keyfile=str(key)))

def probe(cfg):
    u=urlsplit(cfg['origin'])
    with contextlib.closing(http.client.HTTPSConnection(u.hostname,u.port,timeout=2,context=cfg['context'])) as conn:
        conn.connect()
        if hashlib.sha256(conn.sock.getpeercert(binary_form=True)).hexdigest()!=cfg['fingerprint']:
            raise ValueError('证书已变化，请重启 LAN 并重新验证')
        ver=""
        for path,expected in [('/api/lan/ping',200),('/check-device',200),('/admin',403),('/api/auth/status',403)]:
            conn.request('GET',path)
            r=conn.getresponse()
            body=r.read(16384)
            if path=='/api/lan/ping':ver=json.loads(body).get('version','旧版')
            if r.status!=expected or (path=='/api/lan/ping' and json.loads(body).get('mode')!='participant') or (path=='/check-device' and b'id="app"' not in body):
                raise ValueError(f'采集页或管理隔离检查失败 {path} HTTP {r.status}')
    return {'ok':True,'version':ver,'service':'scopevoice'}

def qr(url):
    import qrcode,zxingcpp
    from PIL import Image
    buf=io.BytesIO()
    qrcode.make(url,box_size=8,border=4).save(buf,format='PNG')
    buf.seek(0)
    result=zxingcpp.read_barcode(Image.open(buf))
    if not result or result.text!=url:raise ValueError('二维码回读失败')
    return buf.getvalue()

def sharing(cfg,path):
    if not re.fullmatch('/c/'+TOKEN+r'(?:\?[^#\s]*)?(?:#[^\s]*)?',path) and path!='/check-device':
        raise ValueError('无效的手机路径')
    url=cfg['origin']+path
    return {'url':url,'qr':'data:image/png;base64,'+base64.b64encode(qr(url)).decode()}


def resolve(host):
    return {x[4][0] for x in socket.getaddrinfo(host,None,type=socket.SOCK_STREAM)}

def diagnostics(raw):
    from cryptography import x509
    from cryptography.x509.oid import NameOID
    ip,host=raw['bind'],raw['hostname']
    info=dict(ip=ip,hostname=host,private_ca=bool(raw.get('ca')),automatic=raw.get('renewal')=='duckdns',
              dns_match=False,dns=[],literal=ip==host,issuer='',days=None,match=False,public_trust=False)
    try:
        info['dns']=sorted(resolve(host))
        info['dns_match']=info['dns']==[ip]
    except OSError:pass
    try:
        leaf=x509.load_pem_x509_certificate((ROOT/raw['certificate']).read_bytes())
        now=dt.datetime.now(dt.timezone.utc)
        san=leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        info.update(issuer=' · '.join(x.value for k in (NameOID.ORGANIZATION_NAME,NameOID.COMMON_NAME) for x in leaf.issuer.get_attributes_for_oid(k)),
            expires=leaf.not_valid_after_utc.isoformat(),days=(leaf.not_valid_after_utc-now).days,
            valid=leaf.not_valid_before_utc<=now<leaf.not_valid_after_utc,
            match=(ipaddress.ip_address(ip) in san.get_values_for_type(x509.IPAddress) if ip==host else host in san.get_values_for_type(x509.DNSName)))
    except (ValueError,OSError,x509.ExtensionNotFound):pass
    return info

def migration_tls(raw):
    """Keep the original IP origin usable only to finish existing browser queues."""
    legacy=raw.get('ip_fallback')
    if not legacy or raw['hostname']==raw['bind']:return None
    if any(raw[k]!=legacy.get(k) for k in ('bind','network','port')) or legacy.get('hostname')!=raw['bind'] or not legacy.get('ca'):
        raise ValueError('旧入口与局域网配置不符')
    try:
        old=config(legacy)
    except (OSError,ValueError):
        # An expired legacy certificate must never take the new service down.
        return None
    previous=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    previous.load_cert_chain(old['opts']['ssl_certfile'],old['opts']['ssl_keyfile'],password='')
    def factory(settings,default):
        public=default()
        def select(sock,name,context):
            if name is None or name==raw['bind']:
                sock.context=previous
        public.sni_callback=select
        return public
    return old['origin'],factory

def schedule(stop):
    # The local server alone owns the daily check. No system task or persistent service.
    import subprocess
    while not stop.wait(15):
        delay=3600
        try:
            raw=json.loads(CONFIG.read_text('utf-8-sig'))
            if raw.get('renewal')=='duckdns':
                report=STATE.with_name('certificate-check.json')
                if not report.exists() or time.time()-report.stat().st_mtime>=86400 or json.loads(report.read_text('utf8')).get('host')!=raw['hostname']:
                    proc=subprocess.run([str(ROOT/'.venv-acme/Scripts/python.exe'),'-I','-B','-X','utf8','scripts/trust_manager.py','renew'],
                        cwd=ROOT,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                        creationflags=subprocess.CREATE_NO_WINDOW)
                    if proc.returncode==0:
                        report.write_text(json.dumps({'host':raw['hostname']}),encoding='utf8')
                    else:delay=6*3600
        except Exception:
            try:
                STATE.with_name('certificate-event.json').write_text(json.dumps(dict(status='FAIL',message='自动检查失败，请检查证书工具和配置',time=dt.datetime.now().astimezone().isoformat(timespec='seconds'))),encoding='utf8')
            except OSError:pass
        if stop.wait(delay):return

def status():
    data=dict(running=False,verified=False,origin='',message='在运行状态授权当前网络并启动手机服务',events=[])
    for name,file in [('last','certificate-event.json'),('renewal','certificate-renewal.json')]:
        path=STATE.with_name(file)
        try:
            value=json.loads(path.read_text('utf8'))
            data[name]={k:str(value[k])[:150] for k in ('time','status','message')}
        except (OSError,ValueError,KeyError,TypeError):pass
    if not CONFIG.is_file():return data
    try:
        raw=json.loads(CONFIG.read_text('utf-8-sig'))
        data.update(diagnostics(raw))
        if not STATE.is_file():
            from . import network_policy as net
            data['message']=net.report()['message']
            return data
        state=json.loads(STATE.read_text('utf8'))
        if not data['dns_match']:raise ValueError('域名未唯一解析到局域网 IP，已暂停分享。检查 DNS、代理或 IPv6 记录')
        cfg=config(raw)
        if cfg['origin']!=state['origin']:raise ValueError('当前配置已改变，请重启 LAN 并刷新二维码')
        with socket.create_connection((cfg['opts']['host'],cfg['opts']['port']),timeout=1):data['running']=True
        from . import network_policy as net
        result=probe(cfg)
        if result['version']!=net.version():raise ValueError("手机后端版本不一致，请在运行状态安全更新")
        try:
            import certifi
            public=ssl.create_default_context(cafile=certifi.where())
            with socket.create_connection((raw['bind'],int(raw['port'])),timeout=3) as s:
                with public.wrap_socket(s,server_hostname=raw['hostname']) as tls:
                    data['public_trust']=hashlib.sha256(tls.getpeercert(binary_form=True)).hexdigest()==cfg['fingerprint']
        except (ImportError,OSError):pass
        proof=STATE.with_name('phone-evidence.json')
        events=json.loads(proof.read_text('utf8')) if proof.is_file() else []
        data.update(verified=True,origin=cfg['origin'],expires=cfg['expires'],message='本机已验证证书、页面及管理隔离',
                    events=[e for e in events if e['fingerprint']==cfg['fingerprint'] and e['origin']==cfg['origin'] and e.get('version')==result['version'] and e.get('bind')==cfg['opts']['host']],**sharing(cfg,'/check-device'))
    except Exception as exc:
        if isinstance(exc,ConnectionRefusedError):message='手机 HTTPS 服务未启动或端口拒绝连接'
        elif isinstance(exc,(TimeoutError,socket.timeout)):message='手机 HTTPS 连接超时，请检查网络和防火墙'
        elif isinstance(exc,ssl.SSLCertVerificationError):message='HTTPS 证书信任或域名校验失败'
        elif isinstance(exc,ValueError):message=str(exc)[:160]
        else:message='手机服务状态检查失败，请查看运行状态'
        data.update(verified=False,origin='',message=message)
    return data
