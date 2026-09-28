"""SQLAlchemy 2.0 引擎与会话管理。

固定 PostgreSQL；所有实体表落在 geekozon schema（通过 search_path），
与 seller_erp 的 schema seller_erp 物理隔离。
"""
from __future__ import annotations

from contextlib import contextmanager
from functools import lru_cache
from typing import Iterator

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import SCHEMA_NAME, database_url


class Base(DeclarativeBase):
    """全模块共享的 ORM 基类，模块在自己的 models.py 中定义实体。"""


@lru_cache(maxsize=4)
def _engine(url: str) -> Engine:
    return create_engine(
        url,
        pool_pre_ping=True,
        pool_recycle=1800,
        connect_args={"options": f"-csearch_path={SCHEMA_NAME},public"},
    )


def engine(url: str | None = None) -> Engine:
    return _engine(url or database_url())


@lru_cache(maxsize=4)
def _session_factory(url: str) -> sessionmaker[Session]:
    return sessionmaker(bind=_engine(url), class_=Session, expire_on_commit=False)


def session_factory(url: str | None = None) -> sessionmaker[Session]:
    return _session_factory(url or database_url())


@contextmanager
def session_scope(url: str | None = None) -> Iterator[Session]:
    """后台代码使用：提交/回滚/关闭一条龙。"""
    session = session_factory(url)()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_session() -> Iterator[Session]:
    """FastAPI 依赖：请求级会话。"""
    with session_scope() as session:
        yield session


def ping(url: str | None = None) -> bool:
    with session_scope(url) as session:
        session.execute(text("SELECT 1"))
    return True
