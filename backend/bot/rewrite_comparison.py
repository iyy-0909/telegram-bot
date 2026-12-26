"""One comparison per rewrite, independent of the number of delivery targets."""
import asyncio

from bot.logger import logger
from db.crud_rewrite_history import save_rewrite_history


def _task_label(task):
    scheduled_id = getattr(task, "scheduled_id", None)
    if scheduled_id is not None:
        return "scheduled", f"定时任务 #{scheduled_id}"
    kind = {"listener_tasks": "listener", "clone_tasks": "clone"}.get(
        getattr(task, "__tablename__", ""), "task"
    )
    return kind, getattr(task, "name", "") or ""


class RewriteComparison:
    """Keep the input and validated output separate from templates and fallbacks."""

    def __init__(self, task, original_text):
        self.task = task
        self.original_text = original_text
        self.details = {}
        self.output = None

    async def rewrite(self, text):
        from bot.grok_rewriter import rewrite_text

        output, error = await rewrite_text(self.task, text, details=self.details)
        self.output = "" if error else output
        return output, error

    def _status(self, result):
        if result is not None:
            if result.get("blocked"):
                return "skipped"
            if result.get("ai_rewrite_error"):
                return "fallback"
        if not self.output:
            return "failed"
        if self.details.get("rewrite_status") == "preserved":
            return "preserved"
        return "rewritten"

    async def finish(self, result=None):
        # Filtering, disabled AI and non-text media never reach the rewriter.
        if self.output is None:
            return {}
        status = self._status(result)
        calls = self.details.get("calls", [])
        if status != "rewritten":
            for call in calls:
                call["selected"] = False
        snapshot = dict(
            original_text=self.original_text,
            input_text=self.details.get("input_text", self.original_text),
            rewritten_text=self.output if status in ("rewritten", "preserved") else "",
            provider=self.details.get("provider", ""),
            model=self.details.get("model", ""),
            mode=getattr(self.task, "ai_prompt_mode", None) or "fixed",
            status=status,
            calls=calls,
        )
        owner = getattr(self.task, "owner_user_id", None)
        if not owner:
            return snapshot
        try:
            kind, name = ("preview", "文案试写") if result is None else _task_label(self.task)
            await asyncio.to_thread(save_rewrite_history, owner_user_id=owner,
                                    task_name=name, source_kind=kind, **snapshot)
        except Exception as exc:
            # SQL exceptions can contain the full article and request parameters.
            logger.warning("AI 改写对比记录未保存 | %s", type(exc).__name__)
            snapshot["history_saved"] = False
        return snapshot
