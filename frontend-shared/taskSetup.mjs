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
