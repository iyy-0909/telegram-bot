import { watermarkError } from "../../../frontend-shared/videoWatermark.mjs"
import { normalizeChannelInput, taskChannels, taskFieldErrors } from "../../../frontend-shared/taskSetup.mjs"

function bounded(value, fallback, min, max) {
  if (value == null || value === "" || !Number.isFinite(Number(value))) return fallback
  return Math.min(max, Math.max(min, Math.round(Number(value))))
}

export function taskAiValues(task, defaultProvider = "grok") {
  const id = Number(task.ai_prompt_template_id)
  return {
    ai_rewrite_enabled: Boolean(task.ai_rewrite_enabled),
    ai_rewrite_provider: (task.ai_rewrite_provider || defaultProvider) === "deepseek" ? "deepseek" : "grok",
    ai_rewrite_model: String(task.ai_rewrite_model || "").trim(),
    ai_rewrite_prompt: task.ai_rewrite_prompt || "",
    ai_prompt_template_id: Number.isInteger(id) && id > 0 ? id : null,
    ai_prompt_mode: task.ai_prompt_mode ?? (task.id ? "fixed" : "auto"),
    ai_rewrite_max_chars: bounded(task.ai_rewrite_max_chars, 800, 100, 4000),
    ai_rewrite_ratio: bounded(task.ai_rewrite_ratio, 70, 0, 100),
    ai_rewrite_failure_mode: task.ai_rewrite_failure_mode === "skip" ? "skip" : "fallback",
  }
}

export function taskConfig(type, data, initial) {
  const payload = { ...data, ...taskAiValues(data) }
  // Only the worker controls the progress cursor and the current clone state.
  delete payload.last_message_id
  if (type === "clone") {
    if (data.id) delete payload.status
    // Older tasks can have a sub-minute delay. Avoid rounding on unrelated edits.
    if (data.id && data.single_delay === initial.single_delay) delete payload.single_delay
    else payload.single_delay = Math.round(Number(data.single_delay) * 60)
  }
  if (data.id && data.enabled === initial.enabled) {
    delete payload.enabled
    delete payload.status
  }
  return payload
}

export function targetChannelOptions(channels, targets) {
  const existing = new Map(taskChannels(targets).map(value => [value.toLowerCase(), value]))
  const options = new Map()
  for (const item of channels) {
    const username = normalizeChannelInput(item.username)
    const id = normalizeChannelInput(item.chat_id)
    if (!username && !id) continue
    // Keep the saved spelling or numeric ID, even if Telegram now reports a username.
    const saved = existing.get(username.toLowerCase()) || existing.get(id)
    const value = saved || username || id
    const stopped = item.status === "disabled"
    const title = [item.title, username || value].filter(Boolean).join(" · ") + (stopped ? "（已停用）" : "")
    options.set(value.toLowerCase(), { value, title, id, disabled: stopped && !saved })
  }
  for (const [key, value] of existing) {
    if (!options.has(key)) options.set(key, { value, title: value + "（未加入我的频道）" })
  }
  return [...options.values()]
}

export function validateTaskFields(type, form, hasDefault, canProcess) {
  const errors = taskFieldErrors(type, form.source_channel, form.target_channels, form.account_id, hasDefault)
  if (type === "clone") {
    const ids = []
    for (const key of ["start_message_url", "end_message_url"]) {
      const link = String(form[key] || "").trim()
      const id = Number(link.match(/\/(\d+)(?:\?.*)?$/)?.[1])
      if (link && !(id > 0)) errors[key] = "请输入包含消息编号的链接，例如 https://t.me/example/123"
      ids.push(id)
    }
    if (ids[0] > ids[1]) errors.end_message_url = "结束编号不能小于开始编号"
    if (!(form.single_delay >= 1)) errors.single_delay = "内容间隔至少为 1 分钟"
  }
  if (!canProcess) return errors
  const issue = watermarkError(form.video_watermark)
  if (issue) errors.video_watermark = issue
  if (form.ai_rewrite_enabled && !(form.ai_rewrite_max_chars >= 100 && form.ai_rewrite_max_chars <= 4000)) {
    errors.ai_rewrite_max_chars = "请填写 100 至 4000 之间的字数"
  }
  if (typeof form.replace_words === "string" && form.replace_words.trim()) {
    try {
      const words = JSON.parse(form.replace_words)
      if (!words || typeof words !== "object" || Array.isArray(words)) throw new Error()
      if (Array.isArray(words.rules)) {
        const empty = words.rules.findIndex(rule => !String(rule?.match ?? "").trim())
        if (empty !== -1) errors.replace_words = `请填写第 ${empty + 1} 条规则的命中文本，或删除该规则`
      }
    } catch {
      errors.replace_words = '请填写有效的替换词，例如 {"原词":"新词"}'
    }
  }
  return errors
}
