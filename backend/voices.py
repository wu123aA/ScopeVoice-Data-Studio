"""Explicit CPU or CUDA inference, serialized in a single isolated worker."""
from pathlib import Path
import time
import base64,json,subprocess,threading,atexit,os
ROOT=Path(__file__).resolve().parents[1]
VOICES=('zira','af_heart','af_bella','am_michael','bf_emma')
guard=threading.Lock()
proc=None
proc_backend=''
last_used=0.
class BackendUnavailable(RuntimeError):
    pass

def loaded():
    return proc is not None and proc.poll() is None

def release(idle=300):
    with guard:
        if loaded() and time.monotonic()-last_used>=idle:close()
    return not loaded()

def available():
    return (ROOT/'.venv-voice/Scripts/python.exe').is_file() and all((ROOT/'models/kokoro-v1'/name).is_file() for name in ['kokoro-v1.0.onnx','voices-v1.0.bin'])

def close():
    global proc,proc_backend
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try:proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(5)
    if proc is not None:
        for pipe in (proc.stdin,proc.stdout):
            if pipe:pipe.close()
    proc=None
    proc_backend=''
atexit.register(close)

def render(text,voice,speed,backend='cpu'):
    global proc,proc_backend,last_used
    if backend not in ('cpu','cuda'):raise ValueError('未知推理设备')
    if voice not in VOICES[1:] or not available():
        if backend=='cuda':raise BackendUnavailable('GPU 模型或环境不可用')
        raise RuntimeError('Kokoro 本机模型或音色不可用')
    with guard:
        if loaded() and proc_backend!=backend:close()
        if proc is not None and not loaded():close()
        try:
            if not loaded():
                command=[str(ROOT/'.venv-voice/Scripts/python.exe'),'-I','-B','-X','utf8',str(ROOT/'scripts/kokoro_worker.py')]
                if backend=='cuda':command.append('--gpu-benchmark')
                proc=subprocess.Popen(command,cwd=ROOT,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW|subprocess.BELOW_NORMAL_PRIORITY_CLASS)
                proc_backend=backend
                if backend=='cuda':
                    timer=threading.Timer(100,proc.kill)
                    timer.start()
                    try:
                        if proc.stdout.readline().strip()!=b'CUDAExecutionProvider':raise BackendUnavailable('CUDA 提供程序启动失败')
                    finally:timer.cancel()
            timer=threading.Timer(100,proc.kill)
            timer.start()
            try:
                proc.stdin.write((json.dumps(dict(text=text,voice=voice,speed=speed))+'\n').encode())
                proc.stdin.flush()
                line=proc.stdout.readline().strip()
                if line.startswith(b'!ValueError'):raise ValueError('读法输入不适合生成')
                if not line or line.startswith(b'!'):raise RuntimeError('Kokoro 推理失败')
                return base64.b64decode(line,validate=True)
            finally:timer.cancel()
        except ValueError:raise
        except Exception as e:
            close()
            if backend=='cuda':raise BackendUnavailable('GPU 推理不可用，批次已暂停') from e
            raise
        finally:last_used=time.monotonic()
