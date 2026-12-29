"""ScopeVoice ACME: scoped DNS-01, test issuance first, explicit first cutover."""
import sys,os,ssl,time,logging,datetime as dt,ipaddress,socket,subprocess,contextlib,secrets
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.trust_store import (read,save,put,site,token,guard,protect,unprotect,need,Problem,
    HOME,ROOT,LAN,EVENT,RENEW,SETTINGS,TOS,domain)
from backend import lan
import dns.resolver,requests,josepy
from acme import client,messages,challenges,errors
from cryptography import x509
from cryptography.hazmat.primitives import hashes,serialization as ser
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

logging.disable(logging.CRITICAL)
DIRECTORIES={'staging':'https://acme-staging-v02.api.letsencrypt.org/directory',
             'production':'https://acme-v02.api.letsencrypt.org/directory'}
RUN=ROOT/'.venv/Scripts/python.exe'
CANDIDATE=HOME/'candidate.json'
PREVIOUS=HOME/'rollback.json'
ORIGINAL=HOME/'original.json'
PENDING=HOME/'pending-txt.json'
STEP='初始化'
def phase(s):
    global STEP
    STEP=s
    print(s,flush=True)

def notice(path,level,message):
    save(path,dict(status=level,message=message,time=dt.datetime.now().astimezone().isoformat(timespec='seconds')))

def lookup(host,kind):
    try:
        ans=dns.resolver.resolve(host+'.',kind,lifetime=6,search=False)
        if kind=='TXT':return {b''.join(x.strings).decode('ascii') for x in ans if any(x.strings)}
        return {str(x) for x in ans}
    except (dns.resolver.NXDOMAIN,dns.resolver.NoAnswer):return set()
    except Exception:raise Problem('DNS 查询超时或无法确认记录，请检查本机解析器')

def local_address(addr):
    with socket.socket() as s:s.bind((addr,0))

def matches(cfg):
    h=cfg['host']
    try:
        system={v[4][0] for v in socket.getaddrinfo(h,443,type=socket.SOCK_STREAM)}
        return system=={cfg['ip']} and lookup(h,'A')==system and not lookup(h,'AAAA')
    except (socket.gaierror,Problem):return False

def wait_for(fn,seconds=260):
    end=time.monotonic()+seconds
    while True:
        try:
            if fn():return True
        except Problem:pass
        if time.monotonic()>=end:return False
        time.sleep(8)

def update(cfg,*,ip=None,txt=None,clear=False):
    # The DuckDNS protocol requires the secret in a GET query. No redirects, proxy, logging or exception URL.
    need(domain(cfg['host'])==cfg['host'] and cfg==site(),'域名与本机明确授权不符')
    need((ip is not None) != (txt is not None),'一次只允许一种变更')
    params={'domains':cfg['host'].split('.')[0],'token':token(cfg)}
    if ip is not None:
        need(not clear and cfg['ip']==ip,'禁止更新到其他 IP')
        local_address(ip)
        params['ip']=ip
    else:
        need(bool(txt),'禁止写入空验证值')
        params['txt']=txt
        if clear:params['clear']='true'
    try:
        with requests.Session() as session:
            session.trust_env=False
            res=session.get('https://www.duckdns.org/update',params=params,timeout=18,allow_redirects=False)
            ok=res.status_code==200 and res.text.strip()=='OK'
    except Exception:raise Problem('DuckDNS 更新请求失败，请检查直连 HTTPS 和服务状态') from None
    need(ok,'DuckDNS 未确认更新，请核对专用域名及本机凭据')

def check_a(cfg,write=False):
    phase('核对实际网卡和 DNS A/AAAA 记录')
    local_address(cfg['ip'])
    if wait_for(lambda:matches(cfg),16):return
    need(write,'解析与当前局域网 IP 不符，已保留原入口')
    need(not lookup(cfg['host'],'AAAA'),'存在额外 IPv6 记录，请先核对专用域名')
    update(cfg,ip=cfg['ip'])
    need(wait_for(lambda:matches(cfg),360),'A 记录未生效或本网络过滤私网地址。等待缓存到期，检查内网 DNS 及代理')

