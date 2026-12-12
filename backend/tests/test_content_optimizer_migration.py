"""The batch/history link is additive and leaves old batch rows intact."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect


def _revision(name):
    path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / f"{name}.py"
    spec = spec_from_file_location(name, path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_optimizer_history_link_upgrade_and_downgrade_preserves_rows():
    db = create_engine("sqlite://")
    with db.begin() as conn, Operations.context(MigrationContext.configure(conn)):
        conn.exec_driver_sql("PRAGMA foreign_keys=ON")
        _revision("0028_content_optimizer").upgrade()
        _revision("0030_optimizer_progress").upgrade()
        conn.exec_driver_sql("INSERT INTO content_optimize_groups(id) VALUES ('old')")
        conn.exec_driver_sql("INSERT INTO content_optimize_items(group_id, product_id, sku, stage) VALUES ('old', 10, 'sku', 'confirming')")
        conn.exec_driver_sql("INSERT INTO content_optimize_records(id) VALUES (1)")

        revision = _revision("0031_optimizer_batch_record")
        revision.upgrade()
        assert conn.exec_driver_sql("SELECT sku, stage, record_id FROM content_optimize_items").one() == ("sku", "confirming", None)
        fk, = [key for key in inspect(conn).get_foreign_keys("content_optimize_items") if key["constrained_columns"] == ["record_id"]]
        assert fk["referred_table"] == "content_optimize_records" and fk["options"]["ondelete"] == "SET NULL"
        conn.exec_driver_sql("UPDATE content_optimize_items SET record_id=1")
        conn.exec_driver_sql("DELETE FROM content_optimize_records WHERE id=1")
        assert conn.exec_driver_sql("SELECT record_id FROM content_optimize_items").scalar_one() is None

        revision.downgrade()
        assert conn.exec_driver_sql("SELECT sku, stage FROM content_optimize_items").one() == ("sku", "confirming")
        assert "record_id" not in {col["name"] for col in inspect(conn).get_columns("content_optimize_items")}