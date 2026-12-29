"""SQLite via SQLAlchemy. Versioned SQL and transaction boundaries are explicit."""
import os, sqlite3, uuid, hashlib
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from sqlalchemy import create_engine, event
from sqlalchemy.engine import URL
from sqlalchemy.pool import NullPool

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.getenv("SCOPEVOICE_DATA_DIR") or ROOT / "data").resolve()
DB = DATA / 'studio.sqlite3'
DIST = ROOT / ('frontend/dist-lan' if os.getenv('SCOPEVOICE_PARTICIPANT_ONLY')=='1' else 'frontend/dist')
engine = create_engine(URL.create("sqlite",database=str(DB)),poolclass=NullPool,
                       connect_args={"timeout":12, "check_same_thread":False})

@event.listens_for(engine, 'connect')
def settings(conn, _):
    conn.row_factory=sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON')
    conn.execute('PRAGMA synchronous=FULL')

@contextmanager
def db(write=False):
    con=engine.raw_connection()
    try:
        if write:
            con.execute("BEGIN IMMEDIATE")
        yield con
        if write:
            con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()

def initialize():
    for d in ['audio/raw','audio/standard','temporary','previews']:
        (DATA/d).mkdir(parents=True,exist_ok=True)
    with db() as c:
        c.execute('PRAGMA journal_mode=WAL')
        current=c.execute('PRAGMA user_version').fetchone()[0]
        if current==0:
            sql=Path(__file__).with_name('001_initial.sql').read_text(encoding='utf-8')
            c.executescript('BEGIN IMMEDIATE;\n'+sql+'\nCOMMIT;')
            current=1
        for number,file in [(2,'002_studio.sql'),(3,'005_datasets.sql'),(4,'006_examples.sql'),(5,'007_operations.sql'),(6,'008_voice.sql')]:
            path=Path(__file__).with_name(file)
            if current==number-1 and path.is_file():
                sql=path.read_text(encoding='utf-8-sig')
                c.executescript(f"BEGIN IMMEDIATE;\n{sql}\nPRAGMA user_version={number};\nCOMMIT;")
                current=number
        if current!=6:
            raise RuntimeError('未知数据库版本，请核实工程及数据目录')

def uid():
    return uuid.uuid4().hex

def now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')

def digest(value):
    return hashlib.sha256(value.encode() if isinstance(value,str) else value).hexdigest()

def rows(c, sql, params=()):
    return [dict(r) for r in c.execute(sql,params)]

def one(c, sql, params=()):
    row=c.execute(sql,params).fetchone()
    return dict(row) if row else None