def clean(cfg):
    if not PENDING.exists():return
    prev=read(PENDING)
    need(prev['host']==cfg['host'],'另一个域名仍有 DNS 验证待清理，请先核对原域名')
    value=prev['value']
    label='_acme-challenge.'+cfg['host']
    seen=lookup(label,'TXT') | lookup(cfg['host'],'TXT')
    need(not seen or seen=={value},'发现不同 TXT，拒绝覆盖。请检查专用域名')
    if seen:
        update(cfg,txt=value,clear=True)
        need(wait_for(lambda:not lookup(label,'TXT') and not lookup(cfg['host'],'TXT')),'TXT 清理尚未确认，请稍后复查')
    elif time.time()-prev['created']<300:
        raise Problem('TXT 暂不可见，已保留恢复标记，请五分钟后重试')
    PENDING.unlink(missing_ok=True)

@contextlib.contextmanager
def dns01(cfg,value):
    host=cfg['host']
    label='_acme-challenge.'+host
    clean(cfg)
    need(not lookup(host,'TXT') and not lookup(label,'TXT'),'非空 TXT，拒绝覆盖。请使用独立的新域名')
    save(PENDING,dict(host=host,value=value,created=time.time()))
    try:
        update(cfg,txt=value)
        need(wait_for(lambda:lookup(label,'TXT')=={value}),'DNS-01 TXT 未传播到验证子域名')
        yield
    finally:clean(cfg)

def secret_key(mode):
    path=HOME/(mode+'.dpapi')
    if path.exists():return ser.load_pem_private_key(unprotect(path.read_bytes(),mode),password=None)
    key=rsa.generate_private_key(65537,3072)
    put(path,protect(private_bytes(key),mode))
    return key

def private_bytes(key):
    return key.private_bytes(ser.Encoding.PEM,ser.PrivateFormat.PKCS8,ser.NoEncryption())

def directory(mode,key):
    net=client.ClientNetwork(key,user_agent='ScopeVoice/0.5.1',timeout=24)
    net.session.trust_env=False
    info=client.ClientV2.get_directory(DIRECTORIES[mode],net)
    need(info.meta.terms_of_service==TOS,'订户协议已更新，请先复核新条款')
    return client.ClientV2(info,net)

def account(mode,cfg):
    need(cfg.get('terms')==TOS,'请先在本机阅读并授权订户协议')
    key=josepy.JWKRSA(key=secret_key(mode))
    ac=directory(mode,key)
    reg=messages.NewRegistration.from_data(terms_of_service_agreed=True)
    try:ac.new_account(reg)
    except errors.ConflictError as e:
        ac.query_registration(messages.RegistrationResource(body=messages.Registration(),uri=e.location))
    return ac,key

