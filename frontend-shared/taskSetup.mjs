export function cloneStartLabel(status) {
  return ({ paused: "继续", done: "增量克隆", error: "重试", stopped: "重新启动" })[status] || "启动"
}

export function taskName(type, name, source) {
  return String(name || "").trim() || (source ? source + (type === "listener" ? " 实时监听" : " 历史克隆") : "")
}

export function needsSubscriptionCheck(original, accountId, sources, enabled) {
  if (!enabled) return false
  if (!original?.enabled || Number(original.account_id) !== Number(accountId) || sources.length !== 1) return true
  const key = value => normalizeChannelInput(value).toLowerCase()
  return key(original.source_channel) !== key(sources[0])
}

// Compare the normalized payload with the snapshot taken when the editor opened.
// A background list refresh must not turn a rename into a start/stop operation.
export function listenerChanges(initial, payload) {
  const changes = {}
  for (const [key, value] of Object.entries(payload)) {
    if (["id", "status", "edit_version"].includes(key)) continue
    if (JSON.stringify(value) !== JSON.stringify(initial[key])) changes[key] = value
  }
  if ("enabled" in changes) changes.status = changes.enabled ? "running" : "stopped"
  if (initial.edit_version != null) changes.edit_version = initial.edit_version
  return changes
}

// The operator reviews the merged draft before a second save. A rejected
// toggle is never replayed against the latest version of the task.
export function listenerDraftChanges(initial, draft) {
  const { enabled, status, edit_version, ...changes } = listenerChanges(initial, draft)
  return changes
}

export async function reviewListenerEdit(id, confirm, load) {
  const agreed = await confirm(
    "本次修改尚未保存。可保留你编辑的内容，重新载入最新启停状态及其他未修改的设置。核对后再点保存。",
    "监听任务已更新",
    { type: "warning", confirmButtonText: "保留修改并核对", cancelButtonText: "继续编辑" },
  ).then(() => true, () => false)
  if (!agreed) return null
  const { data } = await load()
  const row = (Array.isArray(data) ? data : data?.items || []).find(task => task.id === id)
  if (!row?.edit_version) throw new Error("未能读取最新任务，修改内容已保留，请先核对任务是否存在")
  return row
}

function messageLink(value) {
  const link = value.match(/^(?:(?:https?:\/\/)?(?:t\.me|telegram\.me)\/(?:(?:s\/)?([a-z]\w{3,31})|c\/([1-9]\d{0,13}))|@([a-z]\w{3,31}))\/([1-9]\d{0,9})\/?(?:\?(?:single|t=\d+|embed=1)(?:&(?:single|t=\d+|embed=1))*)?$/i)
  if (!link || Number(link[4]) > 2147483647) return null
  const channel = link[2] ? "-100" + link[2] : "@" + (link[1] || link[3]).toLowerCase()
  return { channel, id: Number(link[4]) }
}

export function cloneRangeErrors(form) {
  const errors = {}
  const source = normalizeChannelInput(form.source_channel).toLowerCase()
  const channels = new Map()
  const kind = channel => channel.startsWith("@") ? "name" : "id"
  if (source) channels.set(kind(source), source)
  let start
  for (const key of ["start_message_url", "end_message_url"]) {
    const text = String(form[key] || "").trim()
    if (!text) continue
    const link = messageLink(text)
    if (!link) {
      errors[key] = "请填写源频道的消息链接，例如 https://t.me/example/123"
      continue
    }
    // A public username and a numeric ID can denote the same channel.
    const known = channels.get(kind(link.channel))
    if (known && known !== link.channel) {
      errors[key] = "链接中的频道与源频道不一致"
      continue
    }
    if (start > link.id) errors[key] = "结束编号不能小于开始编号"
    channels.set(kind(link.channel), link.channel)
    if (key === "start_message_url") start = link.id
  }
  if ("clone_limit" in form && (!Number.isSafeInteger(form.clone_limit) || form.clone_limit < 0 || form.clone_limit > 2147483647)) {
    errors.clone_limit = "请输入 0 到 2147483647 之间的整数，0 表示不限"
  }
  return errors
}

export function taskChannels(value) {
  let items = []

  if (Array.isArray(value)) {
    items = value
  } else {
    const text = String(value || "").trim()
    if (text.startsWith("[") && text.endsWith("]")) {
      try {
        const parsed = JSON.parse(text)
        items = Array.isArray(parsed) ? parsed : [text]
      } catch {
        items = [text]
      }
    } else if (text) {
      items = text.split(/[\n,，\s]+/)
    }
  }

  return uniqueChannels(items)
}

export function uniqueChannels(items) {
  const seen = new Set()
  const result = []

  for (const item of items || []) {
    const channel = normalizeChannelInput(item)
    const key = channel.toLowerCase()

    if (!channel || seen.has(key)) {
      continue
    }

    seen.add(key)
    result.push(channel)
  }

  return result
}

export function normalizeChannelInput(value) {
  let text = String(value || "").trim()
  if (!text) return ""
  if (/^-?\d+$/.test(text)) return text

  text = text.replace(/^https?:\/\//i, "")
  text = text.replace(/^telegram\.me\//i, "t.me/")

  if (/^t\.me\//i.test(text)) {
    const parts = text.replace(/^t\.me\//i, "").split(/[/?#]/).filter(Boolean)
    if (parts[0] === "s" && parts[1]) parts.shift()
    if (parts[0]?.toLowerCase() === "c" && parts[1] && /^\d+$/.test(parts[1])) {
      return `-100${parts[1]}`
    }
    text = parts[0] || ""
  }

  if (text.startsWith("@")) text = text.slice(1)
  if (text.includes("/")) text = text.split("/")[0]
  text = text.trim()

  if (!text) return ""
  if (/^-?\d+$/.test(text)) return text
  return `@${text}`
}

export function findListenerChannelConflict(sources, targets) {
  const keys = new Set(taskChannels(sources).map(channel => channel.toLowerCase()))
  return taskChannels(targets).find(channel => keys.has(channel.toLowerCase())) || ""
}

export function taskFieldErrors(kind, sources, targets, accountId, hasDefault) {
  const errors = {}
  if (!taskChannels(sources).length) errors.source_channel = "请填写源频道"
  if (!taskChannels(targets).length) errors.target_channels = "请选择或填写目标频道"
  if (kind === "listener") {
    const conflict = findListenerChannelConflict(sources, targets)
    if (conflict) errors.target_channels = "源频道不能同时作为目标频道：" + conflict
    if (!accountId) errors.account_id = "请选择监听账号"
  } else if (!accountId && !hasDefault) {
    errors.account_id = "没有可用的默认账号，请选择采集账号"
  }
  return errors
}

// Start optional requests alongside required form data. Keep failures local to
// the field and never share an option list between dialogs or user sessions.
export function preloadOptions(fetchOptions) {
  const pending = fetchOptions().then(({ data }) => ({ data }), error => ({ error }))
  return async () => {
    const result = await pending
    if ("error" in result) throw result.error
    return result.data
  }
}
