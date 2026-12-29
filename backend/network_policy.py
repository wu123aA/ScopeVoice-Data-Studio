"""Windows capture-network selection and durable authorization. No system changes."""
from __future__ import annotations
import contextlib,hashlib,ipaddress,json,msvcrt,os,re,secrets,sqlite3,subprocess,time
from pathlib import Path
from . import lan
ROOT=lan.ROOT
DATA=Path(os.getenv('SCOPEVOICE_DATA_DIR') or ROOT/'data').resolve()
LIVE=DATA==ROOT/'data'
DIR=ROOT/'logs' if LIVE else DATA
PROFILES=DATA/'network-profiles.json'
PRIVATE=[ipaddress.ip_network(s) for s in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16')]

RUNNING=''
def version():
    return RUNNING or (ROOT/'VERSION').read_text('utf-8-sig').strip()

def atomic(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix('.'+secrets.token_hex(6)+'.tmp')
    try:
        with temp.open('x',encoding='utf8') as f:
            json.dump(data,f,ensure_ascii=False,indent=2)
            f.flush()
            os.fsync(f.fileno())
        temp.replace(path)
    finally:temp.unlink(missing_ok=True)

@contextlib.contextmanager
def control():
    DIR.mkdir(parents=True,exist_ok=True)
    with (DIR/'network-control.lock').open('a+b') as f:
        f.seek(0)
        try:msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:raise ValueError('有另一项网络操作正在执行，请稍后重试') from None
        yield

def read(path,default=None):
    if not path.exists():return default
    return json.loads(path.read_text('utf-8-sig'))

def inventory():
    ps=Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
    try:
        result=subprocess.run([str(ps),'-NoProfile','-NonInteractive','-File',str(ROOT/'scripts/net-inventory.ps1')],
            timeout=22,creationflags=subprocess.CREATE_NO_WINDOW,capture_output=True,check=True)
        return describe(json.loads(result.stdout.decode('utf-8-sig')))
    except Exception:raise ValueError('无法读取 Windows 网卡，请检查 PowerShell 与网络连接。未授权任何新地址。') from None

def describe(raw):
    records=[]
    for entry in raw:
        a=dict(entry)
        mac=a.pop('gateway_mac','').upper().replace(':','-')
        guid=a.pop('guid','').lower()
        category=a['category']
        reason=''
        try:
            net=ipaddress.IPv4Network((a['ip'],int(a['prefix'])),strict=False)
            a['network']=str(net)
            private=any(net.subnet_of(block) for block in PRIVATE)
            local_gateway=ipaddress.IPv4Address(a['gateway']) in net
        except ValueError:
            a.setdefault('network','')
            private=local_gateway=False
        if not a['physical'] or re.search('VMware|virtual|tun(nel)?\\b|wireguard|Clash|VPN|Wintun|TAP-Windows',a['model'],re.I):reason='虚拟或代理网卡'
        elif not a['online']:reason='未连接'
        elif not a['gateway'] or not local_gateway:reason='缺少同网段默认网关'
        elif not private:reason='非私有 IPv4 网段'
        elif not guid or not a['profile'] or category not in ('Public','Private','DomainAuthenticated'):reason='网络配置文件不可用'
        elif not re.fullmatch('(?:[A-F0-9]{2}-){5}[A-F0-9]{2}',mac) or mac in ('00-00-00-00-00-00','FF-FF-FF-FF-FF-FF'):reason='无法确认网关硬件标识，请稍后刷新'
        ident=[guid,category,a['profile'],a['network'],a['gateway'],mac]
        key=hashlib.sha256(json.dumps(ident).encode()).hexdigest()[:32]
        a.update(id=key,eligible=not reason,reason=reason)
        records.append(a)
    for a in records:
        if a['eligible'] and sum(x['id']==a['id'] for x in records)>1:
            a.update(eligible=False,reason='同网卡同子网多地址，无法唯一确定监听地址')
    return sorted(records,key=lambda a:(not a['eligible'],not a['physical'],a['metric'],a['name']))

def profiles():
    return read(PROFILES,dict(profiles=[],selected=''))

def choose(cards,book=None):
    book=profiles() if book is None else book
    byid={p['id']:p for p in book['profiles']}
    cards=[x for x in cards if x['eligible']]
    allowed=[]
    for a in cards:
        p=byid.get(a['id'])
        if p and ipaddress.ip_address(a['ip']) in ipaddress.ip_network(p['network']):
            allowed.append((a,p))
    if allowed:return next((x for x in allowed if x[0]['id']==book['selected']),allowed[0])
    return (cards[0] if cards else None,None)

def save_profile(fields):
    a=next((a for a in inventory() if a['eligible'] and a['id']==fields['id']),None)
    if not a:raise ValueError('网卡、网段或配置文件有变化，请重新检测')
    try:net=ipaddress.IPv4Network(fields['network'])
    except ValueError:raise ValueError('请输入规范的 IPv4 网段，例如 192.168.1.0/24') from None
    if not net.subnet_of(ipaddress.ip_network(a['network'])) or ipaddress.ip_address(a['ip']) not in net:
        raise ValueError('授权范围须在当前实际子网内且包含本机地址')
    if not 1<=fields['port']<=65535 or fields['port']==8768:raise ValueError('监听端口无效或与本机后台冲突')
    if not fields['name'].strip():raise ValueError('请填写网络名称')
    p={k:fields[k] for k in ['name','id','network','port','auto_start','auto_dns']}
    p.update({k:a[k] for k in ['profile','category','gateway']})
    book=profiles()
    book.update(profiles=[x for x in book['profiles'] if x['id']!=a['id']]+[p],selected=p['id'])
    atomic(PROFILES,book)

def revoke(key):
    book=profiles()
    book['profiles']=[x for x in book['profiles'] if x['id']!=key]
    if book['selected']==key:book['selected']=''
    atomic(PROFILES,book)

def selected(automatic=False):
    cards=inventory()
    a,p=choose(cards)
    if not p:
        physical=next((x for x in cards if x['physical'] and x['online']),None)
        if physical and physical.get('reason'):
            raise ValueError('无法核实当前物理网络：'+physical['reason'])
        raise ValueError('当前网络未经管理员授权，仅开放本机后台。请在运行状态核实网卡、网关与网段。')
    if automatic and not p['auto_start']:raise ValueError('此网络未开启自动启动，请在运行状态手动启动手机服务')
    return a,p

def require_binding(raw):
    a,p=selected()
    if (raw['bind'],raw['network'],int(raw['port']))!=(a['ip'],p['network'],p['port']):
        raise ValueError('绑定地址与当前授权网卡不一致，停止手机服务')
    return a,p

def busy():
    stamp=lan.STATE.with_name('recording.heartbeat')
    try:
        if time.time()-stamp.stat().st_mtime<40:return True
    except FileNotFoundError:pass
    db=DATA/'studio.sqlite3'
    if db.exists():
        with contextlib.closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True,timeout=2)) as c:
            if c.execute("SELECT 1 FROM sqlite_master WHERE name='in_flight'").fetchone():
                if c.execute('SELECT 1 FROM in_flight WHERE started>unixepoch()-1800 LIMIT 1').fetchone():return True
    return False

