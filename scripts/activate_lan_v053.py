"""Load the V0.5.3 participant backend only on the already configured network."""
import sys,subprocess,json,socket
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from scripts import studio
from backend import lan
def main():
    studio.preflight()
    assert studio.health('http://127.0.0.1:8768')['version']=='0.5.3','请先启动 V0.5.3 本机管理后台'
    cfg=json.loads(lan.CONFIG.read_text('utf-8-sig'))
    ip=cfg['bind']
    print('原局域网地址',ip,'当前网卡',socket.gethostbyname_ex(socket.gethostname())[2])
    studio.config(True,None)
    if any((root/'data/temporary').iterdir()):raise RuntimeError('仍有文件在处理，请稍后重试')
    if '--check' in sys.argv:
        print('当前原地址可用，未执行重启')
        return
    py=[sys.executable,'-I','-B','-X','utf8']
    for action in ('stop','start'):
        subprocess.run([*py,'scripts/studio.py',action,'-Lan','-NoPause','-NoBrowser'],cwd=root,check=True)
    subprocess.run([*py,'scripts/verify_lan.py'],cwd=root,check=True)
if __name__=='__main__':
    try:main()
    except Exception as exc:
        print('未通过手机端切换检查。',exc)
        sys.exit(1)
