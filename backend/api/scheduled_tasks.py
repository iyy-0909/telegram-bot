from typing import Literal

from fastapi import APIRouter, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from auth.tenant import current_tenant_user_id
from db import crud_scheduled_tasks as store
from db.scheduled_clone_config import SingleClone


router = APIRouter(prefix="/api/scheduled-tasks", tags=["定时任务"])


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

    def save_values(self, task_id=None):
        values = self.model_dump()
        if task_id is not None and "enabled" not in self.model_fields_set:
            # Only creation should default to enabled. Read the current state under the write lock.
            del values["enabled"]
        return values


class Toggle(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    enabled: bool


def _call(action, *args, **kwargs):
    owner = current_tenant_user_id()
    if not owner:
        raise HTTPException(403, "请使用已绑定的账号管理定时任务")
    try:
        return action(owner, *args, **kwargs)
    except store.TaskAccessChanged as exc:
        raise HTTPException(403, str(exc)) from exc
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
    return {"item": _call(store.save_task, data.model_dump())}


def _save_with_video(payload, video, task_id=None):
    try:
        data = Schedule.model_validate_json(payload)
    except ValidationError:
        raise HTTPException(422, "请检查定时任务信息和视频附件") from None
    return {"item": _call(
        store.save_task, data.save_values(task_id), task_id,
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
def update_task(task_id: int, data: Schedule):
    return {"item": _call(store.save_task, data.save_values(task_id), task_id)}


@router.patch("/{task_id}/enabled")
def toggle_task(task_id: int, data: Toggle):
    return {"item": _call(store.set_enabled, task_id, data.enabled)}


@router.delete("/{task_id}")
def delete_task(task_id: int):
    _call(store.delete_task, task_id)
    return {"ok": True}
