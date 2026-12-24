"""Keep SQLite from recycling a Telegram account ID after deletion."""
from sqlalchemy import MetaData, Table, func, inspect, select
from sqlalchemy.schema import CreateTable

from db.models import Account, Base, ScheduledTask


def _legacy_accounts(conn):
    sql = conn.exec_driver_sql(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='accounts'"
    ).scalar()
    return bool(sql and "AUTOINCREMENT" not in sql.upper())


def needs_account_id_upgrade(bind):
    if bind.dialect.name != "sqlite":
        return False
    with bind.connect() as conn:
        return _legacy_accounts(conn)


def _last_referenced_id(conn):
    # A deleted high ID can still occur in private history, notification
    # settings, etc. Do not attach those rows to the next fresh login.
    existing = set(inspect(conn).get_table_names())
    last_id = conn.scalar(select(func.max(Account.id))) or 0
    for table in Base.metadata.tables.values():
        if table.name in existing and "account_id" in table.c:
            last_id = max(last_id, conn.scalar(select(func.max(table.c.account_id))) or 0)
    if ScheduledTask.__tablename__ in existing:
        for config in conn.scalars(select(ScheduledTask.clone_config)):
            if config:
                last_id = max(last_id, int(config.get("settings", {}).get("account_id") or 0))
    return last_id


def upgrade_account_ids(bind):
    """Called by init_db only after backup, schema completion and ownership checks."""
    with bind.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        if not _legacy_accounts(conn):
            return
        last_id = _last_referenced_id(conn)
        # Reflect the installed columns/defaults and keep the original indexes
        # and triggers. Never reuse or drop a pre-existing staging table.
        existing = Table("accounts", MetaData(), autoload_with=conn, sqlite_autoincrement=True)
        replacement = existing.to_metadata(MetaData(), name="accounts_with_sequence")
        objects = conn.exec_driver_sql(
            "SELECT sql FROM sqlite_master WHERE tbl_name='accounts' "
            "AND type IN ('index', 'trigger') AND sql IS NOT NULL"
        ).scalars().all()
        conn.execute(CreateTable(replacement))
        conn.exec_driver_sql("INSERT INTO accounts_with_sequence SELECT * FROM accounts")
        row_count = conn.scalar(select(func.count()).select_from(existing))
        if conn.scalar(select(func.count()).select_from(replacement)) != row_count:
            raise RuntimeError("账号迁移记录数不符")
        conn.exec_driver_sql("DROP TABLE accounts")
        conn.exec_driver_sql("ALTER TABLE accounts_with_sequence RENAME TO accounts")
        for sql in objects:
            conn.exec_driver_sql(sql)
        # SQLite creates the sequence row even for an empty INSERT ... SELECT.
        conn.exec_driver_sql("UPDATE sqlite_sequence SET seq=? WHERE name='accounts'", (last_id,))
        if conn.exec_driver_sql("SELECT seq FROM sqlite_sequence WHERE name='accounts'").scalar() != last_id:
            raise RuntimeError("账号编号迁移校验失败")