def idle():
    if busy():raise ValueError('正在录音、上传或处于录音保护期，请等上传完成后 40 秒再操作')

def build(folder):
    index=folder/'index.html'
    html=index.read_text('utf-8-sig')
    version_tag=re.search(r'<meta\s+name=["\']scopevoice-version["\']\s+content=["\']([^"\']+)',html)
    files=re.findall(r'(?:src|href)=["\']/assets/([\w.-]+)',html)
    if not files or any(not (folder/'assets'/s).is_file() for s in files):raise ValueError('前端静态资源缺失，保留已有服务')
    return version_tag.group(1) if version_tag else '旧构建'

def builds():
    return tuple(build(ROOT/'frontend'/f) for f in ('dist','dist-lan'))

def frontend_ready(mobile):
    folder=ROOT/'frontend'/('dist-lan' if mobile else 'dist')
    if build(folder)!=version():raise ValueError('前端构建与安装版本不一致，已保留原服务，请更新两个前端构建')
    if mobile and any('admin' in f.name.lower() for f in (folder/'assets').iterdir()):
        raise ValueError('手机构建混入管理资源，请重新构建')

def candidate(raw,a,p):
    revised=dict(raw,bind=a['ip'],network=p['network'],port=p['port'])
    if any(revised[k]!=raw[k] for k in ('bind','network','port')):
        revised.pop('ip_fallback',None)
    return revised

