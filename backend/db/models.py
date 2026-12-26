from sqlalchemy import Column
from sqlalchemy import Integer
from sqlalchemy import String
from sqlalchemy import Boolean
from sqlalchemy import Text
from sqlalchemy import DateTime
from sqlalchemy import UniqueConstraint
from sqlalchemy import Index, text
from datetime import datetime
from branding import DEFAULT_FREE_ADVERTISEMENT_TEXT
from db.database import Base
from db.scheduled_request import ScheduledRequest  # noqa: F401 - register with Base.metadata for init_db
from sqlalchemy import JSON

class ChannelRule(Base):
    __tablename__ = "channel_rules"

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    source = Column(String, nullable=False)
    target = Column(String, nullable=False)
    account_id = Column(Integer, default=1)
    enabled = Column(Boolean, default=True)

    keywords = Column(Text, default="[]")
    replace_words = Column(Text, default="{}")
    footer = Column(Text, default="")
    last_message_id = Column(Integer, default=0)

    # 从克隆任务同步过来的监听规则
    clone_task_id = Column(Integer, nullable=True, index=True)

    # 是否删除旧联系方式
    remove_contact_lines = Column(Boolean, default=True)


class Account(Base):
    __tablename__ = "accounts"
    __table_args__ = (
        UniqueConstraint(
            "owner_user_id",
            "session_path",
            name="uq_account_owner_session_path",
        ),
        # Runtime clients and retained message history reference this ID.
        {"sqlite_autoincrement": True},
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    name = Column(String, nullable=False)
    username = Column(String, default="")
    phone = Column(String, default="")
    session_path = Column(String, nullable=False)
    proxy = Column(String, default="")
    enabled = Column(Boolean, default=True)
    is_default = Column(Boolean, default=False)
    remark = Column(Text, default="")
    greeting_enabled = Column(Boolean, default=False)
    greeting_message = Column(Text, default="")
    greeting_messages = Column(JSON, nullable=True)
    away_enabled = Column(Boolean, default=False)
    away_is_html = Column(Boolean, default=False, server_default="0", nullable=False)
    away_message = Column(Text, default="")
    business_start_time = Column(String, default="09:00")
    business_end_time = Column(String, default="18:00")
    away_repeat_hours = Column(Integer, default=12)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class AccountAutoReplyState(Base):
    __tablename__ = "account_auto_reply_states"
    __table_args__ = (
        UniqueConstraint("account_id", "telegram_user_id", name="uq_account_auto_reply_peer"),
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    account_id = Column(Integer, nullable=False, index=True)
    telegram_user_id = Column(String, nullable=False, index=True)
    greeting_sent_at = Column(DateTime, nullable=True)
    greeting_progress = Column(JSON, nullable=True)
    away_sent_at = Column(DateTime, nullable=True)
    last_incoming_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class InboxPushSubscription(Base):
    __tablename__ = "inbox_push_subscriptions"
    __table_args__ = (UniqueConstraint("account_id", "endpoint_hash"),)

    id = Column(Integer, primary_key=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    account_id = Column(Integer, nullable=False, index=True)
    session_id = Column(Integer, nullable=False)
    endpoint_hash = Column(String(64), nullable=False)
    endpoint = Column(Text, nullable=False)
    p256dh = Column(String, nullable=False)
    auth = Column(String, nullable=False)
    seen_message_id = Column(Integer, nullable=False, default=0)
    seen_peer_id = Column(Integer, nullable=False, default=0)


class AccountPrivatePeer(Base):
    """A private Telegram dialog belonging to one managed user account."""

    __tablename__ = "account_private_peers"
    __table_args__ = (
        UniqueConstraint("account_id", "telegram_user_id", name="uq_account_private_peer"),
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    account_id = Column(Integer, nullable=False, index=True)
    telegram_user_id = Column(String, nullable=False, index=True)
    username = Column(String, default="")
    first_name = Column(String, default="")
    last_name = Column(String, default="")
    display_name = Column(String, default="")
    unread_count = Column(Integer, default=0)
    last_message_text = Column(Text, default="")
    last_message_at = Column(DateTime, nullable=True, index=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class AccountPrivateMessage(Base):
    """A private Telegram message with optional media metadata."""

    __tablename__ = "account_private_messages"
    __table_args__ = (
        UniqueConstraint("account_id", "telegram_message_id", name="uq_account_private_message"),
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    account_id = Column(Integer, nullable=False, index=True)
    peer_id = Column(Integer, nullable=False, index=True)
    telegram_user_id = Column(String, nullable=False, index=True)
    telegram_message_id = Column(Integer, nullable=False, index=True)
    direction = Column(String, nullable=False, default="incoming")
    # Withhold retracted messages from new AI drafts without deleting history.
    ai_excluded = Column(Boolean, nullable=True)
    # NULL on legacy rows, False for a new history-only row, True after a live event.
    live_received = Column(Boolean, nullable=True)
    telegram_edited_at = Column(DateTime, nullable=True)
    text = Column(Text, default="")
    sender_name = Column(String, default="")
    media_type = Column(String, default="")
    media_name = Column(String, default="")
    media_mime_type = Column(String, default="")
    media_size = Column(Integer, nullable=True)
    media_width = Column(Integer, nullable=True)
    media_height = Column(Integer, nullable=True)
    media_duration = Column(Integer, nullable=True)
    media_path = Column(Text, default="")
    sent_at = Column(DateTime, nullable=True, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)


class NotificationAccountSetting(Base):
    __tablename__ = "notification_account_settings"

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    account_id = Column(Integer, nullable=False, unique=True, index=True)
    ntfy_url = Column(Text, default="")
    provider = Column(String, default="ntfy", nullable=False)
    bark_key = Column(String, default="", nullable=False)
    bark_sound = Column(String, default="", nullable=False)
    bark_encryption_key = Column(String, default="", nullable=False)
    title_template = Column(Text, default="", nullable=False)
    body_template = Column(Text, default="", nullable=False)
    filters_json = Column(Text, default="{}", nullable=False)
    enabled = Column(Boolean, default=False)
    last_test_status = Column(String, default="")
    last_test_message = Column(Text, default="")
    last_test_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class CloneTask(Base):
    __tablename__ = "clone_tasks"
    __table_args__ = {"sqlite_autoincrement": True}

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)

    name = Column(String, nullable=False)
    source_channel = Column(String, nullable=False)
    target_channels = Column(Text, default="[]")

    account_id = Column(Integer, default=1)
    bot_id = Column(Integer, nullable=True, index=True)

    # idle / running / paused / stopped / done / error
    status = Column(String, default="idle")


    enable_listener = Column(Boolean, default=False)
    
    last_message_id = Column(Integer, default=0)
    clone_limit = Column(Integer, default=100)
    # A legacy 100 was also written by clients without a quantity control.
    clone_limit_explicit = Column(Boolean, nullable=True)
    clone_delivered_count = Column(Integer, default=0, nullable=False)
    filter_dates_holidays = Column(Boolean, default=False, nullable=False)
    start_message_url = Column(Text, default="")
    end_message_url = Column(Text, default="")

    single_delay = Column(Integer, default=3)
    album_delay = Column(Integer, default=8)
    target_delay = Column(Integer, default=2)

    blocked_keywords = Column(Text, default="[]")
    replace_words = Column(Text, default="{}")
    footer = Column(Text, default="")
    remove_contact_lines = Column(Boolean, default=True)
    filter_qr_code = Column(Boolean, default=True)
    filter_chat_screenshot = Column(Boolean, default=False, nullable=False)
    video_watermark = Column(JSON, nullable=True)
    ai_rewrite_enabled = Column(Boolean, default=False)
    ai_rewrite_provider = Column(String, default="grok")
    ai_rewrite_model = Column(String, default="")
    ai_rewrite_prompt = Column(Text, default="")
    ai_prompt_template_id = Column(Integer, nullable=True, index=True)
    ai_prompt_mode = Column(String, default="auto", nullable=False)
    ai_rewrite_max_chars = Column(Integer, default=800)
    ai_rewrite_ratio = Column(Integer, default=70)
    ai_rewrite_failure_mode = Column(String, default="fallback")
    enabled = Column(Boolean, default=True)

    use_random_head = Column(Boolean, default=False)
    use_random_body = Column(Boolean, default=False)
    use_random_footer = Column(Boolean, default=False)
    footer_leading_blank_line = Column(Boolean, default=True)
    selected_head_template_group_id = Column(Integer, nullable=True)
    selected_body_template_group_id = Column(Integer, nullable=True)
    selected_footer_template_group_id = Column(Integer, nullable=True)
    selected_filter_template_group_id = Column(Integer, nullable=True)
    selected_link_template_group_id = Column(Integer, nullable=True)
    selected_contact_template_group_id = Column(Integer, nullable=True)
    selected_head_template_id = Column(Integer, nullable=True)
    selected_body_template_id = Column(Integer, nullable=True)
    selected_footer_template_id = Column(Integer, nullable=True)


class ContentTemplate(Base):
    """内容模板规则"""

    __tablename__ = "content_templates"

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    parent_id = Column(Integer, nullable=True, index=True)
    name = Column(String, default="")
    type = Column(String, nullable=False, index=True)
    content = Column(Text, default="")
    enabled = Column(Boolean, default=True)
    weight = Column(Integer, default=1)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow)


class SentMessage(Base):
    """已发送消息去重表"""

    __tablename__ = "sent_messages"

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)

    task_id = Column(Integer, index=True, nullable=False)
    source_message_id = Column(Integer, index=True, nullable=False)

    # 当前数据库里 grouped_id 是旧字段，不要加 target_channel/message_type
    # 用 String 更稳，因为 Telegram grouped_id 很长，只做去重，不做数学计算
    grouped_id = Column(String, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)


class ListenerTask(Base):
    """实时监听任务"""

    __tablename__ = "listener_tasks"
    __table_args__ = {"sqlite_autoincrement": True}

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)

    name = Column(String, nullable=False)
    source_channel = Column(String, nullable=False, index=True)
    target_channels = Column(Text, default="[]")
    account_id = Column(Integer, default=1, index=True)
    bot_id = Column(Integer, nullable=True, index=True)

    enabled = Column(Boolean, default=True)
    status = Column(String, default="stopped")

    blocked_keywords = Column(Text, default="[]")
    listen_required_keywords = Column(Text, default="[]")
    replace_words = Column(Text, default="{}")
    footer = Column(Text, default="")
    remove_contact_lines = Column(Boolean, default=True)
    filter_qr_code = Column(Boolean, default=True)
    filter_chat_screenshot = Column(Boolean, default=False, nullable=False)
    video_watermark = Column(JSON, nullable=True)
    ai_rewrite_enabled = Column(Boolean, default=False)
    ai_rewrite_provider = Column(String, default="grok")
    ai_rewrite_model = Column(String, default="")
    ai_rewrite_prompt = Column(Text, default="")
    ai_prompt_template_id = Column(Integer, nullable=True, index=True)
    ai_prompt_mode = Column(String, default="auto", nullable=False)
    ai_rewrite_max_chars = Column(Integer, default=800)
    ai_rewrite_ratio = Column(Integer, default=70)
    ai_rewrite_failure_mode = Column(String, default="fallback")
    use_random_head = Column(Boolean, default=False)
    use_random_body = Column(Boolean, default=False)
    use_random_footer = Column(Boolean, default=False)
    footer_leading_blank_line = Column(Boolean, default=True)
    selected_head_template_group_id = Column(Integer, nullable=True)
    selected_body_template_group_id = Column(Integer, nullable=True)
    selected_footer_template_group_id = Column(Integer, nullable=True)
    selected_filter_template_group_id = Column(Integer, nullable=True)
    selected_link_template_group_id = Column(Integer, nullable=True)
    selected_contact_template_group_id = Column(Integer, nullable=True)
    selected_head_template_id = Column(Integer, nullable=True)
    selected_body_template_id = Column(Integer, nullable=True)
    selected_footer_template_id = Column(Integer, nullable=True)

    album_wait_seconds = Column(Integer, default=3)
    last_error = Column(Text, default="")
    last_received_at = Column(DateTime, nullable=True)
    clone_task_id = Column(Integer, nullable=True, index=True)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow)


class ListenerSentMessage(Base):
    """监听任务按目标频道去重"""

    __tablename__ = "listener_sent_messages"

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)

    listener_task_id = Column(Integer, index=True, nullable=False)
    target_channel = Column(String, index=True, nullable=False)
    source_message_id = Column(Integer, index=True, nullable=False)
    grouped_id = Column(String, nullable=True, index=True)

    created_at = Column(DateTime, default=datetime.utcnow)


