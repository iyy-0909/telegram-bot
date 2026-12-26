"""Tenant-local provider profiles, using the existing system_settings store.

Keep API keys in their own setting. Editing a profile never reads a previously
saved secret into a browser form or changes the identity of existing tasks.
"""
import json
import re
import secrets
from datetime import datetime

from sqlalchemy import inspect

from auth.tenant import current_tenant_user_id
from bot.ai_transport import OPENAI_BASE_URL, normalize_base_url
from db.models import CloneTask, ListenerTask, ScheduledTask, SystemSetting

BUILTINS = {
    "grok": {"name": "Grok（xAI）", "default_model": "grok-4.3"},
    "deepseek": {"name": "DeepSeek", "default_model": "deepseek-v4-flash"},
}
OPENAI_MODEL = "gpt-5.4-mini"
PROMPT_FIELDS = ("rewrite_prompt", "douyin_prompt", "inbox_prompt")
_PROFILE = "ai_provider_profile."
_ID = re.compile(r"(?:grok|deepseek|openai|ai_[0-9a-f]{16})")
_DEFAULT = "ai_default_provider"


def _owner(owner):
    return owner if owner is not None else current_tenant_user_id()


def _query(db, owner):
    return db.query(SystemSetting).filter_by(owner_user_id=_owner(owner))


def _read(db, owner, provider_id=None):
    query = _query(db, owner)
    if provider_id is not None:
        query = query.filter(SystemSetting.key.in_((
            _PROFILE + provider_id, f"ai_{provider_id}_model", f"ai_{provider_id}_api_key",
        )))
    else:
        query = query.filter(SystemSetting.key.startswith("ai_", autoescape=True))
    return {row.key: row.value or "" for row in query}


def _profile(values, provider_id):
    base = BUILTINS.get(provider_id)
    stored = values.get(_PROFILE + provider_id)
    if not stored and not base:
        return None
    metadata = json.loads(stored) if stored else {}
    kind = provider_id if base else metadata["kind"]
    return {
        "id": provider_id,
        "kind": kind,
        "name": base["name"] if base else metadata["name"],
        "model": (values.get(f"ai_{provider_id}_model") or "").strip()
                 or (base["default_model"] if base else ""),
        "base_url": OPENAI_BASE_URL if kind == "openai" else metadata.get("base_url", ""),
        "configured": bool(values.get(f"ai_{provider_id}_api_key", "").strip()),
        **{field: metadata.get(field, "") for field in PROMPT_FIELDS},
    }


def list_profiles(db, owner):
    values = _read(db, owner)
    ids = list(BUILTINS)
    for key in values:
        if key.startswith(_PROFILE):
            provider_id = key[len(_PROFILE):]
            if provider_id not in BUILTINS and _ID.fullmatch(provider_id):
                ids.append(provider_id)
    profiles = {key: _profile(values, key) for key in ids}
    default = (values.get(_DEFAULT) or "grok").strip().lower()
    return profiles, default


def read_config(db, owner, provider_id):
    """Internal use only. The public projection always comes from list_profiles."""
    if not _ID.fullmatch(provider_id):
        return None
    values = _read(db, owner, provider_id)
    profile = _profile(values, provider_id)
    if profile is None:
        return None
    profile["api_key"] = values.get(f"ai_{provider_id}_api_key", "").strip()
    profile["key_cleared"] = not profile["api_key"] and f"ai_{provider_id}_api_key" in values
    return profile


def validate_provider(db, owner, provider_id):
    if provider_id in BUILTINS:
        return
    if not provider_id or not _ID.fullmatch(provider_id) or not _query(
        db, owner
    ).filter_by(key=_PROFILE + provider_id).first():
        raise ValueError("AI 供应商不可用，请重新选择")


def bind_task_provider(db, owner, values, *, creating=False, locked=False, previous=None):
    """Keep an explicit choice stable. Resolve the owner's default only on creation."""
    provider_id = str(values.get("ai_rewrite_provider") or "").strip().lower()
    use_default = creating and not provider_id and values.get("ai_rewrite_enabled")
    if not use_default and "ai_rewrite_provider" not in values:
        return
    if not locked and (use_default or (provider_id and provider_id not in BUILTINS)):
        from db.crud_users import lock_access_changes
        lock_access_changes(db)
    if use_default:
        setting = _query(db, owner).filter_by(key=_DEFAULT).first()
        provider_id = (setting.value or "").strip().lower() if setting else ""
    provider_id = provider_id or "grok"
    validate_provider(db, owner, provider_id)
    values["ai_rewrite_provider"] = provider_id
    if previous and previous != provider_id:
        # Partial API updates must not carry a model override across endpoints.
        values.setdefault("ai_rewrite_model", "")


def _put(db, owner, key, value):
    row = _query(db, owner).filter_by(key=key).first()
    if row is None:
        row = SystemSetting(owner_user_id=_owner(owner), key=key)
        db.add(row)
    row.value = value
    row.updated_at = datetime.utcnow()


def _used_by_task(db, owner, provider_id):
    owner = _owner(owner)
    schema = inspect(db.connection())
    for model in (CloneTask, ListenerTask):
        if schema.has_table(model.__tablename__) and db.query(model.id).filter_by(
            owner_user_id=owner, ai_rewrite_provider=provider_id,
        ).first():
            return True
    if schema.has_table(ScheduledTask.__tablename__):
        configs = db.query(ScheduledTask.clone_config).filter_by(owner_user_id=owner).filter(
            ScheduledTask.clone_config.isnot(None)
        )
        return any((config or {}).get("settings", {}).get("ai_rewrite_provider") == provider_id
                   for config, in configs)
    return False


