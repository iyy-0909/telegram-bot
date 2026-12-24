"""Add task overview indexes without rewriting or expiring delivery history."""
from sqlalchemy import inspect

from db.models import TASK_EVENT_INDEXES


def missing_indexes(bind):
    inspector = inspect(bind)
    return [
        index for index in TASK_EVENT_INDEXES
        if inspector.has_table(index.table.name)
        and not inspector.has_index(index.table.name, index.name)
    ]


def create_indexes(bind):
    # init_db has already backed up the original file before upgrading columns.
    with bind.begin() as conn:
        for index in missing_indexes(conn):
            index.create(conn, checkfirst=True)


def migrate():
    from init_db import backup_database_if_needed, engine

    if not missing_indexes(engine):
        return None
    backup = backup_database_if_needed(True, True)
    create_indexes(engine)
    return backup


if __name__ == "__main__":
    print("任务统计索引迁移完成，备份文件", migrate() or "无需迁移")
