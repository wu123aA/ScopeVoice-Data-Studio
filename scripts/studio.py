"""ScopeVoice Windows launcher. No global configuration or PID-based termination."""
from __future__ import annotations

import argparse
import contextlib
import http.client
import importlib.metadata as metadata
import ipaddress
import json
import msvcrt
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import sqlite3
import ssl
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
LOGS = ROOT / "logs"
STATE = LOGS / "instance.json"
LOCK = LOGS / "instance.lock"
LOG = LOGS / "server.log"
LAN_CONFIG = ROOT / "scripts" / "lan.json"
os.chdir(ROOT)
sys.path.insert(0,str(ROOT))
from backend import lan as participant,network_policy as net
LOGS=net.DIR
STATE,LOCK,LOG=LOGS/"instance.json",LOGS/"instance.lock",LOGS/"server.log"

def isolate():
    global STATE,LOCK,LOG
    STATE=participant.STATE
    LOCK=LOGS/'lan-instance.lock'
    LOG=LOGS/'lan-server.log'


@contextlib.contextmanager
def service_lock():
    """Only the uvicorn process holds this byte-range lock for its entire lifetime."""
    with LOCK.open("a+b") as handle:
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except PermissionError:
            yield False
        else:
            yield True  # Closing releases the lock even after a crash.


def instance():
    with service_lock() as available:
        if available:
            return None
    if not STATE.is_file():
        raise RuntimeError("后台服务正在启动，请稍后重试。")
    info = json.loads(STATE.read_text("utf-8"))
    if not re.fullmatch("[a-f0-9]{32}", info["run"]):
        raise RuntimeError("服务状态文件格式错误。")
    return info


def log(message):
    with LOG.open("a", encoding="utf-8") as stream:
        print(f"{datetime.now():%Y-%m-%d %H:%M:%S} {message}", file=stream)


def preflight():
    errors = []
    print(f"Python {sys.version.split()[0]}   {sys.executable}")
    for relative in ("backend/main.py", "frontend/dist/index.html"):
        if not (ROOT / relative).is_file():
            errors.append(f"缺少 {relative}，请参考 README.md。")
    packages = ["uvicorn", "fastapi", "openpyxl", "python-multipart"]
    req = ROOT / "requirements.txt"
    if req.is_file():
        packages += [m[1] for line in req.read_text("utf-8-sig").splitlines()
                     if (m := re.match(r"^\s*([\w.-]+)(?:\s|[<>=!~\[]|$)", line))
                     and ";" not in line]
    versions = []
    for package in dict.fromkeys(packages):
        try:
            versions.append(f"{package} {metadata.version(package)}")
        except metadata.PackageNotFoundError:
            errors.append(f"缺少 Python 依赖 {package}，请检查项目虚拟环境。")
    print("  ".join(versions))
    for tool in ("ffmpeg", "ffprobe"):
        path = shutil.which(tool)
        if not path:
            errors.append(f"无法找到 {tool}，请检查当前窗口的 PATH。")
            continue
        probe = subprocess.run([path, "-version"], capture_output=True, timeout=6)
        if probe.returncode:
            errors.append(f"{tool} 无法运行。")
        else:
            print(probe.stdout.decode("utf-8", "replace").splitlines()[0][:100])
    if errors:
        raise RuntimeError("\n".join(errors))
    print("已找到后端和前端构建产物，无需运行 Node 服务。")