class CloneSendEvent(Base):
    """Clone task send cache, only latest rows are kept by CRUD."""

    __tablename__ = "clone_send_events"

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    time = Column(String, default="")
    task_id = Column(Integer, index=True, nullable=True)
    target = Column(String, default="", index=True)
    source_message_id = Column(Integer, nullable=True, index=True)
    album_source_ids = Column(Text, default="")
    target_chat_id = Column(String, default="", index=True)
    target_message_id = Column(Integer, nullable=True, index=True)
    grouped_id = Column(String, nullable=True)
    source_message_url = Column(Text, default="")
    target_message_url = Column(Text, default="")
    event_type = Column(String, default="success", index=True)
    status = Column(String, default="success", index=True)
    message = Column(Text, default="")
    error = Column(Text, default="")
    message_type = Column(String, default="", index=True)
    text = Column(Text, default="")
    caption = Column(Text, default="")
    bot_id = Column(Integer, nullable=True, index=True)
    bot_name = Column(String, default="")
    created_at = Column(DateTime, default=datetime.utcnow, index=True)


class ListenerSendEvent(Base):
    """Listener task send cache, only latest rows are kept by CRUD."""

    __tablename__ = "listener_send_events"

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    time = Column(String, default="")
    task_id = Column(Integer, index=True, nullable=True)
    task_name = Column(String, default="")
    event_type = Column(String, default="success", index=True)
    source_channel = Column(String, default="", index=True)
    target = Column(String, default="", index=True)
    target_chat_id = Column(String, default="", index=True)
    account_id = Column(Integer, nullable=True, index=True)
    account_name = Column(String, default="")
    source_message_id = Column(Integer, nullable=True, index=True)
    album_source_ids = Column(Text, default="")
    target_message_id = Column(Integer, nullable=True, index=True)
    grouped_id = Column(String, nullable=True)
    source_message_url = Column(Text, default="")
    target_message_url = Column(Text, default="")
    message_type = Column(String, default="", index=True)
    text = Column(Text, default="")
    caption = Column(Text, default="")
    status = Column(String, default="success", index=True)
    message = Column(Text, default="")
    error = Column(Text, default="")
    bot_id = Column(Integer, nullable=True)
    bot_name = Column(String, default="")
    created_at = Column(DateTime, default=datetime.utcnow, index=True)


