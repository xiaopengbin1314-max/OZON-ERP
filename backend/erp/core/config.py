"""GeekOzon ERP 新底盘配置：路径、环境变量。

只服务新 FastAPI 底盘（backend/erp/），不读取旧 Flask 的 config.py。
数据库等敏感配置来自 backend/.env（不入 git）。
"""
from __future__ import annotations

import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2]          # backend/
REPO_ROOT = BACKEND_DIR.parent                             # geekozon-erp/
DATA_DIR = BACKEND_DIR / "data"
GALLERY_DIR = DATA_DIR / "gallery"
UPLOAD_DIR = DATA_DIR / "uploads"
FRONTEND_DIST_DIR = REPO_ROOT / "frontend-vue" / "dist"


def _load_env_file() -> None:
    env_path = BACKEND_DIR / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_env_file()

for _dir in (DATA_DIR, GALLERY_DIR, UPLOAD_DIR):
    _dir.mkdir(parents=True, exist_ok=True)

DATABASE_URL_ENV = "GEEKOZON_DATABASE_URL"
SCHEMA_NAME = "geekozon"
API_HOST = os.getenv("GEEKOZON_API_HOST", "127.0.0.1")
API_PORT = int(os.getenv("GEEKOZON_API_PORT", "5001"))
APP_NAME = "GeekOzon ERP"
APP_VERSION = "1.0.0-api"

# 图片托管：发布时商品图必须能被 Ozon 服务器访问，公网 CDN 图可直接引用，
# 其余（base64/内网图）转存到本地 uploads；配置 IMAGE_BASE_URL 或七牛云后
# 所有图片都转存到自有托管。
IMAGE_BASE_URL = os.getenv("IMAGE_BASE_URL", "").strip()
MAX_IMAGE_SIZE = 10 * 1024 * 1024
OBJECT_STORAGE_TYPE = os.getenv("OBJECT_STORAGE_TYPE", "local").strip().lower()
QINIU_ACCESS_KEY = os.getenv("QINIU_ACCESS_KEY", "").strip()
QINIU_SECRET_KEY = os.getenv("QINIU_SECRET_KEY", "").strip()
QINIU_BUCKET = os.getenv("QINIU_BUCKET", "").strip()
QINIU_DOMAIN = os.getenv("QINIU_DOMAIN", "").strip()
# 自建图库/对象站：把文件推到对方提供的上传地址，再按公开域名拼直链。
# MEDIA_UPLOAD_URL 支持 {filename} 占位（WebDAV 目录式 PUT）或作为固定上传接口。
MEDIA_UPLOAD_URL = os.getenv("MEDIA_UPLOAD_URL", "").strip()
MEDIA_UPLOAD_METHOD = os.getenv("MEDIA_UPLOAD_METHOD", "PUT").strip().upper()
MEDIA_UPLOAD_TOKEN = os.getenv("MEDIA_UPLOAD_TOKEN", "").strip()
MEDIA_UPLOAD_FIELD = os.getenv("MEDIA_UPLOAD_FIELD", "file").strip() or "file"
# 鉴权头形态：默认 Authorization: Bearer <token>；对方要 X-Upload-Token 这类
# 自定义头时，把 MEDIA_UPLOAD_TOKEN_HEADER 改成头名、TOKEN_PREFIX 置空即可。
MEDIA_UPLOAD_TOKEN_HEADER = os.getenv("MEDIA_UPLOAD_TOKEN_HEADER", "Authorization").strip() or "Authorization"
MEDIA_UPLOAD_TOKEN_PREFIX = os.getenv("MEDIA_UPLOAD_TOKEN_PREFIX", "Bearer ").strip() if os.getenv("MEDIA_UPLOAD_TOKEN_PREFIX") is not None else "Bearer "
# 固定上传接口的附加查询串（如 obj 前缀 prefix=goods），原样拼到 URL 后面。
MEDIA_UPLOAD_QUERY = os.getenv("MEDIA_UPLOAD_QUERY", "").strip()
MEDIA_PUBLIC_BASE = os.getenv("MEDIA_PUBLIC_BASE", "").strip()
PUBLIC_CDN_DOMAINS = ("alicdn.com", "taobaocdn.com", "tbcdn.cn", "ozoncdn.ru")


def database_url() -> str:
    """PostgreSQL 连接串。新底盘不提供 SQLite/JSON 文件回退。"""
    url = os.getenv(DATABASE_URL_ENV, "").strip()
    if not url:
        raise RuntimeError(
            f"未配置 {DATABASE_URL_ENV}（PostgreSQL 连接串），请在 backend/.env 中设置"
        )
    if url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    if not url.startswith("postgresql+psycopg://"):
        raise RuntimeError(f"{DATABASE_URL_ENV} 必须是 PostgreSQL 连接串")
    return url


def secret_key() -> str:
    """应用密钥：用于敏感字段（Ozon API Key）可逆加密。

    优先读 GEEKOZON_SECRET_KEY / SECRET_KEY 环境变量；都没有时生成随机密钥并
    持久化写入 backend/.env——加密数据必须用同一密钥才能解密，因此不能每次
    启动随机（旧版随机生成的行为会导致历史密文失效）。
    """
    secret = os.getenv("GEEKOZON_SECRET_KEY", "").strip() or os.getenv("SECRET_KEY", "").strip()
    if secret:
        return secret

    import secrets as _secrets

    generated = _secrets.token_hex(32)
    env_path = BACKEND_DIR / ".env"
    try:
        prefix = "" if not env_path.exists() or env_path.read_text(encoding="utf-8").endswith("\n") else "\n"
        with open(env_path, "a", encoding="utf-8") as handle:
            handle.write(f"{prefix}GEEKOZON_SECRET_KEY={generated}\n")
        print("[安全] 已生成 GEEKOZON_SECRET_KEY 并写入 backend/.env")
    except OSError:
        print("[安全警告] GEEKOZON_SECRET_KEY 未持久化，重启后已加密数据将无法解密")
    os.environ["GEEKOZON_SECRET_KEY"] = generated
    return generated
