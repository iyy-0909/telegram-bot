import { cloneDraft, scheduleDraft, schedulePayload } from "./scheduledTasks.mjs"

export function draftForEdit(task) {
  const draft = task?.clone ? cloneDraft(task, []) : scheduleDraft(task)
  // Nested watermark settings must not mutate the list row used for comparison.
  return JSON.parse(JSON.stringify(draft))
}

const same = (left, right) => JSON.stringify(left) === JSON.stringify(right)

export function scheduleSubmission(draft, { task, original, channels, bot, removeVideo }) {
  const payload = schedulePayload(draft, removeVideo)
  const ids = [payload.my_channel_id, ...(payload.clone?.additional_channel_ids || [])]
  const bindings = new Map(channels.map(channel => [channel.id, channel.binding]))
  const target_bindings = ids.map(id => bindings.get(id))
  if (target_bindings.some(value => !value) ||
      (payload.clone?.bot_id && (bot?.id !== payload.clone.bot_id || !bot.binding))) {
    throw new ScheduleInputError("频道或发送 Bot 信息不完整，请刷新页面后重新选择。")
  }
  const preview = { target_bindings }
  if (payload.clone?.bot_id) preview.bot_binding = bot.binding
  if (!task) return { ...payload, ...preview }
  if (!task.revision) throw new ScheduleInputError("缺少任务版本，请刷新页面后再编辑。")

  const before = schedulePayload(original)
  const changes = { ...preview, revision: task.revision }
  for (const [key, value] of Object.entries(payload)) {
    if (key !== "enabled" && !same(value, before[key])) changes[key] = value
  }
  if (before.content_is_html && !payload.content_is_html) changes.content_is_html = false
  if (task.send_now && !payload.send_now) {
    // Reopening an immediate task shows a new suggested time, even if unedited.
    changes.schedule_date = payload.schedule_date
    changes.send_time = payload.send_time
  }
  if (payload.send_now || !["pending", "paused"].includes(task.status)) changes.enabled = payload.enabled
  return changes
}

export function rebaseSchedule(original, draft, latest) {
  const merged = draftForEdit(latest)
  for (const [key, value] of Object.entries(draft)) {
    if (["enabled", "send_now", "clone"].includes(key)) continue
    if (!same(original[key], value)) merged[key] = value
  }
  for (const [key, value] of Object.entries(draft.clone || {})) {
    if (!same(original.clone[key], value)) merged.clone[key] = value
  }
  return merged
}

export function scheduleDestination(channel, bot) {
  if (!channel) return "频道不可用"
  const identity = channel.chat_id || channel.username
  const sender = bot?.name || channel.bot_name
  const username = bot ? bot.username : channel.bot_username
  const account = username || "#" + (bot?.id || channel.bot_id)
  return [channel.title, identity, sender + " " + account].filter(Boolean).join(" / ")
}

export class ScheduleInputError extends Error {}

// Keep only a random confirmation key in the current tab. A lost response or
// reload must not turn another click into a second creation attempt.
export function scheduleConfirmation(scope, storage, random = globalThis.crypto) {
  const key = "scheduled:confirmation:" + scope
  let freshId
  function pending() {
    try {
      return scope ? (storage || globalThis.sessionStorage).getItem(key) : null
    } catch {
      return null
    }
  }
  function begin() {
    if (!scope) throw new ScheduleInputError("请刷新任务列表后再确认发送。")
    freshId = undefined
    const existing = pending()
    if (existing) return existing
    try {
      const id = Array.from(random.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, "0")).join("")
      const tab = storage || globalThis.sessionStorage
      tab.setItem(key, id)
      freshId = id
      return id
    } catch {
      throw new ScheduleInputError("浏览器无法保存发送确认编号，请允许会话存储后重试。")
    }
  }
  function clear(id) {
    if (!id || id !== pending()) return
    try {
      (storage || globalThis.sessionStorage).removeItem(key)
    } catch {
      // A later reload can still resolve the same receipt safely.
    }
  }
  function rejected(id, status, reason) {
    // A definite error on a retry says nothing about the earlier lost response.
    // The original key still resolves that receipt, even after editing the draft.
    if (id && id === freshId && [400, 404, 409, 422].includes(status)
      && !["request", "deleted"].includes(reason)) clear(id)
  }
  return { pending, begin, clear, rejected }
}

export function receiptText(item) {
  const status = { pending: "已加入发送队列", sending: "正在发送", completed: "已完成",
    missed: "已错过", failed: "执行失败，请查看详情", paused: "已暂停" }[item.status]
  return "单条克隆 #" + item.id + " " + (status || "已登记，请查看任务列表")
}