# Equality columns first. SQLite can scan the time/id suffix backwards for
# the newest event and count today's event types without reading message bodies.
TASK_EVENT_INDEXES = (
    Index("ix_clone_events_overview", CloneSendEvent.owner_user_id,
          CloneSendEvent.task_id, CloneSendEvent.created_at, CloneSendEvent.id,
          CloneSendEvent.event_type),
    Index("ix_listener_events_overview", ListenerSendEvent.owner_user_id,
          ListenerSendEvent.task_id, ListenerSendEvent.source_channel,
          ListenerSendEvent.created_at, ListenerSendEvent.id, ListenerSendEvent.event_type),
)


class BulkReplaceJob(Base):
    __tablename__ = "bulk_replace_jobs"

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    old_text = Column(Text, default="")
    new_text = Column(Text, default="")
    channel_ids = Column(Text, default="[]")
    message_type = Column(String, default="all", index=True)
    source_type = Column(String, default="all", index=True)
    status = Column(String, default="pending", index=True)
    total_count = Column(Integer, default=0)
    success_count = Column(Integer, default=0)
    failed_count = Column(Integer, default=0)
    skipped_count = Column(Integer, default=0)
    created_by = Column(String, default="")
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    updated_at = Column(DateTime, default=datetime.utcnow)


