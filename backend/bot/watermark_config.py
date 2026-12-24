"""Validated, resolution-independent settings shared by all task types."""
import base64
import struct
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


def png_bytes(data: str, limit: int) -> bytes:
    prefix = "data:image/png;base64,"
    if not data.startswith(prefix):
        raise ValueError("请选择 PNG 图片")
    raw = base64.b64decode(data[len(prefix):], validate=True)
    if len(raw) < 33 or raw[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR":
        raise ValueError("图片格式不正确")
    width, height = struct.unpack(">II", raw[16:24])
    if not (1 <= width <= limit and 1 <= height <= limit):
        raise ValueError("图片尺寸超出范围")
    if not raw.endswith(b"\x00\x00\x00\x00IEND\xaeB\x60\x82"):
        raise ValueError("图片数据不完整")
    return raw


class Region(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    x: float = Field(ge=0, lt=1)
    y: float = Field(ge=0, lt=1)
    w: float = Field(ge=0.01, le=1)
    h: float = Field(ge=0.01, le=1)

    @model_validator(mode="after")
    def bounds(self):
        if self.x + self.w > 1.000001 or self.y + self.h > 1.000001:
            raise ValueError("选区超出视频画面")
        if self.w * self.h > 0.35:
            raise ValueError("单个选区不能超过画面的 35%")
        return self


class WatermarkSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    enabled: bool = False
    mode: Literal["auto", "manual"] = "auto"
    method: Literal["text", "fixed", "repair", "blur", "crop", "replace"] = "repair"
    failure: Literal["skip", "original"] = "skip"
    regions: list[Region] = Field(default_factory=list, max_length=5)
    target_text: str = Field(default="", max_length=256)
    replacement: str = Field(default="", max_length=48000)

    @model_validator(mode="after")
    def validate_options(self):
        if self.target_text:
            terms = self.target_text.splitlines()
            if not self.target_text.strip() or len(terms) > 8 or any(len(t.strip()) > 80 for t in terms):
                raise ValueError("水印文字最多 8 行，每行不超过 80 个字符，不能只填空白")
        if self.enabled and self.mode == "manual" and not self.regions:
            raise ValueError("请先在参考画面上框选水印")
        if self.replacement:
            png_bytes(self.replacement, 512)
        elif self.enabled and self.method == "replace":
            raise ValueError("请先设置用于覆盖的图片或文字")
        if self.enabled and self.mode == "manual" and self.method == "crop":
            crop_bounds(self.regions)
        return self


def crop_bounds(regions):
    """Cut to the nearest edge. Never silently crop out a subject in the middle."""
    margins = [0.0] * 4
    for r in regions:
        cuts = [r.x + r.w, r.y + r.h, 1 - r.x, 1 - r.y]
        side = cuts.index(min(cuts))
        margins[side] = max(margins[side], cuts[side])
    left, top, right, bottom = margins
    if max(margins) > 0.30 or (1 - left - right) * (1 - top - bottom) < 0.60:
        raise ValueError("裁剪过多，请缩小选区或改用画面修复")
    return left, top, right, bottom
