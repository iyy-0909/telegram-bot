import asyncio
import hashlib
import json
import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from weakref import WeakValueDictionary


# Leave room for the account instructions, summary and model output.
HISTORY_CHARS = 24000
MAX_CHECKPOINTS = 8
MAX_CACHED_SUMMARY_CHARS = 4096


def message_line(row):
    record = {"发言人": "客户" if row.direction == "incoming" else "客服",
              "时间": str(row.sent_at or ""), "正文": row.text or ""}
    if row.media_type:
        record.update(附件类型=row.media_type, 文件名=row.media_name or "")
    return json.dumps(record, ensure_ascii=False)


@dataclass(frozen=True, slots=True)
class _Checkpoint:
    count: int
    digest: bytes
    summary: str = field(repr=False)


class ReplySummaryCache:
    """Per-service memory only. A dialog lock covers summaries, never the final reply."""

    def __init__(self, *, capacity=64, ttl=900):
        self.capacity = capacity
        self.ttl = ttl
        self._entries = OrderedDict()
        self._locks = WeakValueDictionary()

    def expire(self):
        cutoff = time.monotonic() - self.ttl
        while self._entries and next(iter(self._entries.values()))[0] <= cutoff:
            self._entries.popitem(last=False)

    def discard_account(self, account_id):
        for mapping in (self._entries, self._locks):
            for key in list(mapping):
                if key[1] == account_id:
                    mapping.pop(key, None)

    def discard_dialog(self, dialog):
        self._entries.pop(dialog, None)
        self._locks.pop(dialog, None)

    def revision_guard(self, dialog):
        # Keep a strong reference for exactly the lifetime of this draft. An
        # edit, withdrawal, or account unload invalidates all outstanding calls.
        lock = self._locks.setdefault(dialog, asyncio.Lock())

        def check():
            if self._locks.get(dialog) is not lock:
                raise ValueError("对话已更新，请重新生成 AI 草稿")

        return check

    def clear(self):
        self._locks.clear()
        self._entries.clear()

    async def context(self, rows, summarize, *, dialog, settings):
        owner, account_id, peer_id = dialog
        if not (owner and account_id and peer_id):
            raise ValueError("无法确认会话归属")
        lock = self._locks.setdefault(dialog, asyncio.Lock())
        async with lock:
            self.expire()
            _, previous = self._entries.get(dialog, (0, ()))
            result, checkpoints = await _build(rows, summarize, previous, settings)
            # Publish only a fully successful pass. An unloaded account must
            # not be repopulated by an old model response.
            if self._locks.get(dialog) is lock:
                self._entries.pop(dialog, None)
                if checkpoints:
                    self._entries[dialog] = time.monotonic(), checkpoints
                    while len(self._entries) > self.capacity:
                        self._entries.popitem(last=False)
            return result


def _extend(digest, row, line):
    # Include both identities: replacing a message with identical text or
    # inserting older history can otherwise hide a changed dialog boundary.
    digest.update(f"{getattr(row, 'id', '')}:{getattr(row, 'telegram_message_id', '')}:".encode())
    digest.update(line.encode())
    digest.update(b"\n")


async def _early_summary(rows, stop, summarize, previous, settings):
    digest = hashlib.sha256(json.dumps([HISTORY_CHARS, settings], ensure_ascii=False).encode())
    checkpoints = deque(maxlen=MAX_CHECKPOINTS)
    start, summary = 0, ""
    for saved in previous:
        if saved.count > stop:
            break
        trial = digest.copy()
        for index in range(start, saved.count):
            row = rows[index]
            _extend(trial, row, message_line(row))
        if trial.digest() != saved.digest:
            break
        checkpoints.append(saved)
        start, summary, digest = saved.count, saved.summary, trial

    # Append only the rows that have left the recent verbatim window. Old
    # messages retain their boundaries when a new message arrives.
    while start < stop:
        chunk, size = [], 0
        while start < stop:
            row = rows[start]
            line = message_line(row)
            if chunk and size + len(line) + 1 > HISTORY_CHARS:
                break
            chunk.append(line)
            size += len(line) + 1
            _extend(digest, row, line)
            start += 1
        summary = await summarize(summary, "\n".join(chunk))
        if not isinstance(summary, str) or not summary.strip():
            raise ValueError("整理历史对话失败，请重试")
        if len(summary) <= MAX_CACHED_SUMMARY_CHARS:
            checkpoints.append(_Checkpoint(start, digest.digest(), summary))
    return summary, checkpoints


async def _build(rows, summarize, previous, settings):
    tail = []
    size = 0
    for row in reversed(rows):
        line = message_line(row)
        if tail and size + len(line) + 1 > HISTORY_CHARS:
            break
        tail.append(line)
        size += len(line) + 1
    recent = "\n".join(reversed(tail))
    stop = len(rows) - len(tail)
    if not stop:
        return "完整对话（按时间顺序）：\n" + recent, ()
    summary, checkpoints = await _early_summary(rows, stop, summarize, previous, settings)
    last_customer = next(message_line(row) for row in reversed(rows) if row.direction == "incoming")
    result = (f"早期对话摘要：\n{summary}\n最近对话原文：\n{recent}"
              f"\n最后一条客户消息（原文引用，并非新消息）：\n{last_customer}")
    return result, checkpoints


async def build_reply_context(rows, summarize):
    """Build a one-off transcript when no authenticated dialog scope is available."""
    result, _ = await _build(rows, summarize, (), ())
    return result