def _clean_value(value, label, limit):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise ValueError(f"{label}需填写 1 到 {limit} 个字符")
    if any(ord(c) < 32 for c in value.strip()):
        raise ValueError(f"{label}不能包含控制字符")
    return value.strip()


def _save(db, owner, change, profiles):
    provider_id = change.get("id")
    if provider_id is not None and provider_id not in profiles:
        raise ValueError("AI 供应商不存在，请刷新后重试")
    previous = profiles.get(provider_id, {})
    kind = change.get("kind", previous.get("kind"))
    if previous and kind != previous["kind"]:
        raise ValueError("不能更换已有供应商的接口类型，请新增供应商")
    if not previous:
        if kind not in ("openai", "compatible"):
            raise ValueError("请选择 OpenAI 或兼容接口")
        provider_id = ("openai" if kind == "openai" and "openai" not in profiles
                       else "ai_" + secrets.token_hex(8))
    name = _clean_value(change.get("name", previous.get("name", "OpenAI" if kind == "openai" else "")),
                        "供应商名称", 60)
    if provider_id in BUILTINS:
        name = BUILTINS[provider_id]["name"]
    if any(key != provider_id and item["name"].casefold() == name.casefold()
           for key, item in profiles.items()):
        raise ValueError("供应商名称已存在，请换一个名称")
    model = _clean_value(change.get("model", previous.get("model", OPENAI_MODEL if kind == "openai" else "")),
                         "模型名称", 120)
    if any(c.isspace() for c in model):
        raise ValueError("模型名称不能包含空格")
    api_key = (change.get("api_key") or "").strip()
    clear = change.get("clear_api_key", False)
    if api_key and clear:
        raise ValueError("不能同时设置和清除密钥")
    if api_key and (len(api_key) > 4096 or not api_key.isascii() or
                    not api_key.isprintable() or any(c.isspace() for c in api_key)):
        raise ValueError("密钥格式不正确，请检查是否有空格或换行")
    if not previous and not api_key:
        raise ValueError("请填写该供应商的 API Key")
    base = change.get("base_url", previous.get("base_url")) or ""
    if kind == "compatible":
        base = normalize_base_url(base)
        if previous and base != previous["base_url"] and not api_key:
            raise ValueError("更换接口地址时必须重新填写该地址的密钥")
    elif kind == "openai":
        if base and base.rstrip("/") != OPENAI_BASE_URL:
            raise ValueError("OpenAI 官方地址不可更改，请选择兼容接口")
        base = OPENAI_BASE_URL
    elif base:
        raise ValueError("内置供应商的接口地址不可更改")

    metadata = {"kind": kind, "name": name, "base_url": base}
    for field in PROMPT_FIELDS:
        value = change.get(field, previous.get(field, ""))
        if not isinstance(value, str) or len(value) > 8000:
            raise ValueError("每项提示词最多 8000 个字符")
        metadata[field] = value.strip()
    # Never echo a new or previously saved key accidentally pasted in a public field.
    stored_key = None
    if previous and previous["configured"]:
        stored_key = _query(db, owner).filter_by(key=f"ai_{provider_id}_api_key").first()
    for secret in (api_key, (stored_key.value or "").strip() if stored_key else ""):
        if len(secret) >= 8 and any(secret in s for s in (model, *metadata.values())):
            raise ValueError("请只将密钥填写在 API Key 栏")
    if change.get("make_default") and (clear or not (api_key or stored_key)):
        raise ValueError("请先为默认供应商设置密钥")
    _put(db, owner, _PROFILE + provider_id, json.dumps(metadata, ensure_ascii=False))
    _put(db, owner, f"ai_{provider_id}_model", model)
    if api_key or clear:
        _put(db, owner, f"ai_{provider_id}_api_key", api_key)
    return provider_id


def update_profiles(db, owner, data):
    from db.crud_users import lock_access_changes

    lock_access_changes(db)
    profiles, default = list_profiles(db, owner)
    change, remove = data.get("profile"), data.get("remove_provider")
    selected = data.get("default_provider")
    if remove is not None:
        if remove not in profiles or remove in BUILTINS:
            raise ValueError("无法移除该供应商")
        if remove == default:
            raise ValueError("请先指定其他默认 AI")
        if _used_by_task(db, owner, remove):
            raise ValueError("仍有监听、克隆或定时任务使用该供应商，请先更换任务的 AI")
        _query(db, owner).filter(SystemSetting.key.in_([
            _PROFILE + remove, f"ai_{remove}_model", f"ai_{remove}_api_key",
        ])).delete(synchronize_session=False)
        return
    if change is not None:
        provider_id = _save(db, owner, change, profiles)
        if change.get("make_default"):
            selected = provider_id
        profiles.setdefault(provider_id, {})
    else:
        # Old clients send flat fields. Never overwrite unrelated profiles.
        for key in BUILTINS:
            model, api_key = data.get(f"{key}_model"), data.get(f"{key}_api_key")
            clear = data.get(f"clear_{key}_api_key")
            if model is not None:
                _put(db, owner, f"ai_{key}_model", model.strip() or BUILTINS[key]["default_model"])
            if clear or (api_key and api_key.strip()):
                _put(db, owner, f"ai_{key}_api_key", "" if clear else api_key.strip())
    if selected is not None:
        selected = selected.strip().lower()
        if selected not in profiles:
            raise ValueError("不支持的 AI 供应商")
        _put(db, owner, _DEFAULT, selected)