def request_cert(mode,cfg):
    phase('申请测试证书' if mode=='staging' else '申请正式证书')
    host=cfg['host']
    ac,key=account(mode,cfg)
    leaf=rsa.generate_private_key(65537,2048)
    csr=(x509.CertificateSigningRequestBuilder().subject_name(x509.Name([]))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]),critical=True)
        .sign(leaf,hashes.SHA256()).public_bytes(ser.Encoding.PEM))
    order=ac.new_order(csr)
    need(len(order.authorizations)==1,'订单验证域名数量不符')
    auth=order.authorizations[0].body
    need(auth.identifier.value==host and not getattr(auth,'wildcard',False),'订单域名不符')
    def finish():
        return ac.poll_and_finalize(order,deadline=dt.datetime.now()+dt.timedelta(seconds=210)).fullchain_pem.encode()
    if auth.status==messages.STATUS_VALID:chain=finish()
    else:
        challenge=next(c for c in auth.challenges if isinstance(c.chall,challenges.DNS01))
        response,value=challenge.response_and_validation(key)
        phase('等待 DNS-01 验证并清理 TXT')
        with dns01(cfg,value):
            ac.answer_challenge(challenge,response)
            chain=finish()
    cert=x509.load_pem_x509_certificate(chain)
    need(cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.DNSName)==[host],'签发 SAN 不匹配')
    need(cert.public_key()==leaf.public_key() and cert.not_valid_before_utc<=dt.datetime.now(dt.timezone.utc)<cert.not_valid_after_utc,'证书密钥或生效时间无效')
    if mode=='staging':
        notice(HOME/'staging.json','PASS','测试环境完成，未部署')
        return
    folder=HOME/('le-'+secrets.token_hex(8))
    folder.mkdir()
    put(folder/'fullchain.pem',chain)
    put(folder/'server.key',private_bytes(leaf))
    current=read(LAN)
    candidate=dict(hostname=host,bind=cfg['ip'],network=current['network'],port=current['port'],
         certificate=str((folder/'fullchain.pem').relative_to(ROOT)),
         private_key=str((folder/'server.key').relative_to(ROOT)),renewal='duckdns')
    if current.get('ip_fallback'):candidate['ip_fallback']=current['ip_fallback']
    precheck(candidate)
    save(CANDIDATE,candidate)
    return candidate

def handshake(cfg,context):
    # Real TLS client/server handshake without opening a new listener.
    srv=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    srv.load_cert_chain(cfg['opts']['ssl_certfile'],cfg['opts']['ssl_keyfile'],password='')
    incoming,outgoing=ssl.MemoryBIO(),ssl.MemoryBIO()
    a,b=ssl.MemoryBIO(),ssl.MemoryBIO()
    customer=context.wrap_bio(incoming,outgoing,server_hostname=lan.urlsplit(cfg['origin']).hostname)
    service=srv.wrap_bio(a,b,server_side=True)
    for _ in range(12):
        try:customer.do_handshake();return
        except ssl.SSLWantReadError:pass
        a.write(outgoing.read())
        try:service.do_handshake()
        except ssl.SSLWantReadError:pass
        incoming.write(b.read())
    raise Problem('TLS 预检未完成')

def precheck(candidate):
    import certifi
    cfg=lan.config(candidate)
    need(not candidate.get('ca'),'正式证书不可指定自建根')
    handshake(cfg,ssl.create_default_context(cafile=certifi.where()))
    handshake(cfg,cfg['context'])

def control(action):
    r=subprocess.run([str(RUN),'-I','-B','-X','utf8','scripts/studio.py',action,'-Lan','-NoBrowser','-NoPause'],
       cwd=ROOT,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=100,creationflags=subprocess.CREATE_NO_WINDOW)
    need(r.returncode==0,'手机服务未正常'+('停止' if action=='stop' else '启动'))

def activate(candidate,restore=False):
    old=read(LAN)
    if restore:
        cfg=lan.config(candidate)
        handshake(cfg,cfg['context'])
    else:
        need(candidate['hostname']==site()['host'] and candidate['bind']==site()['ip'],'候选域名或 IP 已变化')
        precheck(candidate)
    if old==candidate:return
    if not restore and old['hostname']==old['bind'] and old.get('ca'):
        candidate=dict(candidate,ip_fallback=old)
        need(lan.migration_tls(candidate),'旧入口无法保留，请核对原证书和原地址')
    phase('仅重载采集服务，检查证书及后台隔离')
    if not ORIGINAL.exists():save(ORIGINAL,old)
    save(PREVIOUS,old)
    control('stop')
    try:
        save(LAN,candidate)
        control('start')
        lan.probe(lan.config())
        if not restore and old['hostname']==old['bind'] and candidate.get('ip_fallback'):
            lan.probe(lan.config(old))
    except BaseException:
        try:
            control('stop')
            save(LAN,old)
            control('start')
        except BaseException:raise Problem('切换及恢复未完成，请使用 trust-rollback.bat 恢复旧入口') from None
        raise Problem('切换失败，已恢复旧入口') from None

