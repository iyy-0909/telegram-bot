import sqlite3
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote

from db.database import DATABASE_URL, engine
from db.models import SearchBotSubmissionEvent


def sqlite_db_path():
    if not DATABASE_URL.startswith("sqlite:///"):
        raise RuntimeError("该迁移要求先为非 SQLite 数据库完成外部备份")
    raw_path = DATABASE_URL.replace("sqlite:///", "", 1)
    if raw_path in {"", ":memory:"}:
        raise RuntimeError("无法为内存数据库生成迁移前备份")
    return Path(unquote(raw_path))


def backup_database(path):
    if not path.exists():
        raise FileNotFoundError(f"迁移前数据库不存在，拒绝继续：{path}")
    backup_path = path.with_name(
        f"{path.name}.bak_submission_events_{datetime.now():%Y%m%d_%H%M%S}"
    )
    source = sqlite3.connect(str(path))
    destination = sqlite3.connect(str(backup_path))
    try:
        source.backup(destination)
    finally:
        destination.close()
        source.close()
    return backup_path


def main():
    path = sqlite_db_path()
    backup_path = backup_database(path)
    print(f"数据库已备份：{backup_path}")
    SearchBotSubmissionEvent.__table__.create(bind=engine, checkfirst=True)
    print("搜索机器人提交状态历史表迁移完成")


if __name__ == "__main__":
    main()