def config(lan: bool, port: int | None):
    if not lan:
        n = 8768 if port is None else port
        if not 1 <= n <= 65535:
            raise ValueError("端口需在 1 到 65535 之间。")
        return {"host": "127.0.0.1", "port": n}, f"http://127.0.0.1:{n}"
    if not LAN_CONFIG.is_file():
        raise RuntimeError("未找到 scripts/lan.json，请按 WINDOWS.md 配置已有可信证书。")
    db_path = Path(os.getenv("SCOPEVOICE_DATA_DIR") or ROOT / "data").resolve() / "studio.sqlite3"
    if not db_path.is_file():
        raise RuntimeError("请先使用默认本机模式创建管理员，再开启局域网。")
    with contextlib.closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as con:
        if not con.execute("SELECT 1 FROM admins LIMIT 1").fetchone():
            raise RuntimeError("请先使用默认本机模式设置管理员账号和密码。")
    if not (ROOT/'frontend/dist-lan/index.html').is_file():
        raise RuntimeError('缺少手机端构建产物 dist-lan')
    cfg=participant.config()
    migration=participant.migration_tls(json.loads(LAN_CONFIG.read_text('utf-8-sig')))
    if migration:
        os.environ['SCOPEVOICE_IP_FALLBACK'],cfg['opts']['ssl_context_factory']=migration
    os.environ['SCOPEVOICE_LAN_NETWORK']=str(cfg['network'])
    return cfg['opts'],cfg['origin']


def health(origin):
    if origin.startswith('https://'):
        cfg=participant.config()
        if origin!=cfg['origin']:raise RuntimeError('服务地址已变化，请重新启动局域网入口')
        return participant.probe(cfg)
    url = urlsplit(origin)
    cls = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    with contextlib.closing(cls(url.hostname, url.port, timeout=2)) as conn:
        conn.request("GET", "/api/health")
        response = conn.getresponse()
        data = json.loads(response.read(16384))
        if response.status != 200 or data.get("service") != "scopevoice" or data.get("ok") is not True:
            raise RuntimeError("服务健康检查未通过，请检查日志。")
        return data


def stop_path(run):
    return LOGS / f"stop-{run}.request"


def serve(run, args):
    """Hidden process. Its own instance token is the only accepted stop request."""
    sys.stderr = sys.stdout = LOG.open("a", encoding="utf-8", buffering=1)
    try:
        os.environ.pop('SCOPEVOICE_IP_FALLBACK',None)
        os.environ['SCOPEVOICE_PARTICIPANT_ONLY']='1' if args.Lan else '0'
        local_fixture=not net.LIVE and not getattr(args,'release',None)
        if args.Lan and not local_fixture:
            card,profile=net.require_binding(net.read(LAN_CONFIG))
        version=net.version() if local_fixture else mount_release(args.release)
        import uvicorn
        opts, origin = config(args.Lan, args.Port)
        if local_fixture and opts["host"]!='127.0.0.1':raise ValueError('隔离模式仅支持回环测试')
        os.environ["SCOPEVOICE_PUBLIC_ORIGIN"] = origin
        sys.path.insert(0, str(ROOT))
        from backend import main as active_app
        if args.Lan != active_app.PARTICIPANT or (not args.Lan and opts['host']!='127.0.0.1'):
            raise RuntimeError('服务模式不一致，拒绝监听')
        if args.Lan:
            for route in active_app.app.router.routes:
                if not (route.path in {'/assets','/voice.svg','/check-device','/c/{token}','/api/lan/ping'} or route.path.startswith('/api/c/{token}')):
                    raise RuntimeError('管理路由未隔离，拒绝监听')
        with service_lock() as acquired:
            if not acquired:
                raise RuntimeError("此项目已有运行实例。")
            state = dict(run=run,pid=os.getpid(),origin=origin,bind=opts['host'],port=opts['port'],release=getattr(args,"release",""),version=version,
                         updated_at=datetime.now().astimezone().isoformat(timespec='seconds'),network_id=card['id'] if args.Lan and not local_fixture else '')
            temp = STATE.with_suffix(".new")
            temp.write_text(json.dumps(state), encoding="utf-8")
            temp.replace(STATE)
            log(f"启动 {origin} PID={os.getpid()}")
            server = uvicorn.Server(uvicorn.Config(
                active_app.app, access_log=False, proxy_headers=False,
                use_colors=False, timeout_graceful_shutdown=120, **opts))
            invalid=threading.Event()
            if args.Lan and not local_fixture:threading.Thread(target=monitor,args=(invalid,),daemon=True).start()
            def watch():
                while not server.should_exit:
                    if invalid.is_set() or stop_path(run).exists():
                        server.should_exit = True
                        return
                    time.sleep(0.25)
            threading.Thread(target=watch, daemon=True).start()
            try:
                server.run()
                if not server.started:
                    raise RuntimeError("后端未能启动。")
            finally:
                invalid.set()
                stop_path(run).unlink(missing_ok=True)
                STATE.unlink(missing_ok=True)
                log("服务已退出。")
    except BaseException:
        traceback.print_exc()
        (LOGS / f"failed-{run}").touch()
        return 1
    return 0


