"""Keep existing topics and make Bark an opt-in, per-account destination."""
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from sqlalchemy import inspect, text

from db.database import engine


def migrate(bind=engine):
    table = "notification_account_settings"
    inspector = inspect(bind)
    if not inspector.has_table(table):
        return None
    existing = {column["name"] for column in inspector.get_columns(table)}
    additions = {"provider": "ntfy", "bark_key": "", "bark_sound": "", "bark_encryption_key": ""}
    missing = additions.keys() - existing
    if not missing:
        return None
    if bind.dialect.name != "sqlite":
        raise RuntimeError("此迁移仅支持 SQLite，请先为目标数据库建立备份")
    backup = None
    if bind.url.database and bind.url.database != ":memory:":
        path = Path(bind.url.database).resolve()
        backup = path.with_name(f"{path.name}.bak_bark_{datetime.now():%Y%m%d_%H%M%S_%f}")
        with closing(sqlite3.connect(str(path))) as source, closing(sqlite3.connect(str(backup))) as dest:
            source.backup(dest)
    with bind.begin() as conn:
        for name in sorted(missing):
            conn.execute(text(
                f"ALTER TABLE {table} ADD COLUMN {name} VARCHAR NOT NULL DEFAULT '{additions[name]}'"
            ))
    return backup


if __name__ == "__main__":
    backup = migrate()
    print(f"Bark 通知迁移完成；数据库备份：{backup or '无需迁移'}")
