"""Windows-only local setup. All secrets remain outside the SPA, arguments and logs."""
from pathlib import Path
import getpass,os,sys,subprocess,json,secrets,re,ipaddress,msvcrt,contextlib
import win32crypt
ROOT=Path(__file__).resolve().parents[1]
HOME=ROOT/'certs'/'managed'
SETTINGS=HOME/'site.json'
LAN=ROOT/'scripts/lan.json'
EVENT=ROOT/'logs/certificate-event.json'
RENEW=ROOT/'logs/certificate-renewal.json'
DUCK='duckdns.org'
TOS='https://letsencrypt.org/documents/LE-SA-v1.8-July-06-2026.pdf'

class Problem(Exception):pass
def need(value,message):
    if not value:raise Problem(message)
    return value

def secure_home():
    HOME.mkdir(exist_ok=True,parents=True)
    sid=subprocess.check_output(['whoami','/user','/fo','csv','/nh']).strip().split(b',')[-1].strip(b'"').decode('ascii')
    subprocess.run(['icacls',str(HOME),'/inheritance:r','/grant:r',f'*{sid}:(OI)(CI)F','*S-1-5-18:(OI)(CI)F'],
                   check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

def put(p,content):
    tmp=p.with_name('.'+p.name+'.'+secrets.token_hex(5))
    try:
        with tmp.open('xb') as f:
            f.write(content);f.flush();os.fsync(f.fileno())
        tmp.replace(p)
    finally:tmp.unlink(missing_ok=True)

def read(p):return json.loads(p.read_text('utf-8-sig'))
def save(p,x):put(p,json.dumps(x,ensure_ascii=False,indent=2).encode())
def protect(data,scope):
    return win32crypt.CryptProtectData(data,'ScopeVoice',scope.encode(),None,None,1)
def unprotect(data,scope):
    return win32crypt.CryptUnprotectData(data,scope.encode(),None,None,1)[1]

@contextlib.contextmanager
def guard():
    secure_home()
    with (HOME/'control.lock').open('a+b') as f:
        f.seek(0)
        try:msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:raise Problem('另一个证书操作正在执行')
        yield

def domain(host):
    h=host.strip().lower()
    need(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.'+re.escape(DUCK),h),'只接受一个完整的专用 DuckDNS 二级域名')
    return h

def site():
    cfg=read(SETTINGS)
    need(cfg.get('provider')=='duckdns' and domain(cfg['host'])==cfg['host'],'未授权此 DNS 服务或域名')
    need(cfg['ip']==read(LAN)['bind'],'本机地址已变化，请先核实新地址并重新授权')
    return cfg

def token(cfg):
    scope='duckdns:'+cfg['host']+':'+cfg.get('token_ip',cfg['ip'])
    return unprotect((HOME/'dns.dpapi').read_bytes(),scope).decode('ascii')

def configure():
    need(sys.stdin.isatty(),'请双击本机设置脚本。禁止从命令行参数或文本文件传递凭据')
    host=domain(input('本人持有、仅供本项目的完整 DuckDNS 域名：'))
    ip=read(LAN)['bind']
    need(any(ipaddress.ip_address(ip) in ipaddress.ip_network(n) for n in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16')),'仅限私网地址')
    print('域名和 A 记录会公开。仅允许更新',host,'至',ip,'并在签发与续期时短暂写入及清理本域名共享的 TXT。')
    print('请使用全新专用域名，不得与其他服务共享。证书将进入公开透明度日志。')
    print('阅读并同意 Let’s Encrypt 订户协议后才可申请：',TOS)
    print('将先验证测试证书，成功后申请正式证书。首次切换仍需本机确认草稿已同步。')
    need(input('授权上述操作并同意协议请输入 YES，其他输入取消：').strip()=='YES','已取消，未保存')
    raw=getpass.getpass('DuckDNS Token（仅在本机输入，隐藏显示，勿发聊天）：').strip()
    need(re.fullmatch(r'[a-zA-Z0-9_-]{16,160}',raw),'凭据格式无效')
    with guard():
        put(HOME/'dns.dpapi',protect(raw.encode('ascii'),'duckdns:'+host+':'+ip))
        save(SETTINGS,dict(provider='duckdns',host=host,ip=ip,terms=TOS))
    print('已使用 Windows 当前用户 DPAPI 保护凭据。此步骤没有写入 DNS、申请证书或更改采集入口。')

if __name__=='__main__':
    try:configure()
    except Problem as exc:print(str(exc));sys.exit(1)
    except (Exception,KeyboardInterrupt):print('未完成，请检查 Windows 用户、权限或输入后重试。');sys.exit(1)