class BulkReplaceJobItem(Base):
    __tablename__ = "bulk_replace_job_items"

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    job_id = Column(Integer, index=True, nullable=False)
    source_type = Column(String, default="", index=True)
    source_record_id = Column(Integer, index=True, nullable=False)
    target_chat_id = Column(String, default="", index=True)
    target_message_id = Column(Integer, nullable=True, index=True)
    message_type = Column(String, default="", index=True)
    original_text = Column(Text, default="")
    replaced_text = Column(Text, default="")
    status = Column(String, default="pending", index=True)
    error_message = Column(Text, default="")
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    updated_at = Column(DateTime, default=datetime.utcnow)


class ControlCommandLog(Base):
    __tablename__ = "control_command_logs"

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    chat_id = Column(String, default="", index=True)
    message_id = Column(Integer, nullable=True, index=True)
    user_id = Column(String, default="", index=True)
    username = Column(String, default="")
    command = Column(String, default="", index=True)
    raw_text = Column(Text, default="")
    parsed_args = Column(Text, default="")
    status = Column(String, default="received", index=True)
    result_message = Column(Text, default="")
    error_message = Column(Text, default="")
    created_at = Column(DateTime, default=datetime.utcnow, index=True)


class BotAccount(Base):
    """官方 Bot 分发账号"""

    __tablename__ = "bot_accounts"

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)

    name = Column(String, nullable=False)
    token = Column(Text, nullable=False)
    username = Column(String, default="")
    bot_link = Column(String, default="")

    enabled = Column(Boolean, default=True)
    remark = Column(Text, default="")
    last_error = Column(Text, default="")

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow)


class TargetBotBinding(Base):
    """目标频道绑定 Bot"""

    __tablename__ = "target_bot_bindings"

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)

    target_channel = Column(String, nullable=False, index=True)
    bot_id = Column(Integer, nullable=False, index=True)

    enabled = Column(Boolean, default=True)
    remark = Column(Text, default="")

    created_at = Column(DateTime, default=datetime.utcnow)


class MyChannel(Base):
    """Managed target channel."""

    __tablename__ = "my_channels"

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    title = Column(String, default="")
    username = Column(String, default="", index=True)
    chat_id = Column(String, default="", index=True)
    channel_type = Column(String, default="")
    group_name = Column(String, default="", index=True)
    tags = Column(Text, default="[]")
    bot_id = Column(Integer, nullable=True, index=True)
    status = Column(String, default="enabled", index=True)
    clone_status = Column(String, default="", index=True)
    delivery_status = Column(String, default="")
    collection_status = Column(String, default="")
    is_default = Column(Boolean, default=False)
    remark = Column(Text, default="")

    bot_is_member = Column(Boolean, default=False)
    bot_is_admin = Column(Boolean, default=False)
    can_post_messages = Column(Boolean, default=False)
    can_edit_messages = Column(Boolean, default=False)
    can_delete_messages = Column(Boolean, default=False)
    can_manage_topics = Column(Boolean, default=False)
    member_count = Column(Integer, nullable=True)
    can_view_member_count = Column(Boolean, default=False)
    creator_user_id = Column(String, default="")
    creator_username = Column(String, default="")
    creator_name = Column(String, default="")
    can_view_creator = Column(Boolean, default=False)

    last_content_at = Column(DateTime, nullable=True)
    last_check_at = Column(DateTime, nullable=True)
    last_error = Column(Text, default="")
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow)


class DouyinDelivery(Base):
    """One durable claim per confirmed publication. No captions or media stored."""
    __tablename__ = "douyin_deliveries"

    __table_args__ = (UniqueConstraint("owner_user_id", "request_id"),)
    id = Column(Integer, primary_key=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    request_id = Column(String(32), nullable=False)
    fingerprint = Column(String(64), nullable=False)
    # Store only the masked label as it was at confirmation. Older receipts
    # predate this field and cannot be attributed to a current channel safely.
    target_summary = Column(String(64), nullable=True)
    status = Column(String(16), nullable=False)
    message_id = Column(Integer)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class ScheduledTask(Base):
    """Text post or single-post clone. All persisted instants are UTC, wall times are Beijing time."""

    __tablename__ = "scheduled_tasks"
    __table_args__ = (
        Index("ix_scheduled_due", "status", "next_run_at"),
        {"sqlite_autoincrement": True},
    )

    id = Column(Integer, primary_key=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    my_channel_id = Column(Integer, nullable=False, index=True)
    target_channel = Column(String, nullable=False)
    delivery_binding = Column(String(64), nullable=True)
    content_is_html = Column(Boolean, default=False, server_default="0", nullable=False)
    content = Column(Text, nullable=False)
    buttons = Column(JSON, nullable=False, default=list)
    # init_db adds the nullable column after backing up and verifying the SQLite file.
    video = Column(JSON(none_as_null=True), nullable=True)
    clone_config = Column(JSON, nullable=True)
    repeat = Column(String(8), nullable=False)
    interval_minutes = Column(Integer, nullable=True)
    schedule_date = Column(String(10), nullable=False)
    send_time = Column(String(5), nullable=False)
    end_time = Column(String(5))
    status = Column(String(16), nullable=False, default="pending")
    next_run_at = Column(DateTime)
    claimed_at = Column(DateTime)
    last_run_at = Column(DateTime)
    last_status = Column(String(16))
    last_error = Column(Text, nullable=False, default="")
    last_message_id = Column(Integer)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class TaskChannelLink(Base):
    """Stable link between a task and one of its source or target channels."""

    __tablename__ = "task_channel_links"
    __table_args__ = (
        UniqueConstraint(
            "owner_user_id", "task_type", "task_id", "my_channel_id", "role",
            name="uq_task_channel_link",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    task_type = Column(String, nullable=False, index=True)
    task_id = Column(Integer, nullable=False, index=True)
    my_channel_id = Column(Integer, nullable=False, index=True)
    role = Column(String, nullable=False)
    channel_value = Column(String, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class AccountChannelSync(Base):
    """Last complete managed-channel scan for an owner's Telegram account."""
    __tablename__ = "account_channel_syncs"
    __table_args__ = (UniqueConstraint("owner_user_id", "account_id", name="uq_account_channel_sync"),)

    id = Column(Integer, primary_key=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    account_id = Column(Integer, nullable=False, index=True)
    last_attempt_at = Column(DateTime, nullable=True)
    last_success_at = Column(DateTime, nullable=True)
    last_error = Column(Text, default="")


class AccountManagedChannel(Base):
    """Per-account channel roles; discovery does not automatically import targets."""
    __tablename__ = "account_managed_channels"
    __table_args__ = (UniqueConstraint("owner_user_id", "account_id", "chat_id", name="uq_account_managed_channel"),)

    id = Column(Integer, primary_key=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    account_id = Column(Integer, nullable=False, index=True)
    chat_id = Column(String, nullable=False, index=True)
    title = Column(String, default="")
    username = Column(String, default="")
    telegram_user_id = Column(String, default="")
    role = Column(String, nullable=False)
    rights_json = Column(Text, default="{}")
    active = Column(Boolean, default=True)
    checked_at = Column(DateTime, nullable=False)


class SearchBot(Base):
    """Telegram search bot managed by an operations group."""

    __tablename__ = "search_bots"

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    name = Column(String, nullable=False)
    username = Column(String, nullable=False, index=True)
    bot_link = Column(String, default="")
    group_name = Column(String, default="", index=True)
    account_id = Column(Integer, nullable=True, index=True)
    monthly_active_users = Column(Integer, nullable=True)
    status = Column(String, default="enabled", index=True)
    submit_template = Column(Text, default="{{channel_link}}")
    remark = Column(Text, default="")
    last_check_at = Column(DateTime, nullable=True)
    last_error = Column(Text, default="")
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow)


class SearchBotChannelSubmission(Base):
    """Immutable submission attempt plus its latest review result."""

    __tablename__ = "search_bot_channel_submissions"

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    search_bot_id = Column(Integer, nullable=False, index=True)
    my_channel_id = Column(Integer, nullable=False, index=True)
    account_id = Column(Integer, nullable=True, index=True)
    manual_account_id = Column(String, default="")
    submit_status = Column(String, default="queued", index=True)
    review_status = Column(String, default="unknown", index=True)
    collection_status = Column(String, default="unknown", index=True)
    block_status = Column(String, default="unknown", index=True)
    is_current = Column(Boolean, default=False, index=True)
    submitted_text = Column(Text, default="")
    admin_rights_json = Column(Text, default="{}")
    applied_admin_rights_json = Column(Text, default="{}")
    permission_status = Column(String, default="pending", index=True)
    permission_last_error = Column(Text, default="")
    permissions_applied_at = Column(DateTime, nullable=True)
    telegram_message_id = Column(Integer, nullable=True)
    last_error = Column(Text, default="")
    submitted_at = Column(DateTime, nullable=True)
    last_checked_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow)


class SearchBotSubmissionEvent(Base):
    """Append-only history for submission and collection status changes."""

    __tablename__ = "search_bot_submission_events"

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    submission_id = Column(Integer, nullable=False, index=True)
    search_bot_id = Column(Integer, nullable=False, index=True)
    my_channel_id = Column(Integer, nullable=False, index=True)
    event_type = Column(String, default="status_changed", index=True)
    changes_json = Column(Text, default="{}")
    message = Column(Text, default="")
    created_at = Column(DateTime, default=datetime.utcnow, index=True)


class CloneChannel(Base):
    """Managed source channel for clone/listener tasks."""

    __tablename__ = "clone_channels"

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    title = Column(String, default="")
    channel_link = Column(String, nullable=False, index=True)
    group_name = Column(String, default="", index=True)
    channel_type = Column(String, default="")
    remark = Column(Text, default="")
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow)


class AiRewriteHistory(Base):
    """One comparison frozen when a rewrite finishes, independent of later edits."""

    __tablename__ = "ai_rewrite_history"
    __table_args__ = (Index("ix_rewrite_history_owner_id", "owner_user_id", "id"),)

    id = Column(Integer, primary_key=True)
    owner_user_id = Column(Integer, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    task_name = Column(String, nullable=False)
    source_kind = Column(String, nullable=False)
    provider = Column(String, nullable=False)
    model = Column(String, nullable=False)
    mode = Column(String, nullable=False)
    status = Column(String, nullable=False)
    original_text = Column(Text, nullable=False)
    input_text = Column(Text, nullable=False)
    rewritten_text = Column(Text, nullable=False)
    calls = Column(JSON, nullable=False)


class AiPromptTemplate(Base):
    """Reusable AI rewrite prompt selectable by clone and listener tasks."""

    __tablename__ = "ai_prompt_templates"
    __table_args__ = (
        UniqueConstraint("owner_user_id", "name", name="uq_ai_prompt_owner_name"),
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    name = Column(String, nullable=False, index=True)
    content = Column(Text, nullable=False)
    content_type = Column(String, default="", nullable=False)
    is_default = Column(Boolean, default=False, index=True)
    enabled = Column(Boolean, default=True, index=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class SystemSetting(Base):
    """系统级配置"""

    __tablename__ = "system_settings"
    __table_args__ = (
        UniqueConstraint("owner_user_id", "key", name="uq_system_setting_owner_key"),
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    key = Column(String, nullable=False, index=True)
    value = Column(Text, default="")
    remark = Column(Text, default="")
    updated_at = Column(DateTime, default=datetime.utcnow)


class SupportCustomer(Base):
    """Customer who has initiated a private chat with the support bot."""

    __tablename__ = "support_customers"

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    support_bot_id = Column(Integer, nullable=True, index=True)
    telegram_user_id = Column(String, nullable=False, index=True)
    telegram_chat_id = Column(String, nullable=False, index=True)
    username = Column(String, default="", index=True)
    first_name = Column(String, default="")
    last_name = Column(String, default="")
    language_code = Column(String, default="")
    source = Column(String, default="", index=True)
    status = Column(String, default="active", index=True)
    blocked = Column(Boolean, default=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    last_message_at = Column(DateTime, default=datetime.utcnow, index=True)
    updated_at = Column(DateTime, default=datetime.utcnow)


class SupportConversation(Base):
    """Support conversation for a customer."""

    __tablename__ = "support_conversations"

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    support_bot_id = Column(Integer, nullable=True, index=True)
    customer_id = Column(Integer, nullable=False, index=True)
    status = Column(String, default="open", index=True)
    assigned_admin_id = Column(Integer, nullable=True, index=True)
    support_thread_id = Column(Integer, nullable=True, index=True)
    support_topic_name = Column(String, default="")
    support_topic_created_at = Column(DateTime, nullable=True)
    last_message = Column(Text, default="")
    last_message_at = Column(DateTime, default=datetime.utcnow, index=True)
    unread_count = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow)


class SupportMessage(Base):
    """Message in a support conversation."""

    __tablename__ = "support_messages"

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    support_bot_id = Column(Integer, nullable=True, index=True)
    conversation_id = Column(Integer, nullable=False, index=True)
    customer_id = Column(Integer, nullable=False, index=True)
    sender_type = Column(String, nullable=False, index=True)
    sender_id = Column(String, default="")
    message_type = Column(String, default="text", index=True)
    text = Column(Text, default="")
    caption = Column(Text, default="")
    file_id = Column(Text, default="")
    file_unique_id = Column(String, default="")
    file_name = Column(String, default="")
    mime_type = Column(String, default="")
    file_size = Column(Integer, nullable=True)
    width = Column(Integer, nullable=True)
    height = Column(Integer, nullable=True)
    duration = Column(Integer, nullable=True)
    telegram_message_id = Column(Integer, nullable=True, index=True)
    support_group_message_id = Column(Integer, nullable=True, index=True)
    reply_to_support_group_message_id = Column(Integer, nullable=True, index=True)
    send_status = Column(String, default="success", index=True)
    error_message = Column(Text, default="")
    status = Column(String, default="sent", index=True)
    error = Column(Text, default="")
    created_at = Column(DateTime, default=datetime.utcnow, index=True)


class SupportQuickReply(Base):
    """Reusable support reply."""

    __tablename__ = "support_quick_replies"

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    title = Column(String, nullable=False)
    content = Column(Text, default="")
    sort = Column(Integer, default=0, index=True)
    enabled = Column(Boolean, default=True, index=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow)


class SupportTag(Base):
    """Customer tag."""

    __tablename__ = "support_tags"
    __table_args__ = (
        UniqueConstraint("owner_user_id", "name", name="uq_support_tag_owner_name"),
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    name = Column(String, nullable=False, index=True)
    color = Column(String, default="")
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow)


class SupportCustomerTag(Base):
    """Many-to-many link between support customers and tags."""

    __tablename__ = "support_customer_tags"

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    customer_id = Column(Integer, nullable=False, index=True)
    tag_id = Column(Integer, nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class SupportSetting(Base):
    """Support bot settings."""

    __tablename__ = "support_settings"
    __table_args__ = (
        UniqueConstraint("owner_user_id", "key", name="uq_support_setting_owner_key"),
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    key = Column(String, nullable=False, index=True)
    value = Column(Text, default="")
    remark = Column(Text, default="")
    updated_at = Column(DateTime, default=datetime.utcnow)


class SupportBot(Base):
    """Config for one support bot polling worker."""

    __tablename__ = "support_bots"

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    name = Column(String, default="")
    bot_id = Column(Integer, nullable=True, index=True)
    bot_token = Column(Text, default="")
    price = Column(String, default="")
    support_group_chat_id = Column(String, default="", index=True)
    polling_enabled = Column(Boolean, default=False, index=True)
    welcome_message = Column(Text, default="")
    welcome_text_type = Column(String, default="plain")
    welcome_media_type = Column(String, default="text")
    welcome_media_file_id = Column(Text, default="")
    off_hours_is_html = Column(Boolean, default=False, server_default="0", nullable=False)
    off_hours_message = Column(Text, default="")
    business_hours_enabled = Column(Boolean, default=False)
    business_start_hour = Column(Integer, default=9)
    business_end_hour = Column(Integer, default=22)
    backend_base_url = Column(Text, default="")
    status = Column(String, default="enabled", index=True)
    last_error = Column(Text, default="")
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow)


class ControlAckAlert(Base):
    """Control bot alert that must be acknowledged by an admin."""

    __tablename__ = "control_ack_alerts"
    __table_args__ = (
        UniqueConstraint("owner_user_id", "alert_key", name="uq_control_alert_owner_key"),
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    alert_key = Column(String, nullable=False, index=True)
    level = Column(String, default="warning", index=True)
    module = Column(String, default="", index=True)
    title = Column(String, default="")
    detail = Column(Text, default="")
    task_id = Column(Integer, nullable=True, index=True)
    channel = Column(String, default="")
    target = Column(String, default="")
    bot_name = Column(String, default="")
    context_json = Column(Text, default="{}")
    status = Column(String, default="pending", index=True)
    support_bot_id = Column(Integer, nullable=True, index=True)
    customer_id = Column(Integer, nullable=True, index=True)
    conversation_id = Column(Integer, nullable=True, index=True)
    last_message_chat_id = Column(String, default="")
    last_message_id = Column(Integer, nullable=True)
    repeat_count = Column(Integer, default=0)
    first_sent_at = Column(DateTime, nullable=True)
    last_sent_at = Column(DateTime, nullable=True, index=True)
    acknowledged_by = Column(String, default="")
    acknowledged_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow)


class UserAccount(Base):
    """Web console user account."""

    __tablename__ = "user_accounts"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(32), nullable=False, unique=True, index=True)
    password_hash = Column(Text, nullable=False)
    role = Column(String(32), default="user", nullable=False, index=True)
    status = Column(String(32), default="active", nullable=False, index=True)
    plan_tier = Column(String(16), default="free", nullable=False, index=True)
    feature_keys_json = Column(Text, default="[]", nullable=False)
    access_expires_at = Column(DateTime, nullable=True)
    advertisement_is_html = Column(Boolean, default=False, server_default="0", nullable=False)
    advertisement_text = Column(
        Text,
        default=DEFAULT_FREE_ADVERTISEMENT_TEXT,
        nullable=False,
    )
    advertisement_send_time = Column(
        String(5),
        default="12:00",
        nullable=False,
    )
    failed_login_count = Column(Integer, default=0, nullable=False)
    locked_until = Column(DateTime, nullable=True)
    last_login_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(
        DateTime,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
        nullable=False,
    )


class PlanRequest(Base):
    __tablename__ = "plan_requests"
    __table_args__ = (
        Index("uq_plan_requests_pending_user", "owner_user_id", unique=True,
              sqlite_where=text("status = 'pending'")),
    )

    id = Column(Integer, primary_key=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    previous_plan = Column(String(16), nullable=False)
    previous_expiry = Column(DateTime)
    days = Column(Integer, nullable=False)
    status = Column(String(16), nullable=False, default="pending", index=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    reviewed_at = Column(DateTime)
    reviewer_id = Column(Integer)
    reason = Column(String(200), nullable=False, default="")
    granted_until = Column(DateTime)


class UserSession(Base):
    """Revocable bearer session for a web console user."""

    __tablename__ = "user_sessions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, nullable=False, index=True)
    token_hash = Column(String(64), nullable=False, unique=True, index=True)
    expires_at = Column(DateTime, nullable=False, index=True)
    revoked_at = Column(DateTime, nullable=True, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    last_seen_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class DailyAdvertisementDelivery(Base):
    """One free-plan advertisement delivery per target channel and day."""

    __tablename__ = "daily_advertisement_deliveries"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "delivery_date",
            "bot_id",
            "target_channel",
            name="uq_daily_advertisement_delivery",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, nullable=False, index=True)
    delivery_date = Column(String(10), nullable=False, index=True)
    bot_id = Column(Integer, nullable=False, index=True)
    target_channel = Column(String(255), nullable=False, index=True)
    status = Column(String(16), default="pending", nullable=False, index=True)
    attempt_count = Column(Integer, default=0, nullable=False)
    last_error = Column(Text, default="", nullable=False)
    sent_at = Column(DateTime, nullable=True, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, nullable=False)
