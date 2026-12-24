"""SQLite read models. Original tables remain authoritative for writes and rollback."""
from sqlalchemy import bindparam, text

from db.crud_managed_channels import require_owner


INDEXES = {
    "ix_channel_owner_group": "my_channels(owner_user_id,group_name,status)",
    "ix_channel_owner_status_id": "my_channels(owner_user_id,status,id)",
    "ix_link_owner_channel_task": "task_channel_links(owner_user_id,my_channel_id,task_type,task_id,role)",
    "ix_submission_owner_channel_bot": "search_bot_channel_submissions(owner_user_id,my_channel_id,search_bot_id,id)",
    "ix_managed_owner_active_chat": "account_managed_channels(owner_user_id,active,chat_id)",
    "ix_managed_owner_account_identity": "account_managed_channels(owner_user_id,account_id,active,telegram_user_id)",
}

VIEWS = {
    "channel_permissions": """
        SELECT owner_user_id,id,can_view_member_count,can_view_creator,
               bot_is_member,bot_is_admin,can_post_messages,can_edit_messages,can_delete_messages,can_manage_topics
        FROM my_channels""",
    "channel_statistics": """
        SELECT c.owner_user_id,c.id,c.last_check_at,c.last_content_at,c.updated_at,
               p.can_view_member_count,p.can_view_creator,
               CASE WHEN p.can_view_member_count THEN c.member_count END AS member_count,
               CASE WHEN p.can_view_creator THEN c.creator_username END AS creator_username
        FROM my_channels c JOIN channel_permissions p ON p.owner_user_id=c.owner_user_id AND p.id=c.id""",
    "task_runtime": """
        SELECT t.owner_user_id,t.id,'listener' AS kind,t.enabled,t.status,t.account_id,t.source_channel,
               t.last_received_at,a.enabled AS account_enabled
        FROM listener_tasks t LEFT JOIN accounts a ON a.owner_user_id=t.owner_user_id AND a.id=t.account_id
        UNION ALL
        SELECT owner_user_id,id,'clone',enabled,status,NULL,NULL,NULL,NULL FROM clone_tasks""",
}

# Store just the newest attempt's id. Review, block and identity changes remain
# visible immediately through the join, even when written outside the ORM.
CURRENT = """CREATE TABLE IF NOT EXISTS channel_collection_current (
    owner_user_id INTEGER NOT NULL, my_channel_id INTEGER NOT NULL,
    search_bot_id INTEGER NOT NULL, submission_id INTEGER NOT NULL,
    PRIMARY KEY (owner_user_id,my_channel_id,search_bot_id)
) WITHOUT ROWID"""
REFRESH_OLD = """
    DELETE FROM channel_collection_current WHERE owner_user_id=OLD.owner_user_id
        AND my_channel_id=OLD.my_channel_id AND search_bot_id=OLD.search_bot_id AND submission_id=OLD.id;
    INSERT OR IGNORE INTO channel_collection_current
        SELECT owner_user_id,my_channel_id,search_bot_id,id FROM search_bot_channel_submissions
        WHERE owner_user_id=OLD.owner_user_id AND my_channel_id=OLD.my_channel_id
        AND search_bot_id=OLD.search_bot_id ORDER BY id DESC LIMIT 1;
"""
REFRESH_NEW = """
    INSERT INTO channel_collection_current VALUES (NEW.owner_user_id,NEW.my_channel_id,NEW.search_bot_id,NEW.id)
    ON CONFLICT(owner_user_id,my_channel_id,search_bot_id) DO UPDATE SET submission_id=excluded.submission_id
    WHERE excluded.submission_id > submission_id;
"""
TRIGGERS = {
    "channel_current_insert": ("INSERT", REFRESH_NEW),
    "channel_current_delete": ("DELETE", REFRESH_OLD),
    "channel_current_move": ("UPDATE OF id,owner_user_id,my_channel_id,search_bot_id", REFRESH_OLD + REFRESH_NEW),
}


def needs_channel_reads(engine):
    if engine.dialect.name != "sqlite":
        return False
    with engine.connect() as conn:
        existing = set(conn.exec_driver_sql("SELECT name FROM sqlite_master").scalars())
    return not (set(INDEXES) | set(VIEWS) | set(TRIGGERS) | {"channel_collection_current"}) <= existing