def due(current):
    leaf=x509.load_pem_x509_certificate((ROOT/current['certificate']).read_bytes())
    lifetime=leaf.not_valid_after_utc-leaf.not_valid_before_utc
    return leaf.not_valid_after_utc-dt.datetime.now(dt.timezone.utc)<=min(lifetime/3,dt.timedelta(days=30))

def issue(cfg):
    check_a(cfg,write=True)
    clean(cfg)
    request_cert('staging',cfg)
    need(wait_for(lambda:matches(cfg),180),'解析仍未一致，取消正式签发')
    request_cert('production',cfg)
    print('正式证书已完成本机预检。确认所有旧入口草稿已同步，再双击 trust-deploy.bat。')

def main(action):
    if action=='probe':
        for mode in DIRECTORIES:
            ac=directory(mode,josepy.JWKRSA(key=rsa.generate_private_key(65537,2048)))
            print(mode,ac.directory['newOrder'].startswith('https://'),ac.directory.meta.terms_of_service)
        return
    with guard():
        if action=='rollback':
            need(ORIGINAL.exists(),'未发生切换，无需回退')
            need(input('确认已同步当前域名所有手机草稿并回到初始入口，输入 YES：')=='YES','取消回退')
            activate(read(ORIGINAL),restore=True)
            notice(EVENT,'PASS','已恢复原采集入口')
            return
        need(SETTINGS.exists(),'尚未设置专用域名，请先运行 duckdns-setup.bat')
        cfg=site()
        if action=='issue':
            issue(cfg)
            notice(EVENT,'PASS','测试及正式签发完成，待切换')
        elif action=='deploy':
            need(CANDIDATE.exists(),'尚无正式候选证书')
            check_a(cfg)
            need(input('先同步旧浏览器草稿。旧 IP 可临时补传，无法跨来源共享草稿。切换并启用自动续期请输入 YES：')=='YES','未切换')
            activate(read(CANDIDATE))
            notice(EVENT,'PASS','正式证书已部署，自动续期已启用')
        elif action=='renew':
            current=read(LAN)
            need(current.get('renewal')=='duckdns' and current['hostname']==cfg['host'],'当前入口未授权自动续期')
            check_a(cfg)
            if not due(current):
                notice(EVENT,'PASS','每日检查通过，尚未进入续期窗口')
                return
            clean(cfg)
            if CANDIDATE.exists() and read(CANDIDATE)!=current and read(CANDIDATE)['hostname']==cfg['host'] and not due(read(CANDIDATE)):
                new=read(CANDIDATE)
            else:new=request_cert('production',cfg)
            if lan.STATE.exists():activate(new)
            else:
                # Revalidate cached files before switching a stopped listener.
                need(new['hostname']==cfg['host'] and new['bind']==cfg['ip'],'候选域名或 IP 已变化')
                precheck(new)
                save(PREVIOUS,current)
                save(LAN,new)
            notice(RENEW,'PASS','续期已完成')
            notice(EVENT,'PASS','正式证书已续期')
        elif action=='dns':
            check_a(cfg)
            print('当前域名解析与网卡一致。')
        else:raise Problem('不支持的操作')

if __name__=='__main__':
    action=sys.argv[1] if len(sys.argv)==2 else 'dns'
    try:main(action)
    except (Exception,KeyboardInterrupt) as exc:
        # Never display provider exception strings, query parameters or raw ACME replies.
        text=str(exc) if isinstance(exc,Problem) else STEP+'失败，检查 DNS、时间、网络和服务可用性'
        if action in ('issue','renew','deploy','rollback'):
            notice(EVENT,'FAIL',text)
            if action=='renew':notice(RENEW,'FAIL',text)
        print(text)
        sys.exit(1)
