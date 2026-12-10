"""测试公共配置：把 backend/ 加入 sys.path，提供隔离的 API 测试客户端。"""
from __future__ import annotations

import sys
from contextlib import contextmanager
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

# 先导入 models 让实体注册进 Base.metadata，create_all 才有表可建
import erp.modules.category.models  # noqa: F401,E402
import erp.modules.media.models  # noqa: F401,E402
import erp.modules.pricing.models  # noqa: F401,E402
import erp.modules.store.models  # noqa: F401,E402
import erp.modules.online_products.models  # noqa: F401,E402
import erp.modules.catalog.models  # noqa: F401,E402
import erp.modules.publish.models  # noqa: F401,E402
import erp.modules.system.models  # noqa: F401,E402
import erp.modules.orders.models  # noqa: F401,E402
import erp.modules.content_optimizer.models  # noqa: F401,E402
import erp.modules.rich_content.models  # noqa: F401,E402
from erp.core import config as core_config  # noqa: E402
from erp.core.database import Base, get_session  # noqa: E402
from erp.modules.category.router import router as category_router  # noqa: E402
from erp.modules.media import service as media_service  # noqa: E402
from erp.modules.media.router import router as media_router  # noqa: E402
from erp.modules.pricing.router import router as pricing_router  # noqa: E402
from erp.modules.store.router import router as store_router  # noqa: E402
from erp.modules.online_products.router import router as online_products_router  # noqa: E402
from erp.modules.catalog.router import router as catalog_router  # noqa: E402
from erp.modules.publish.router import router as publish_router  # noqa: E402
from erp.modules.auth.router import router as auth_router  # noqa: E402
from erp.modules.ai.router import router as ai_router  # noqa: E402
from erp.modules.dashboard.router import router as dashboard_router  # noqa: E402
from erp.modules.system.router import router as system_router  # noqa: E402
from erp.modules.orders.router import router as orders_router  # noqa: E402
from erp.modules.content_optimizer.router import router as content_optimizer_router  # noqa: E402
from erp.modules.rich_content.router import router as rich_content_router  # noqa: E402

# 导入 store 的 manifest 以触发 bootstrap：它把「DB 店铺凭据 → ozon_client」和
# 「店铺币种 → pricing」两个接缝注册上。直接 import router 会绕过 manifest，
# 导致 test_store_api 单独跑时 _credentials_provider 为 None（整套跑时靠别的
# 测试文件碰巧先 import 了 manifest 才通过）——这是隐式的执行顺序依赖。
from erp.modules.store import manifest as _store_manifest  # noqa: F401,E402
from erp.modules.pricing import manifest as _pricing_manifest  # noqa: F401,E402


def _modules_with_session_scope():
    """所有在模块顶层 import 了 session_scope 的模块。

    这些模块会自己开库会话，绕过 FastAPI 的 get_session 依赖覆盖。测试必须把
    它们的 session_scope 也换掉，否则会直连真实 PostgreSQL 写入假数据。
    """
    from erp.core import database as core_database
    from erp.modules.category import sync as category_sync
    from erp.modules.publish import service as publish_service
    from erp.modules.store import bootstrap as store_bootstrap
    from erp.modules.store import keeper as store_keeper
    from erp.modules.store import service as store_service
    from erp.modules.store import switch_queue as store_switch_queue

    modules = [
        core_database,
        category_sync,
        publish_service,
        store_bootstrap,
        store_keeper,
        store_service,
        store_switch_queue,
    ]

    # erp.main 的发布轮询是启动时的后台 daemon 线程，也会自开 session_scope。
    # 导入它可能触发较重的初始化，故放在最后并容错。
    try:
        from erp import main as erp_main

        modules.append(erp_main)
    except Exception:  # noqa: BLE001 - 导入失败不应让整个夹具崩掉
        pass

    return modules


@pytest.fixture(autouse=True)
def _isolate_media_hosting(monkeypatch):
    """隔离开发机 .env 里的图片托管配置。

    测试不应因为本机配置了自建图库/七牛而改变行为：否则 base64 图会被上传到
    真实远端，公网 CDN 图也会被转存，断言和测试数据都会泄漏到外部。需要验证
    某个存储分支的用例，在自己的 monkeypatch 里显式覆盖即可。
    """
    for name in (
        "IMAGE_BASE_URL",
        "MEDIA_UPLOAD_URL",
        "MEDIA_PUBLIC_BASE",
        "QINIU_ACCESS_KEY",
        "QINIU_SECRET_KEY",
        "QINIU_BUCKET",
        "QINIU_DOMAIN",
    ):
        monkeypatch.setattr(core_config, name, "", raising=False)
    monkeypatch.setattr(core_config, "OBJECT_STORAGE_TYPE", "local", raising=False)


@pytest.fixture()
def api_env(tmp_path, monkeypatch):
    """内存 SQLite + 依赖覆盖的测试环境（仅单元测试，运行库仍是 PG）。

    返回 {"client": TestClient, "factory": sessionmaker}；
    需要直接造数据的测试用 db_session 夹具（与 client 共库）。
    """
    # 内存库必须用 StaticPool 共享单连接，否则每个连接各是一个空库
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    # 图片落盘目录指向临时目录，避免污染 data/gallery
    monkeypatch.setattr(media_service, "GALLERY_DIR", tmp_path)

    # 把各模块直接调用的 session_scope 也指向内存库。
    #
    # 这些函数是「模块内自己开库会话」的入口，不走 FastAPI 的 get_session
    # 依赖覆盖，因此默认会连真实 PostgreSQL：测试一旦调它们就会把假数据写进
    # 运行库（已实际发生过一次——某个用例把 fixture 里的 sc_company_id
    # 写进了生产库的 ozon_seller_shops）。这里统一重定向，从根上堵住。
    @contextmanager
    def _scoped_to_memory():
        session = factory()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    for module in _modules_with_session_scope():
        if hasattr(module, "session_scope"):
            monkeypatch.setattr(module, "session_scope", _scoped_to_memory, raising=False)

    def override_get_session():
        session = factory()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    app = FastAPI()
    # media / pricing 从 manifest 取：那里把旧路径兼容别名与主路由合并，
    # 直接 import router 会漏掉 /api/image_proxy、/api/config/pricing 等
    # 存量前端依赖的路径。
    from erp.modules.media.manifest import module as media_module  # noqa: E402
    from erp.modules.pricing.manifest import module as pricing_module  # noqa: E402

    app.include_router(media_module.router)
    app.include_router(pricing_module.router)
    app.include_router(category_router)
    app.include_router(store_router)
    app.include_router(online_products_router)
    app.include_router(catalog_router)
    app.include_router(publish_router)
    app.include_router(auth_router)
    app.include_router(ai_router)
    app.include_router(dashboard_router)
    app.include_router(system_router)
    app.include_router(orders_router)
    app.include_router(content_optimizer_router)
    app.include_router(rich_content_router)
    app.dependency_overrides[get_session] = override_get_session
    with TestClient(app) as client:
        yield {"client": client, "factory": factory}


@pytest.fixture()
def api_client(api_env):
    return api_env["client"]


@pytest.fixture()
def db_session(api_env) -> Session:
    """与 api_client 共享同一内存库的会话，用于测试造数。"""
    session = api_env["factory"]()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
