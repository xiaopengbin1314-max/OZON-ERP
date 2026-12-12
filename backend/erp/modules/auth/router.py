from __future__ import annotations
import secrets,time
from fastapi import APIRouter, Depends, HTTPException, Header
from pydantic import BaseModel
from sqlalchemy.orm import Session
from ...core.database import get_session
from ...shared.security import hash_password, verify_password
from ..store.models import Account

router=APIRouter(tags=['auth'])
_tokens:dict[str,dict]={}
TOKEN_TTL=24*3600

class Login(BaseModel):
    username:str
    password:str

def user_dict(user:Account):return {'id':user.id,'username':user.username,'nickname':user.nickname,'role':user.role}

@router.post('/api/auth/login')
def login(body:Login,session:Session=Depends(get_session)):
    username=body.username.strip();password=body.password
    if not username or not password:raise HTTPException(400,'用户名和密码不能为空')
    from sqlalchemy import select
    user=session.scalar(select(Account).where(Account.username==username))
    if not user:
        # 本地 ERP 首次登录自动创建管理员，和旧开发模式一致。
        user=Account(username=username,nickname=username,password_hash=hash_password(password),role='admin',status='active')
        session.add(user);session.flush()
    elif user.status!='active':raise HTTPException(403,'用户已禁用')
    elif not verify_password(password,user.password_hash):raise HTTPException(401,'用户名或密码错误')
    token=secrets.token_urlsafe(24);_tokens[token]={'user_id':user.id,'expires_at':time.time()+TOKEN_TTL}
    return {'token':token,'user':user_dict(user)}

@router.get('/api/user/info')
def info(authorization:str=Header(default=''),session:Session=Depends(get_session)):
    token=authorization.removeprefix('Bearer ').strip()
    entry=_tokens.get(token)
    if not entry:return {'user':{'id':'guest','username':'游客','nickname':'游客用户','role':'guest'},'isLoggedIn':False}
    if time.time()>entry['expires_at']:
        _tokens.pop(token,None);raise HTTPException(401,'Token 已过期，请重新登录')
    user=session.get(Account,entry['user_id'])
    return {'user':user_dict(user) if user else {'id':entry['user_id']},'isLoggedIn':True}
