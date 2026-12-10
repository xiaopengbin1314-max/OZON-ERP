"""Alembic 迁移环境。

复用 erp.core.database 的引擎（自带 search_path=geekozon），
保证迁移表与业务表都落在 geekozon schema。
"""
from __future__ import annotations

import sys
from logging.config import fileConfig
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from alembic import context  # noqa: E402

from erp.core.config import SCHEMA_NAME, database_url  # noqa: E402
from erp.core.database import Base, engine  # noqa: E402
from erp.modules.media import models as media_models  # noqa: F401,E402
from erp.modules.selection import models as selection_models  # noqa: F401,E402
from erp.modules.template import models as template_models  # noqa: F401,E402
from erp.modules.content_optimizer import models as content_optimizer_models  # noqa: F401,E402
from erp.modules.rich_content import models as rich_content_models  # noqa: F401,E402

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine()
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            # 独立版本表并钉在 geekozon schema：public.alembic_version 属于
            # seller-platform 的迁移链，绝不能读也不能写
            version_table_schema=SCHEMA_NAME,
            version_table="alembic_version_geekozon",
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
