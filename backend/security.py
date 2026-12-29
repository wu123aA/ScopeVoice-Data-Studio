import hashlib, hmac, os, secrets, time, threading
from collections import deque
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from .db import db, uid, now, digest, one

auth=APIRouter(prefix='/api/auth')
ADMIN='sv_admin'
ORIGIN=os.getenv('SCOPEVOICE_PUBLIC_ORIGIN','').rstrip('/')
failures={}
lock=threading.Lock()

class Credentials(BaseModel):
    username:str=Field(min_length=2,max_length=64)
    password:str=Field(min_length=8,max_length=256)

def require(value,msg='操作条件不满足',code=400):
    if not value:
        raise HTTPException(code,msg)
    return value

def set_cookie(req,res,name,key,age):
    res.set_cookie(name,key,max_age=age,secure=req.url.scheme=='https',httponly=True,samesite='lax')

def identity(req):
    with db() as c:
        return one(c,'''SELECT a.id,a.username FROM admin_sessions s JOIN admins a ON s.admin_id=a.id
          WHERE digest=? AND expires>?''',(digest(req.cookies.get(ADMIN,'')),time.time()))

def admin(req:Request):
    return require(identity(req),'请先登录管理员账号',401)

@auth.get('/status')
def status(req:Request):
    user=identity(req)
    with db() as c:
        initialized=bool(one(c,'SELECT id FROM admins LIMIT 1'))
    return dict(initialized=initialized,authenticated=bool(user),username=user['username'] if user else '',public_origin=ORIGIN)

def password_hash(password,salt):
    return hashlib.pbkdf2_hmac("sha256",password.encode(),bytes.fromhex(salt),600000).hex()

def login_cookie(c,req,res,account):
    token=secrets.token_urlsafe(32)
    c.execute('DELETE FROM admin_sessions WHERE expires<? OR digest=?',(time.time(),digest(req.cookies.get(ADMIN,''))))
    c.execute('INSERT INTO admin_sessions VALUES(?,?,?)',(digest(token),account['id'],int(time.time())+43200))
    set_cookie(req,res,ADMIN,token,43200)
    return dict(authenticated=True,initialized=True,username=account['username'],public_origin=ORIGIN)

@auth.post('/setup')
def setup(req:Request,res:Response,data:Credentials):
    require(req.client and req.client.host in ('::1','127.0.0.1','testclient'),'请先在本机设置管理员',403)
    name=data.username.strip()
    require(len(name)>=2 and len(data.password.strip())>=8,'用户名至少 2 个字符，密码至少 8 个有效字符')
    salt=secrets.token_hex(16)
    with db(True) as c:
        require(not one(c,'SELECT id FROM admins LIMIT 1'),'已创建管理员，请登录',409)
        account=dict(id=uid(),username=name)
        c.execute('INSERT INTO admins VALUES(?,?,?,?)',(account['id'],name,salt+':'+password_hash(data.password,salt),now()))
        return login_cookie(c,req,res,account)

@auth.post('/login')
def login(req:Request,res:Response,data:Credentials):
    key=req.client.host if req.client else '-'
    with lock:
        recent=failures.setdefault(key,deque())
        while recent and recent[0]<time.time()-60:
            recent.popleft()
        require(len(recent)<10,'尝试次数过多，请稍后再试',429)
        recent.append(time.time())
    with db() as c:
        account=one(c,'SELECT * FROM admins WHERE username=?',(data.username.strip(),))
    salt,expected=account['password_hash'].split(':') if account else ('00'*16,'')
    require(hmac.compare_digest(password_hash(data.password,salt),expected),'用户名或密码不正确',401)
    with lock:
        failures.pop(key,None)
    with db(True) as c:
        return login_cookie(c,req,res,account)

@auth.post('/logout')
def logout(req:Request,res:Response):
    with db(True) as c:
        c.execute('DELETE FROM admin_sessions WHERE digest=?',(digest(req.cookies.get(ADMIN,'')),))
    res.delete_cookie(ADMIN)
    return {'ok':True}