def launch(args):
    opts, origin = config(args.Lan, args.Port)
    current = instance()
    if current:
        if current["origin"] != origin:
            raise RuntimeError(f"项目已在 {current['origin']} 运行，切换地址前请先用 stop.bat 停止。")
        health(origin)
        print("使用已运行的本项目服务。")
        return origin
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            sock.bind((opts["host"], opts["port"]))
        except OSError as exc:
            raise RuntimeError(f"无法监听 {origin}，请检查端口占用和本机 IP。不会结束占用端口的进程。") from exc

    run = secrets.token_hex(16)
    if not re.fullmatch('[a-f0-9]{64}',args.release):raise ValueError('构建标识无效')
    # Only a random hex ID, fixed switches and a validated integer enter this command.
    extra = " -Lan" if args.Lan else f" -Port {opts['port']}"
    cmd = ("$ErrorActionPreference='Stop'; Start-Process -WindowStyle Hidden "
           r"-FilePath '.\.venv\Scripts\python.exe' -WorkingDirectory (Get-Location).Path "
           f"-ArgumentList '-I -B -X utf8 scripts/studio.py serve {run}{extra} --release {args.release}'")
    ps = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    subprocess.run([str(ps), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", cmd],
                   check=True, timeout=15)
    failed = LOGS / f"failed-{run}"
    deadline = time.monotonic() + 30
    last_error = ""
    while time.monotonic() < deadline:
        if failed.is_file():
            failed.unlink(missing_ok=True)
            raise RuntimeError("启动失败，请检查对应服务日志 中最后一条错误。")
        if STATE.exists():
            current = instance()
            if current and current["run"] == run:
                try:
                    health(origin)
                    return origin
                except ssl.SSLCertVerificationError as exc:
                    stop_path(run).touch()
                    raise RuntimeError(f"本机证书校验失败，已请求停止此次启动。请检查域名、证书链和有效期。{exc}") from exc
                except (OSError, ValueError, RuntimeError, http.client.HTTPException) as exc:
                    last_error = str(exc)
        time.sleep(0.3)
    stop_path(run).touch()
    raise RuntimeError(f"等待服务就绪超时，已请求停止此次启动。{last_error}")


def stop():
    current = instance()
    if not current:
        print("本项目未运行，无需停止。")
        return
    print(f"正在关闭 {current['origin']}，等待已经开始的请求结束。")
    stop_path(current["run"]).touch()
    for _ in range(155):
        time.sleep(0.25)
        with service_lock() as available:
            if available:
                print("ScopeVoice 服务已停止。")
                return
    raise RuntimeError("尚未确认服务停止，请稍后运行 check.bat 检查。未强制关闭任何进程。")



def component(phone):
    global STATE,LOCK,LOG
    STATE,LOCK,LOG=LOGS/'instance.json',LOGS/'instance.lock',LOGS/'server.log'
    if phone:isolate()

def bundle(phone):
    """Keep an immutable, content-addressed copy of the last verified app."""
    import hashlib
    folder='dist-lan' if phone else 'dist'
    paths=[ROOT/'VERSION']+[p for p in (ROOT/'backend').glob('*') if p.suffix in ('.py','.sql','.json')]
    paths.extend(p for p in (ROOT/'frontend'/folder).rglob('*') if p.is_file())
    digest=hashlib.sha256()
    for p in sorted(paths):
        digest.update(str(p.relative_to(ROOT)).encode())
        digest.update(hashlib.sha256(p.read_bytes()).digest())
    key=digest.hexdigest()
    base=LOGS/'releases'
    if not (base/key).exists():
        tmp=base/secrets.token_hex(10)
        tmp.mkdir(parents=True)
        for p in paths:
            target=tmp/p.relative_to(ROOT)
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(p,target)
        tmp.rename(base/key)
    return key

def mount_release(key):
    if not re.fullmatch('[a-f0-9]{64}',key):raise ValueError('无效的构建标识')
    path=LOGS/'releases'/key
    if not (path/'VERSION').is_file():raise ValueError('上一次可用构建已不在本机')
    import backend
    backend.__path__.insert(0,str(path/'backend'))
    os.environ['SCOPEVOICE_DATA_DIR']=str(net.DATA)
    from backend import db,voices
    db.ROOT=voices.ROOT=ROOT
    net.RUNNING=(path/'VERSION').read_text('utf-8-sig').strip()
    return net.RUNNING

def monitor(stop_signal):
    failures=0
    while not stop_signal.wait(12):
        try:
            net.require_binding(net.read(LAN_CONFIG))
            failures=0
        except Exception as exc:
            failures+=1
            log('网络授权检查未通过 '+str(failures)+'/2：'+str(exc)[:180])
            if failures>=2:
                log('连续两次网络条件不匹配，安全关闭手机服务，正在接收的请求将继续收尾。')
                stop_signal.set()
                break

def sync(phone,port=None,force=False):
    component(phone)
    net.frontend_ready(phone)
    args=argparse.Namespace(Lan=phone,Port=port,release=bundle(phone))
    current=instance()
    opts,url=config(phone,port)
    if current and current.get('release')==args.release and current['origin']==url and current.get('bind')==opts['host'] and not force:
        try:
            if health(url)['version']==net.version():return url
        except (OSError,ValueError,RuntimeError,http.client.HTTPException):pass
    previous=current.get('release') if current else ''
    if current:
        net.idle()
        stop()
    try:
        origin=launch(args)
        if health(origin)['version']!=net.version():raise RuntimeError('更新后服务版本不一致')
        if phone:
            file=ROOT/'artifacts/v051/phone-check.png'
            file.parent.mkdir(parents=True,exist_ok=True)
            file.write_bytes(participant.qr(origin+'/check-device'))
        return origin
    except Exception:
        if instance():stop()
        if previous and (LOGS/'releases'/previous/'VERSION').is_file():
            args.release=previous
            launch(args)
            raise RuntimeError('更新失败，已重新启动本机保存的上一次可用程序构建，请核查版本。') from None
        raise

def mobile(action):
    component(True)
    if action=='stop':
        net.idle()
        net.atomic(net.DIR/'network-manual-stop.json',dict(paused=True))
        stop()
        return '手机服务已停止，自动恢复已暂停'
    auto=action=='auto'
    if auto and net.read(net.DIR/'network-manual-stop.json',{}).get('paused'):
        raise ValueError('手机服务已由管理员停止，请点击一键修复网络或重新运行 start.bat')
    mode='automatic' if auto else ('explicit' if action=='dns' else 'manual')
    try:
        a,p=net.selected(auto)
    except ValueError:
        # A stale service must not remain attached to an unapproved network.
        if instance():
            try:net.require_binding(net.read(LAN_CONFIG))
            except ValueError:stop()
        raise
    net.frontend_ready(True)
    if health('http://127.0.0.1:8768').get('version')!=net.version():
        raise ValueError('请先运行 start.bat 同步管理后台')
    raw=net.read(LAN_CONFIG)
    if not raw:raise ValueError('尚未设置 HTTPS 证书和域名')
    if not auto or raw!=net.candidate(raw,a,p):net.idle()
    target=net.migrate(raw,a,p,mode)
    if net.read(LAN_CONFIG)!=target:raise RuntimeError('网络配置未切换，请重新检测')
    url=sync(True,force=action=='restart')
    if not auto:net.atomic(net.DIR/'network-manual-stop.json',dict(paused=False))
    return '已核实手机版本、证书、接口隔离及二维码。手机 DNS 与连接请扫码确认 '+url+'/check-device'

def diagnostics():
    report=net.report()
    component(False)
    item=instance()
    ok=False
    if item:
        data=health(item['origin'])
        ok=data['version']==net.version()
        print('本机后台',item['origin']+'/admin','实际 API 版本',data['version'])
    else:print('本机后台未启动')
    print('已安装',report['installed'],'后台前端',report['admin_build'],'手机前端',report['mobile_build'])
    print('手机运行版本',report['mobile_version'] or '未运行','最近更新',report['updated_at'])
    for a in report['adapters']:
        print(a['name'],a['ip']+'/'+str(a['prefix']),a['category'],'网关',a['gateway'],'DNS',a['dns'],a['reason'])
    print('当前网络授权',report['authorized'],'域名',report['hostname'],'解析',report['dns'],'配置地址',report['bind'],report['port'])
    lan=participant.status()
    print('证书域名匹配',lan.get('match'),'有效',lan.get('valid'),'到期时间',lan.get('expires'),'自动续期',lan.get('automatic'))
    print('手机服务',lan.get('url',lan['message']),report['message'])
    print('手机 DNS 和录音请以真机自检为准。本命令不会更改网络。')
    return ok and not report['needs_update']

def database_check():
    path=net.DATA/'studio.sqlite3'
    if path.exists():
        with contextlib.closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
            if db.execute('PRAGMA quick_check').fetchone()[0]!='ok' or db.execute('PRAGMA foreign_key_check').fetchone():
                raise ValueError('数据库一致性检查失败，请核查备份')
            print('数据库快速检查及外键检查通过')

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["start", "check", "stop", "serve", "network"])
    parser.add_argument("run", nargs="?")
    parser.add_argument("--release",default="")
    parser.add_argument("-NoBrowser", action="store_true")
    parser.add_argument("-NoPause", action="store_true")  # Consumed by the .bat wrapper.
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("-Lan", action="store_true")
    mode.add_argument("-Port", type=int)
    args = parser.parse_args()
    LOGS.mkdir(exist_ok=True)
    if args.Lan:isolate()
    if args.action == "serve":
        if not args.run or not re.fullmatch("[a-f0-9]{32}", args.run):
            parser.error("无效实例参数")
        return serve(args.run, args)
    if args.action=='network':
        if args.run not in ('restart','stop','dns','repair','auto'):parser.error('未知网络操作')
        try:
            with net.control():print(mobile(args.run))
            return 0
        except (RuntimeError,ValueError) as exc:
            print(str(exc))
            return 1
    if args.run:parser.error('无效参数')
    print('ScopeVoice Data Studio V'+net.version())
    if args.action=='stop':
        with net.control():
            net.idle()
            net.atomic(net.DIR/'network-manual-stop.json',dict(paused=True))
            component(True)
            stop()
            if not args.Lan:
                component(False)
                stop()
        return 0
    preflight()
    database_check()
    if args.action=='check':
        ok=diagnostics()
        if args.Lan:ok=ok and participant.status()['verified']
        return 0 if ok else 3
    failed=False
    with net.control():
        url=sync(False,args.Port)
        print('管理员后台',url+'/admin',flush=True)
        print('手机服务检测中。未经授权的网络仅开放本机后台。',flush=True)
        if not args.NoBrowser:
            try:os.startfile(url+'/admin')
            except OSError:print('请手工打开管理页面。')
        if not args.Port or args.Port==8768:
            net.atomic(net.DIR/'network-manual-stop.json',dict(paused=False))
            try:print(mobile('manual' if args.Lan else 'auto'))
            except Exception as exc:
                print('手机入口未启用。',str(exc) if isinstance(exc,(ValueError,RuntimeError)) else '网络检测或切换失败，请在运行状态查看详情。')
                failed=True
    return 1 if failed and args.Lan else 0

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"[ERROR] {exc}\n日志  {LOG}", file=sys.stderr)
        if LOGS.is_dir():
            log(traceback.format_exc())
        raise SystemExit(1)
