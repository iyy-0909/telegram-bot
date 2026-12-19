from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator


FilterMode = Literal["none", "bots", "all"]


class NotificationFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    private: FilterMode = "bots"
    group: FilterMode = "none"
    channel: FilterMode = "none"
    forwarded: StrictBool = False
    via_bot: StrictBool = False
    keywords: str = Field(default="", max_length=2000)

    @field_validator("keywords")
    @classmethod
    def normalize_keywords(cls, value):
        lines = [line.strip() for line in value.split("\n") if line.strip()]
        if len(lines) > 50:
            raise ValueError("过滤关键词最多 50 行")
        return "\n".join(lines)

    def blocks(self, source, message, sender, chat):
        mode = {"private": self.private, "group": self.group, "channel": self.channel}.get(source)
        if mode == "all":
            return True
        # A bot may only be identifiable from the peer in a private chat.
        if mode == "bots" and (
            getattr(sender, "bot", False) or (source == "private" and getattr(chat, "bot", False))
        ):
            return True
        if self.forwarded and getattr(message, "fwd_from", None):
            return True
        if self.via_bot and getattr(message, "via_bot_id", None):
            return True
        if self.keywords:
            text = (getattr(message, "message", None) or "").casefold()
            return any(word.casefold() in text for word in self.keywords.split("\n"))
        return False
