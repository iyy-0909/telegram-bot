"""Give delivery tasks permanent SQLite identities without discarding historical receipts."""
from sqlalchemy import MetaData, Table, inspect
from sqlalchemy.schema import CreateTable


# All identifiers here are fixed schema names, never user input.
REFERENCES = {
    "clone_tasks": (
        ("sent_messages", "task_id"), ("clone_send_events", "task_id"),
        ("listener_tasks", "clone_task_id"), ("channel_rules", "clone_task_id"),
    ),
    "listener_tasks": (
        ("listener_sent_messages", "listener_task_id"), ("listener_send_events", "task_id"),
    ),
}


def _legacy_tables(conn):
    return [name for name, ddl in conn.exec_driver_sql(
        "SELECT name,sql FROM sqlite_master WHERE type='table' "
        "AND name IN ('clone_tasks','listener_tasks')"
    ) if "AUTOINCREMENT" not in ddl.upper()]


def needs_task_id_upgrade(bind):
    if bind.dialect.name != "sqlite":
        return False
    with bind.connect() as conn:
        return bool(_legacy_tables(conn))


def _high_water_mark(conn, name):
    tables = set(inspect(conn).get_table_names())
    sources = [(name, "id"), *REFERENCES[name], ("task_channel_links", "task_id"),
               ("control_ack_alerts", "task_id")]
    return max(conn.exec_driver_sql(f"SELECT max({key}) FROM {table}").scalar() or 0
               for table, key in sources if table in tables)


def _replace(conn, name):
    last_id = _high_water_mark(conn, name)
    table = Table(name, MetaData(), autoload_with=conn, sqlite_autoincrement=True)
    tmp = name + "_with_sequence"
    replacement = table.to_metadata(MetaData(), name=tmp)
    objects = conn.exec_driver_sql(
        "SELECT sql FROM sqlite_master WHERE tbl_name=? AND type IN ('index','trigger') AND sql IS NOT NULL",
        (name,),
    ).scalars().all()
    conn.execute(CreateTable(replacement))
    conn.exec_driver_sql(f"INSERT INTO {tmp} SELECT * FROM {name}")
    if conn.exec_driver_sql(f"SELECT (SELECT count(*) FROM {tmp}) != (SELECT count(*) FROM {name})").scalar():
        raise RuntimeError("任务编号迁移行数不一致")
    conn.exec_driver_sql(f"DROP TABLE {name}")
    conn.exec_driver_sql(f"ALTER TABLE {tmp} RENAME TO {name}")
    for sql in objects:
        conn.exec_driver_sql(sql)
    conn.exec_driver_sql("UPDATE sqlite_sequence SET seq=? WHERE name=?", (last_id, name))
    if conn.exec_driver_sql("SELECT seq FROM sqlite_sequence WHERE name=?", (name,)).scalar() != last_id:
        raise RuntimeError("任务编号迁移校验失败")


def upgrade_task_ids(bind):
    """Only after init_db has checked the backup, columns and ownership."""
    with bind.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        # The existing task_runtime view must keep pointing at the original names
        # while they are briefly absent inside this transaction.
        previous = conn.exec_driver_sql("PRAGMA legacy_alter_table").scalar()
        conn.exec_driver_sql("PRAGMA legacy_alter_table=ON")
        try:
            for name in _legacy_tables(conn):
                _replace(conn, name)
        finally:
            conn.exec_driver_sql(f"PRAGMA legacy_alter_table={int(previous)}")
        if conn.exec_driver_sql("PRAGMA quick_check").scalar() != "ok":
            raise RuntimeError("任务迁移后数据库校验失败")


def backfill_legacy_limits(bind):
    """Count successful groups, once per album even if it reached several targets."""
    with bind.begin() as conn:
        conn.exec_driver_sql("""
            WITH observations AS (
                SELECT owner_user_id, task_id, source_message_id, grouped_id, 0 AS result
                  FROM sent_messages
                UNION ALL
                SELECT owner_user_id, task_id, source_message_id, grouped_id,
                       CASE WHEN status='success' THEN 1 ELSE -1 END
                  FROM clone_send_events
                 WHERE source_message_id IS NOT NULL
            ), delivered AS (
                SELECT owner_user_id, task_id, CASE
                    WHEN grouped_id IS NULL OR grouped_id='' THEN 'm:' || source_message_id
                    ELSE 'g:' || grouped_id END AS content_group
                  FROM observations
                 GROUP BY owner_user_id, task_id, content_group
                -- Legacy markers include filtered groups. Use a marker alone
                -- only when there are no per-target events left for that group.
                HAVING max(result)=1 OR min(result)=0
            ), counts AS (
                SELECT owner_user_id, task_id, count(*) AS n
                  FROM delivered GROUP BY owner_user_id, task_id
            )
            UPDATE clone_tasks SET clone_delivered_count=coalesce((
                SELECT n FROM counts WHERE counts.owner_user_id=clone_tasks.owner_user_id
                                       AND counts.task_id=clone_tasks.id
            ), 0) WHERE clone_limit_explicit IS NULL AND clone_delivered_count=0
        """)
