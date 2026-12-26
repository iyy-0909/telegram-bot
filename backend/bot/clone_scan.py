"""Forward-only history scan with bounded page and album buffers."""

from inspect import isawaitable


PAGE_SIZE = 100
# Match the neighbourhood used by single-post cloning. Telegram albums contain
# at most ten members, but unrelated messages may be interleaved in the range.
ALBUM_NEIGHBOURHOOD = 15


async def iter_clone_groups(client, source, *, min_id, max_id, remaining, stop_event=None):
    """Yield whole groups and the contiguous cursor safe to persist on success."""
    # Long-running jobs must not chase posts that arrive while pages are sent.
    # A supplied upper bound is already exclusive. Iterator-only clients still
    # have the natural end of their stream.
    latest = getattr(client, "get_messages", None)
    if not max_id and latest is not None:
        tail = latest(source, limit=1)
        if isawaitable(tail):
            messages = await tail
            if not messages:
                return
            max_id = messages[0].id + 1

    buffered = []
    cursor = completed = min_id
    page_size = min(remaining, PAGE_SIZE) if remaining > 0 else PAGE_SIZE

    def take_ready(*, final=False):
        nonlocal completed
        while buffered:
            first = buffered[0]
            group = getattr(first, "grouped_id", None)
            if group:
                if not final and len(buffered) <= ALBUM_NEIGHBOURHOOD:
                    break
                members = [msg for msg in buffered if getattr(msg, "grouped_id", None) == group]
                buffered[:] = [msg for msg in buffered if getattr(msg, "grouped_id", None) != group]
            else:
                members = [buffered.pop(0)]
            completed = max(completed, members[-1].id)
            # e.g. after album [20,22], message 21 may still fail.
            checkpoint = min(completed, buffered[0].id - 1) if buffered else completed
            yield {
                "type": "album" if group else "single",
                "messages": members,
                "grouped_id": group,
                "checkpoint": checkpoint,
            }

    while not max_id or cursor + 1 < max_id:
        received = 0
        async for msg in client.iter_messages(
            source, min_id=cursor, max_id=max_id, reverse=True, limit=page_size,
        ):
            if stop_event and stop_event.is_set():
                return
            if msg.id <= cursor:
                continue
            if max_id and msg.id >= max_id:
                break
            cursor = msg.id
            received += 1
            buffered.append(msg)
            for item in take_ready():
                yield item
        if received < page_size:
            break
        # Expand only when we actually need more (e.g. filtered posts or an
        # album crossing the first page). The caller breaks as soon as full.
        page_size = min(PAGE_SIZE, ALBUM_NEIGHBOURHOOD) if buffered and remaining > 0 else PAGE_SIZE

    for item in take_ready(final=True):
        yield item
