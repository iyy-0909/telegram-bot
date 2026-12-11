import json


# Leave room for the account instructions, summary and model output.
HISTORY_CHARS = 24000


def message_line(row):
    record = {"发言人": "客户" if row.direction == "incoming" else "客服",
              "时间": str(row.sent_at or ""), "正文": row.text or ""}
    if row.media_type:
        record.update(附件类型=row.media_type, 文件名=row.media_name or "")
    return json.dumps(record, ensure_ascii=False)


async def build_reply_context(rows, summarize):
    lines = [message_line(row) for row in rows]
    if sum(len(line) + 1 for line in lines) <= HISTORY_CHARS:
        return "完整对话（按时间顺序）：\n" + "\n".join(lines)

    # Fill from the newest message backwards so the recent verbatim window
    # stays useful even when the total length just crosses a chunk boundary.
    chunks = []
    chunk = []
    size = 0
    for line in reversed(lines):
        if chunk and size + len(line) + 1 > HISTORY_CHARS:
            chunks.append("\n".join(reversed(chunk)))
            chunk, size = [], 0
        chunk.append(line)
        size += len(line) + 1
    chunks.append("\n".join(reversed(chunk)))

    summary = ""
    for older in reversed(chunks[1:]):
        summary = await summarize(summary, older)
    last_customer = next(line for row, line in zip(reversed(rows), reversed(lines)) if row.direction == "incoming")
    return (f"早期对话摘要：\n{summary}\n最近对话原文：\n{chunks[0]}"
            f"\n最后一条客户消息（原文引用，并非新消息）：\n{last_customer}")
