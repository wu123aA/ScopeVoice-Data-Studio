"""Authorized DuckDNS update. Runs only in the existing private ACME environment."""
from pathlib import Path
import sys,socket,logging,contextlib,time,json,ssl,http.client
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import dns.resolver,dns.message,dns.flags,dns.query,dns.rdatatype,dns.rcode
import requests
from backend import lan,network_policy as net
from scripts.trust_store import guard,need,Problem,site,domain,token,save,read,SETTINGS,LAN,HOME
from scripts.trust_manager import precheck
logging.disable(logging.CRITICAL)

def authority(host,ip):
    servers=dns.resolver.resolve('duckdns.org.','NS',lifetime=4)
    observed=[]
    for record in list(servers):
        try:
            addr=str(dns.resolver.resolve(str(record.target),'A',lifetime=3)[0])
            answers=[]
            for kind in ('A','AAAA'):
                q=dns.message.make_query(host+'.',kind)
                q.flags &= ~dns.flags.RD
                r=dns.query.udp(q,addr,timeout=2)
                if r.flags & dns.flags.TC:r=dns.query.tcp(q,addr,timeout=2)
                if not r.flags & dns.flags.AA or r.rcode()!=dns.rcode.NOERROR:break
                answers.append({str(v) for row in r.answer if row.name==q.question[0].name and row.rdtype==q.question[0].rdtype for v in row})
            if len(answers)==2:
                need(not answers[1],'权威 DNS 存在 AAAA 记录，请先人工核对')
                observed.append(answers[0])
        except (OSError,dns.exception.DNSException):continue
    if not observed:return None
    if all(x=={ip} for x in observed):return True
    if all(x!={ip} for x in observed):return False
    return None

def publish(cfg,ip):
    need(cfg==site() and domain(cfg['host'])==cfg['host'],'专用域名授权不符')
    with socket.socket() as sock:sock.bind((ip,0))
    with requests.Session() as session:
        session.trust_env=False
        result=session.get('https://www.duckdns.org/update',params=dict(domains=cfg['host'].split('.')[0],
             token=token(cfg),ip=ip),timeout=15,allow_redirects=False)
        need(result.status_code==200 and result.text.strip()=='OK','DuckDNS 未确认，未切换本地配置')

def preflight_port(cfg,target):
    ip,port=target['bind'],int(target['port'])
    current=net.read(lan.STATE,{})
    if current.get('bind')==ip and current.get('port')==port:
        context=ssl.create_default_context()
        with socket.create_connection((ip,port),timeout=3) as raw:
            with context.wrap_socket(raw,server_hostname=target['hostname']) as tls:
                c=http.client.HTTPConnection(target['hostname'],port,timeout=3)
                c.sock=tls
                c.request('GET','/api/lan/ping')
                r=c.getresponse()
                need(r.status==200 and json.loads(r.read()).get('mode')=='participant','端口已有其他服务')
    else:
        with socket.socket() as s:
            s.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
            try:s.bind((ip,port))
            except OSError:raise Problem('目标 IP 或端口不可用，未更新 DNS')

def switch(mode,expected,confirm_ip):
    need(net.LIVE and mode in ('automatic','manual','explicit'),'需使用正式授权的本机环境')
    previous=read(LAN)
    cfg=site()
    host=previous['hostname']
    need(host==cfg['host'] and previous.get('renewal')=='duckdns','未使用本机授权的 DuckDNS 域名')
    a,p=net.selected(mode=='automatic')
    ip=a['ip']
    need(a['id']==expected and ip==confirm_ip,'网卡变化，取消更新')
    target=net.candidate(previous,a,p)
    diag=lan.diagnostics(target)
    need(diag['valid'] and diag['match'],'当前证书无效或与域名不一致，未更新')
    net.idle()
    preflight_port(cfg,target)
    time.sleep(3)
    check_a,check_p=net.selected(mode=='automatic')
    need(check_a['id']==a['id'] and check_a['ip']==ip and check_p['network']==p['network'],'网络尚未稳定，未更新 DNS')
    if not diag['dns_match']:
        need(mode=='explicit' or p['auto_dns'],'未授权自动更新 DuckDNS，请在运行状态核实新地址')
        need(not any(':' in v for v in diag['dns']),'存在额外的 IPv6 地址，请先人工核对')
        # Avoid another provider update if only the local resolver is stale.
        actual=authority(host,ip)
        need(actual is not None,'权威 DNS 尚未一致或不可达，等待后重试')
        if actual is False:publish(cfg,ip)
    # A successful provider response alone is insufficient. The system resolver
    # (including rebind protection / proxy) must independently return this IP.
    for attempt in range(4):
        try:
            if authority(host,ip) and lan.resolve(host)=={ip}:break
        except (OSError,dns.exception.DNSException):pass
        if attempt<3:time.sleep(3)
    else:raise Problem('权威 DNS 或本机解析未同步，A 记录可能已更新，等待缓存后重试。未切换本机配置。')
    net.require_binding(target)
    net.idle()
    precheck(target)
    # Preserve the original DPAPI entropy without re-encrypting or exposing the token.
    updated=dict(cfg,ip=ip,token_ip=cfg.get('token_ip',cfg['ip']))
    save(HOME/'network-rollback.json',dict(site=cfg,lan=previous))
    try:
        save(SETTINGS,updated)
        save(LAN,target)
        need(site()==updated,'配置更新检查失败')
    except BaseException:
        save(SETTINGS,cfg)
        save(LAN,previous)
        raise
    print('权威与本机 DNS、证书链、域名和网卡均已核实。手机 DNS 仍需手机打开自检页。')

if __name__=='__main__':
    try:
        with guard():switch(*sys.argv[1:])
    except (Exception,KeyboardInterrupt) as e:
        print(str(e) if isinstance(e,Problem) else 'DNS 或证书核验失败，请检查直连网络及授权。域名可能已更新，未切换新监听。')
        sys.exit(1)
