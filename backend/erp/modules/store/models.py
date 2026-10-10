"""店铺与账户 ORM 实体（自旧 SQLite 表迁入 PG geekozon schema）。"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Float, Index, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from ...core.database import Base


class Account(Base):
    """操作员账户（认证体系在收尾阶段接入，先落表）。"""

    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    nickname: Mapped[str] = mapped_column(String(64), default="")
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16), default="operator")
    status: Mapped[str] = mapped_column(String(16), default="active")
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class Store(Base):
    """Ozon 店铺（API 或 Cookie 授权）。"""

    __tablename__ = "stores"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    store_id: Mapped[str] = mapped_column(String(64), unique=True)
    alias: Mapped[str] = mapped_column(String(120), default="")
    currency: Mapped[str] = mapped_column(String(8), default="RUB")
    store_group: Mapped[str] = mapped_column(String(64), default="默认")
    notify_on: Mapped[int] = mapped_column(Integer, default=0)
    auth_type: Mapped[str] = mapped_column(String(16), default="api")
    client_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    api_key: Mapped[str | None] = mapped_column(Text, nullable=True)  # 加密存储
    auth_status: Mapped[str] = mapped_column(String(16), default="pending")
    auth_time: Mapped[str | None] = mapped_column(String(32), nullable=True)
    today_limit: Mapped[int] = mapped_column(Integer, default=0)
    # 店铺运行指标（对应 BCS 店铺管理：密钥过期时间 / 上品额度 / 仓库数 / 余额）。
    # 由店铺自己的 api_key 直连 Ozon 官方接口获取，缓存最近一次结果。
    key_expires_at: Mapped[str | None] = mapped_column(String(16), nullable=True)
    daily_listing_remain: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_listing_remain: Mapped[int | None] = mapped_column(Integer, nullable=True)
    warehouse_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    balance_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    balance_period: Mapped[str | None] = mapped_column(String(64), nullable=True)
    metrics_fetched_at: Mapped[str | None] = mapped_column(String(32), nullable=True)
    metrics_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    account_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    seller_cookies: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class OzonSellerShop(Base):
    """Ozon 卖家多身份池与自动保活实体（Playwright Chromium 持久化沙箱隔离）。

    用于选品阶段二（销量、包装尺寸重量、跟卖数据获取）的卖家 Cookie 自动静默保活与租借分发。
    与普通 Stores 的 API 官方通道严格物理隔离。
    """

    __tablename__ = "ozon_seller_shops"
    __table_args__ = (
        Index("idx_renew", "ck_status", "next_renew_at"),
    )

    id: Mapped[int] = mapped_column(
        Integer().with_variant(BigInteger, "postgresql"), primary_key=True, autoincrement=True
    )
    shop_name: Mapped[str] = mapped_column(String(64), nullable=False)
    client_id: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    api_key: Mapped[str] = mapped_column(String(128), default="")
    warehouse_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # Cookie 与沙箱信息
    cookie_header: Mapped[str | None] = mapped_column(Text, nullable=True)
    storage_state_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    profile_dir: Mapped[str] = mapped_column(String(255), nullable=False)
    proxy_url: Mapped[str | None] = mapped_column(String(128), nullable=True)

    # 登录邮箱（Ozon 验证码登录用；掉线时自动填入并触发接码）
    login_email: Mapped[str | None] = mapped_column(String(160), nullable=True)

    # 状态与健康监控: active(健康) | expired(失效) | renewing(续约中)
    ck_status: Mapped[str] = mapped_column(String(20), default="active")
    consecutive_fails: Mapped[int] = mapped_column(Integer, default=0)
    last_keepalive_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    next_renew_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error_msg: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )
