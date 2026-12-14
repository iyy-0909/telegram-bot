"""Read-only operations inbox. No Telegram requests on dashboard refresh."""
from collections import defaultdict
from datetime import datetime, timezone

from auth.access import user_has_feature
from bot.channel_utils import channel_identifier_key, normalize_channel_list
from db.crud_bot import build_target_lookup_keys, target_lookup_keys
from db.models import (
    Account, BotAccount, CloneTask, ControlAckAlert, ListenerTask, MyChannel,
    TargetBotBinding, TaskChannelLink,
)
from db.task_overview import listener_states
from utils.redaction import redact_sensitive_text


class DeliveryIndex:
    """Batch the channel and legacy binding lookups, including for multi-owner admin views."""

    def __init__(self, db):
        self.bots = {(b.owner_user_id, b.id): b for b in db.query(
            BotAccount.id, BotAccount.owner_user_id, BotAccount.enabled,
        )}
        self.channels = {c.id: c for c in db.query(
            MyChannel.id, MyChannel.owner_user_id, MyChannel.title, MyChannel.username,
            MyChannel.chat_id, MyChannel.bot_id, MyChannel.channel_type, MyChannel.status,
            MyChannel.last_check_at, MyChannel.bot_is_member, MyChannel.can_post_messages,
        )}
        self.aliases = defaultdict(set)
        for c in self.channels.values():
            for value in (c.username, c.chat_id):
                if value:
                    self.aliases[c.owner_user_id, value.strip().lower()].add(c.id)
        self.legacy = defaultdict(set)
        for binding in db.query(TargetBotBinding).filter_by(enabled=True):
            self.legacy[binding.owner_user_id, binding.target_channel.strip().lower()].add(binding.bot_id)
        self.disabled = set()
        for link in db.query(TaskChannelLink).filter_by(role="target"):
            c = self.channels.get(link.my_channel_id)
            if c and c.owner_user_id == link.owner_user_id and c.status == "disabled":
                self.disabled.add((link.owner_user_id, link.task_type, link.task_id,
                                   channel_identifier_key(link.channel_value)))

    def resolve(self, owner, target, explicit=None):
        keys = target_lookup_keys(target)
        if not keys:
            return None, None, "缺少频道标识"
        matches = set()
        for key in keys:
            matches.update(self.aliases.get((owner, key), ()))
        channel = self.channels[next(iter(matches))] if len(matches) == 1 else None
        if channel and channel.status == "disabled":
            return channel, None, "已停用"
        if not explicit and len(matches) > 1:
            return None, None, "匹配多个频道"
        bot_id = explicit or (channel and channel.bot_id)
        if not bot_id:
            if channel:
                for alias in (channel.username, channel.chat_id):
                    keys.update(build_target_lookup_keys(alias))
            ids = set()
            for key in keys:
                ids.update(self.legacy.get((owner, key), ()))
            if len(ids) != 1:
                return channel, None, "绑定冲突" if ids else "未指定分发 Bot"
            bot_id = ids.pop()
        bot = self.bots.get((owner, bot_id))
        if not bot or not bot.enabled:
            return channel, None, "分发 Bot 已停用或不存在"
        return channel, bot_id, ""


def channel_issue(channel):
    if channel.status == "error":
        return "上次检测异常", "warning"
    if not channel.last_check_at:
        return "尚未检测权限", "info"
    if not channel.bot_is_member:
        return "上次检测时 Bot 不在频道", "danger"
    if channel.channel_type == "channel" and not channel.can_post_messages:
        return "上次检测时无发帖权限", "danger"
    return "", ""


def operations_snapshot(db, user, clients, registrations, workers):
    features = {f for f in ("listener_tasks", "clone_tasks", "channels", "accounts", "alerts")
                if user_has_feature(user, f)}
    items = []
    result = {"items": items, "features": sorted(features),
              "checked_at": datetime.now(timezone.utc).isoformat()}
    if "alerts" in features:
        result["pending_alerts"] = db.query(ControlAckAlert.id).filter_by(status="pending").count()
    if not features.intersection({"listener_tasks", "clone_tasks", "channels", "accounts"}):
        return result

    def add(kind, row, name, detail, level="warning", **extra):
        items.append({"kind": kind, "id": row.id, "name": redact_sensitive_text(name),
                      "detail": redact_sensitive_text(detail), "level": level, **extra})

    accounts = {(a.owner_user_id, a.id): a for a in db.query(
        Account.id, Account.owner_user_id, Account.name, Account.enabled,
    )}
    offline = {key for key, a in accounts.items() if a.enabled and
               (a.id not in clients or not clients[a.id].is_connected())}
    if "accounts" in features:
        for key in sorted(offline, key=lambda pair: pair[1]):
            account = accounts[key]
            add("account", account, account.name, "账号离线，请检查登录状态", "danger")
    if not features.intersection({"listener_tasks", "clone_tasks", "channels"}):
        return result

    index = DeliveryIndex(db)
    if "channels" in features:
        for channel in index.channels.values():
            if channel.status == "disabled":
                continue
            target = channel.username or channel.chat_id
            _, bot_id, issue = index.resolve(channel.owner_user_id, target)
            if issue == "已停用":
                continue
            reason, level = (issue, "warning") if issue else channel_issue(channel)
            if reason:
                add("channel", channel, channel.title or target or "未命名频道", reason, level,
                    target=target, can_check=bool(bot_id and target))

    def task_rows(model, *extra):
        return db.query(
            model.id, model.owner_user_id, model.name, model.enabled, model.status,
            model.account_id, model.bot_id, model.target_channels, *extra,
        ).all()

    listeners = task_rows(ListenerTask, ListenerTask.source_channel, ListenerTask.last_received_at) \
        if "listener_tasks" in features else []
    clones = task_rows(CloneTask) if "clone_tasks" in features else []
    states = listener_states(listeners, registrations, clients, accounts={a.id: a.enabled for a in accounts.values()})
    for kind, tasks in (("listener", listeners), ("clone", clones)):
        for task in tasks:
            running = task.enabled and task.status == "running"
            errors = []
            if kind == "clone" and task.enabled and task.status == "error":
                errors.append("上次克隆异常")
            if running and kind == "clone" and task.id not in workers:
                errors.append("克隆进程未运行")
            if running and kind == "listener" and states[task.id]["runtime_status"] == "unregistered":
                errors.append("监听未注册")
            account_key = (task.owner_user_id, task.account_id)
            account = accounts.get(account_key)
            account_label = "监听账号" if kind == "listener" else "采集账号"
            if not account or not account.enabled:
                errors.append(f"{account_label}已停用或不存在")
            elif running and account_key in offline:
                errors.append(f"{account_label} #{task.account_id} 离线")

            # A stopped target must not be flagged as an unbound delivery route.
            targets = normalize_channel_list(task.target_channels)
            if not targets:
                errors.append("未设置目标频道")
            unverified = []
            for target in targets:
                if (task.owner_user_id, kind, task.id, channel_identifier_key(target)) in index.disabled:
                    continue
                channel, bot_id, issue = index.resolve(task.owner_user_id, target, task.bot_id)
                if issue == "已停用":
                    continue
                if issue:
                    errors.append(f"{target}：{issue}")
                elif not channel or channel.bot_id != bot_id:
                    unverified.append((target, bot_id))
            if errors:
                add(kind, task, task.name, "；".join(errors), "danger" if running else "warning",
                    archived=not running and not (task.enabled and task.status == "error"))
            for target, bot_id in unverified:
                add(kind, task, task.name, f"分发 Bot #{bot_id} 权限待核实", "info",
                    target=target, bot_id=bot_id, archived=not running)
    items.sort(key=lambda r: (bool(r.get("archived")), {"danger": 0, "warning": 1, "info": 2}[r["level"]],
                              r["kind"], -r["id"]))
    return result
