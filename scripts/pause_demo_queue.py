import os
"""Pause or resume only queued local Zira demo jobs; leave audio and other queues untouched."""
from pathlib import Path
import sqlite3,sys
root=Path(__file__).resolve().parents[1]
assert root==Path(os.environ['SCOPEVOICE_EXPECTED_ROOT']).resolve()
action=sys.argv[1] if len(sys.argv)==2 else ''
if action not in ('pause','resume'):raise SystemExit('请指定 pause 或 resume')
db=root/'data'/'studio.sqlite3'
prefix='暂停 · '
with sqlite3.connect(db,timeout=20) as c:
    c.execute('BEGIN IMMEDIATE')
    if action=='pause':
        count=c.execute("""UPDATE demos SET source=?||source WHERE status='queued' AND source LIKE 'Zira%'""",(prefix,)).rowcount
    else:
        count=c.execute("""UPDATE demos SET source=substr(source,?) WHERE status='queued' AND substr(source,1,?)=?""",(len(prefix)+1,len(prefix),prefix)).rowcount
    c.commit()
print(('已暂停' if action=='pause' else '已恢复'),count,'条排队的本机示范音。当前已经开始处理的一条可能完成。')