def install_channel_reads(engine):
    if not needs_channel_reads(engine):
        return
    # init_db backs up existing files first. Transaction includes DDL and backfill.
    with engine.connect() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        try:
            for name, definition in INDEXES.items():
                conn.exec_driver_sql(f"CREATE INDEX IF NOT EXISTS {name} ON {definition}")
            for name, definition in VIEWS.items():
                conn.exec_driver_sql(f"CREATE VIEW IF NOT EXISTS {name} AS {definition}")
            conn.exec_driver_sql(CURRENT)
            for name, (action, body) in TRIGGERS.items():
                conn.exec_driver_sql(f"""CREATE TRIGGER IF NOT EXISTS {name} AFTER {action}
                    ON search_bot_channel_submissions BEGIN {body} END""")
            conn.exec_driver_sql("""INSERT OR REPLACE INTO channel_collection_current
                SELECT owner_user_id,my_channel_id,search_bot_id,max(id)
                FROM search_bot_channel_submissions GROUP BY owner_user_id,my_channel_id,search_bot_id""")
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def runtime_rows(db, ids, kinds):
    # Raw view reads always bind the authenticated tenant, including admin reads.
    return db.execute(text("""
        SELECT l.my_channel_id,l.role,c.status AS channel_status,r.*
        FROM task_channel_links l
        JOIN my_channels c ON c.id=l.my_channel_id AND c.owner_user_id=l.owner_user_id
        JOIN task_runtime r ON r.owner_user_id=l.owner_user_id AND r.kind=l.task_type AND r.id=l.task_id
        WHERE l.owner_user_id=:owner AND l.my_channel_id IN :ids AND l.task_type IN :kinds
    """).bindparams(bindparam("ids", expanding=True), bindparam("kinds", expanding=True)),
        {"owner": require_owner(), "ids": ids, "kinds": kinds}).all()


def collection_rows(db, ids):
    if not ids:
        return {}
    owner = require_owner()
    rows = db.execute(text("""
        SELECT x.my_channel_id,x.search_bot_id,b.username,s.account_id,a.username AS account_username,
               s.manual_account_id,s.review_status,s.collection_status,s.block_status
        FROM channel_collection_current x
        JOIN search_bot_channel_submissions s ON s.owner_user_id=x.owner_user_id AND s.id=x.submission_id
            AND s.my_channel_id=x.my_channel_id AND s.search_bot_id=x.search_bot_id
        LEFT JOIN search_bots b ON b.owner_user_id=x.owner_user_id AND b.id=x.search_bot_id
        LEFT JOIN accounts a ON a.owner_user_id=x.owner_user_id AND a.id=s.account_id
        WHERE x.owner_user_id=:owner AND x.my_channel_id IN :ids ORDER BY x.submission_id DESC
    """).bindparams(bindparam("ids", expanding=True)), {"owner": owner, "ids": ids}).all()
    accounts = {r.account_id for r in rows if r.account_id and r.collection_status == "collected"}
    identities = {}
    if accounts:
        identities = dict(db.execute(text("""
            SELECT account_id,max(telegram_user_id) FROM account_managed_channels
            WHERE owner_user_id=:owner AND active=1 AND telegram_user_id!='' AND account_id IN :accounts
            GROUP BY account_id HAVING count(DISTINCT telegram_user_id)=1
        """).bindparams(bindparam("accounts", expanding=True)), {"owner": owner, "accounts": list(accounts)}).all())
    result = {i: {"collection_status": "未收录", "collected_bots": []} for i in ids}
    for r in rows:
        item = result[r.my_channel_id]
        if r.collection_status == "collected" and r.block_status != "blocked":
            item["collection_status"] = "已收录"
            item["collected_bots"].append(dict(
                search_bot_id=r.search_bot_id, username=r.username or "", account_id=r.account_id,
                account_username=r.account_username or "",
                telegram_user_id=identities.get(r.account_id, "") if r.account_id else r.manual_account_id or "",
            ))
        elif r.review_status == "reviewing" and not item["collected_bots"]:
            item["collection_status"] = "审核中"
    return result
