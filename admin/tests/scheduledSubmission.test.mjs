import assert from "node:assert/strict"
import test from "node:test"
import {
  draftForEdit, receiptText, rebaseSchedule, scheduleConfirmation, scheduleDestination,
  scheduleSubmission,
} from "../../frontend-shared/scheduledSubmission.mjs"

const channels = [
  { id: 2, title: "第二频道", chat_id: "-1002", bot_name: "bot2", bot_id: 222, binding: "b".repeat(64) },
  { id: 1, title: "第一频道", chat_id: "-1001", bot_name: "bot1", bot_id: 111, binding: "a".repeat(64) },
]
const target_bindings = [channels[1].binding]
const task = {
  id: 7, my_channel_id: 1, status: "pending", revision: "c".repeat(64), content: "原内容",
  repeat: "daily", schedule_date: "2030-01-01", send_time: "10:30", buttons: [],
}

test("只改文案仅携带变化和预览版本，冲突核对保留新状态与本地文案", () => {
  const original = draftForEdit(task)
  const draft = { ...original, content: "新内容" }
  const changes = scheduleSubmission(draft, { task, original, channels })
  assert.deepEqual(changes, { content: "新内容", target_bindings, revision: task.revision })
  const latest = { ...task, status: "paused", send_time: "11:00", revision: "d".repeat(64) }
  const merged = rebaseSchedule(original, draft, latest)
  assert.equal(merged.enabled, false)
  assert.equal(merged.content, "新内容")
  assert.equal(merged.send_time, "11:00")
  assert.deepEqual(scheduleSubmission(merged, { original: draftForEdit(latest), task: latest, channels }),
    { ...changes, revision: latest.revision })
  assert.throws(() => scheduleSubmission(draft, { task, original, channels: [] }), /重新选择/)
  assert.throws(() => scheduleSubmission(draft, { task: { ...task, revision: null }, original, channels }), /刷新/)
})

test("频道绑定按实际选择顺序核对，指定 Bot 必须有预览版本", () => {
  const cloneTask = { ...task, content: "", clone: {
    source_url: "https://t.me/example/12", bot_id: 77, account_id: 8, additional_channel_ids: [2],
  } }
  const bot = { id: 77, name: "指定账号", username: "@sender", binding: "d".repeat(64) }
  const original = draftForEdit(cloneTask)
  const draft = structuredClone(original)
  const params = { original, task: cloneTask, channels }
  assert.throws(() => scheduleSubmission(draft, params), /重新选择/)
  assert.deepEqual(scheduleSubmission(draft, { ...params, bot }), {
    revision: task.revision, target_bindings: [channels[1].binding, channels[0].binding], bot_binding: bot.binding,
  })
  draft.channelIds.reverse()
  const switched = scheduleSubmission(draft, { ...params, bot })
  assert.equal(switched.my_channel_id, 2)
  assert.deepEqual(switched.clone.additional_channel_ids, [1])
  assert.deepEqual(switched.target_bindings, channels.map(c => c.binding))
  assert.match(scheduleDestination(channels[1], bot), /第一频道.*-1001.*指定账号.*@sender/)
  assert.match(scheduleDestination(channels[1]), /bot1.*111/)
})

test("更换格式、移除视频及重新安排单次任务需要显式保留变化", () => {
  const row = { ...task, content_is_html: true, video: { name: "video.mp4" } }
  const original = draftForEdit(row)
  const changes = scheduleSubmission({ ...original, content_is_html: false },
    { task: row, original, channels, removeVideo: true })
  assert.deepEqual(changes, { target_bindings, revision: task.revision, remove_video: true, content_is_html: false })
  const immediate = {
    ...task, status: "completed", content: "", repeat: "once", send_now: true,
    clone: { source_url: "https://t.me/example/12", account_id: 8 },
  }
  const initial = draftForEdit(immediate)
  const params = { original: initial, task: immediate, channels }
  const timed = scheduleSubmission(initial, params)
  assert.ok(timed.schedule_date && timed.send_time && timed.enabled)
  assert.equal(timed.send_now, undefined)
  const send = scheduleSubmission({ ...initial, send_now: true }, params)
  assert.equal(send.enabled, true)
  assert.equal(send.send_now, true)
  assert.equal(send.schedule_date, undefined)
})

test("立即发送只保存随机编号，超时及刷新复用，确认后可另发，相同浏览器的用户互不影响", () => {
  const cache = new Map()
  const storage = {
    getItem: key => cache.get(key) || null,
    setItem: (key, value) => cache.set(key, value),
    removeItem: key => cache.delete(key),
  }
  let next = 1
  const random = { getRandomValues: bytes => bytes.fill(next++) }
  const first = scheduleConfirmation("user1", storage, random)
  const id = first.begin()
  assert.match(id, /^[a-f0-9]{32}$/)
  first.rejected(id, 504)
  assert.deepEqual(Array.from(cache.values()), [id])
  assert.equal(first.begin(), id)
  const refreshed = scheduleConfirmation("user1", storage, random)
  assert.equal(refreshed.pending(), id)
  assert.equal(refreshed.begin(), id)
  refreshed.rejected(id, 422)
  assert.equal(refreshed.pending(), id)
  refreshed.rejected(id, 409, "request")
  assert.equal(refreshed.begin(), id)
  const second = scheduleConfirmation("user2", storage, random)
  assert.equal(second.pending(), null)
  assert.notEqual(second.begin(), id)
  refreshed.clear(id)
  assert.equal(first.pending(), null)
  const nextId = first.begin()
  assert.notEqual(nextId, id)
  refreshed.clear(id)
  assert.equal(first.pending(), nextId)
  first.rejected(nextId, 409, "destination")
  assert.equal(first.pending(), null)
  assert.throws(() => scheduleConfirmation("x", {}, random).begin(), /会话存储/)
  assert.throws(() => scheduleConfirmation(null, storage, random).begin(), /刷新/)
  assert.match(receiptText({ id: 5, status: "completed" }), /#5 已完成/)
})