def migrate(raw,a,p,mode):
    target=candidate(raw,a,p)
    if raw.get('renewal')=='duckdns':
        check=lan.diagnostics(target)
        if raw!=target or not check['dns_match'] or mode=='explicit':
            if not check['dns_match'] and not p['auto_dns'] and mode!='explicit':
                raise ValueError('域名与当前 IP 不一致，未授权自动更新。请在运行状态核实后更新。')
            if not LIVE:raise ValueError('隔离环境禁止更改真实 DNS')
            result=subprocess.run([str(ROOT/'.venv-acme/Scripts/python.exe'),'-I','-B','-X','utf8',
                'scripts/network_dns.py',mode,a['id'],a['ip']],cwd=ROOT,timeout=155,creationflags=subprocess.CREATE_NO_WINDOW,
                capture_output=True,encoding='utf8',errors='replace')
            if result.returncode:raise ValueError(result.stdout.strip()[:150] or 'DNS 更新失败，请检查证书环境')
    elif mode=='explicit':raise ValueError('当前域名不支持自动写入')
    elif target!=raw:
        lan.config(target)
        atomic(DIR/'previous-lan.json',raw)
        atomic(lan.CONFIG,target)
    return target

def report():
    raw=read(lan.CONFIG,{})
    installed=(ROOT/'VERSION').read_text('utf-8-sig').strip()
    state=read(lan.STATE,{})
    admin=read(DIR/'instance.json',{})
    book=profiles()
    message=''
    try:cards=inventory()
    except ValueError as exc:cards=[];message=str(exc)
    a,p=choose(cards,book)
    try:dns=sorted(lan.resolve(raw.get('hostname',''))) if raw else []
    except OSError:dns=[]
    try:web,mobile=builds()
    except (OSError,ValueError):web,mobile='?','?'
    try:
        with __import__('socket').create_connection((state['bind'],int(state['port'])),timeout=.5):running=True
    except (KeyError,ValueError,OSError):running=False
    admin_version=admin.get('version','')
    mobile_version=state.get('version','') if running else ''
    mismatch=any(v!=installed for v in [web,mobile,admin_version]) or bool(state and (not running or mobile_version!=installed))
    if not message:
        if not p:message='当前网络未授权，默认仅本机管理可用'
        elif dns!=[a['ip']]:message='解析与当前局域网 IP 不匹配，请核实授权范围'
        elif raw.get('bind')!=a['ip']:message='电脑 IP 已变化，请修复网络以更新监听地址'
        elif mismatch and running:message='安装版本或运行版本不一致，请更新服务'
        elif running:message='手机进程正在监听，手机访问以实测为准'
        else:
            message='网络已授权，手机服务尚未启动'
            try:
                import socket
                with socket.socket() as s:
                    s.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
                    s.bind((a['ip'],int(p['port'])))
            except OSError as exc:
                if getattr(exc,'winerror',None)==10048:message='HTTPS 端口已被占用，请检查占用程序'
                elif getattr(exc,'winerror',None)==10049:message='当前网卡 IP 不可用，等待网络稳定'
    return dict(adapters=cards,profiles=book['profiles'],selected=book['selected'],authorized=bool(p),current=a,matched=p,
        installed=installed,admin_version=admin_version,mobile_version=mobile_version,admin_build=web,mobile_build=mobile,
        needs_update=mismatch,updated_at=max([s.get('updated_at','') for s in (state,admin)]),
        hostname=raw.get('hostname',''),bind=raw.get('bind',''),port=raw.get('port',8443),
        dns=dns,dns_match=bool(a and dns==[a['ip']]),message=message,busy=busy(),running=running,
        listener=state.get('bind','') if running else '',phone_dns='NOT RUN',
        monitor=read(DIR/'network-monitor.json',{}))
