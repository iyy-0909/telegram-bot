from typing import Annotated, Literal

from fastapi import APIRouter, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from auth.tenant import current_tenant_user_id
from db import crud_scheduled_tasks as store
from db.scheduled_clone_config import SingleClone


router = APIRouter(prefix="/api/scheduled-tasks", tags=["定时任务"])
Version = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
RequestId = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]


class LinkButton(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str
    url: str


class Schedule(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    my_channel_id: int = Field(gt=0)
    content: str = ""
    content_is_html: bool = False
    remove_video: bool = False
    clone: SingleClone | None = None
    repeat: Literal["once", "daily", "interval"]
    interval_minutes: int | None = Field(default=None, ge=1, le=2147483647)
    send_now: bool = False
    schedule_date: str | None = None
    send_time: str | None = None
    end_time: str | None = None
    buttons: list[LinkButton] = Field(default_factory=list)
    enabled: bool = True
    target_bindings: list[Version] = Field(default_factory=list)
    bot_binding: Version | None = None
    request_id: RequestId | None = None

    def save_values(self, *, partial=False):
        values = self.model_dump(include=self.model_fields_set if partial else None)
        # Resolve missing choices under the save lock, without changing the
        # provider on an existing task when an older client omits the field.
        if self.clone and "ai_rewrite_provider" not in self.clone.model_fields_set:
            values["clone"].pop("ai_rewrite_provider", None)
        return values


class EditSchedule(Schedule):
    my_channel_id: int | None = Field(default=None, gt=0)
    repeat: Literal["once", "daily", "interval"] | None = None
    revision: Version | None = None

    def changes(self):
        # Preserve the full validated defaults of a supplied clone configuration.
        # Only omitted top-level fields are inherited from the locked task.
        return self.save_values(partial=True)


class Receipt(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    request_id: RequestId


class Toggle(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    enabled: bool
    revision: Version | None = None


def _call(action, *args, **kwargs):
    owner = current_tenant_user_id()
    if not owner:
        raise HTTPException(403, "请使用已绑定的账号管理定时任务")
    try:
        return action(owner, *args, **kwargs)
    except store.TaskAccessChanged as exc:
        raise HTTPException(403, str(exc)) from exc
    except store.TaskConflict as exc:
        raise HTTPException(409, str(exc), headers={"X-Schedule-Conflict": exc.kind}) from exc
    except store.TaskBusy as exc:
        raise HTTPException(409, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, "定时任务不存在") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("")
def list_tasks():
    return _call(store.list_tasks)


@router.get("/clone-options")
def clone_options():
    return _call(store.clone_options)


@router.post("")
def create_task(data: Schedule):
    return {"item": _call(store.save_task, data.save_values())}


@router.post("/receipt")
def receipt(data: Receipt):
    return {"item": _call(store.request_receipt, data.request_id)}


def _save_with_video(payload, video, task_id=None):
    try:
        values = (Schedule.model_validate_json(payload).save_values() if task_id is None
                  else EditSchedule.model_validate_json(payload).changes())
    except ValidationError:
        raise HTTPException(422, "请检查定时任务信息和视频附件") from None
    return {"item": _call(
        store.save_task, values, task_id,
        video_upload=(video.file, video.filename or ""),
    )}


@router.post("/video")
def create_video_task(video: UploadFile, payload: str = Form(...)):
    return _save_with_video(payload, video)


@router.put("/{task_id}/video")
def update_video_task(task_id: int, video: UploadFile, payload: str = Form(...)):
    return _save_with_video(payload, video, task_id)


@router.get("/{task_id}/video")
def preview_video(task_id: int):
    path, name = _call(store.get_task_video, task_id)
    return FileResponse(
        path, media_type="video/mp4", filename=name, content_disposition_type="inline",
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.put("/{task_id}")
def update_task(task_id: int, data: EditSchedule):
    return {"item": _call(store.save_task, data.changes(), task_id)}


@router.patch("/{task_id}/enabled")
def toggle_task(task_id: int, data: Toggle):
    return {"item": _call(store.set_enabled, task_id, data.enabled, expected=data.revision or "")}


@router.delete("/{task_id}")
def delete_task(task_id: int):
    _call(store.delete_task, task_id)
    return {"ok": True}
