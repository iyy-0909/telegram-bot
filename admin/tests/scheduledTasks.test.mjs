import assert from "node:assert/strict"
import test from "node:test"
import {
  buttonUrlValid, deadlineError, nextSchedule, scheduleDraft, scheduleError, schedulePayload,
} from "../../frontend-shared/scheduledTasks.mjs"

test("one-time tasks default to a future Beijing minute even across midnight", () => {
  const now = Date.parse("2026-12-31T15:56:43Z")
  const draft = scheduleDraft(null, now)
  assert.equal(draft.repeat, "once")
  assert.equal(draft.enabled, true)
  assert.equal(nextSchedule(draft, now), "2027-01-01 00:06")
  assert.equal(nextSchedule(draft, Date.parse("2026-12-31T16:06:00Z")), "")
  for (const schedule_date of ["", "2027-02-29", "2027-14-01"]) {
    assert.equal(nextSchedule({ ...draft, schedule_date }, now), "")
  }
})

test("daily tasks respect the start date and roll forward after today's minute", () => {
  const data = { repeat: "daily", schedule_date: "2028-02-28", send_time: "00:30" }
  assert.equal(nextSchedule(data, Date.parse("2027-01-01T12:00Z")), "2028-02-28 00:30")
  assert.equal(nextSchedule(data, Date.parse("2028-02-28T16:29Z")), "2028-02-29 00:30")
  assert.equal(nextSchedule(data, Date.parse("2028-02-28T16:30Z")), "2028-03-01 00:30")
  assert.equal(nextSchedule(data, Date.parse("2029-02-28T16:30Z")), "2029-03-02 00:30")
})

test("optional deadline must be after the send time on the same day", () => {
  for (const end_time of ["", null, "23:59"]) {
    assert.equal(deadlineError({ send_time: "19:25", end_time }), "")
  }
  for (const end_time of ["19:25", "00:00", "19:24"]) {
    assert.ok(deadlineError({ send_time: "19:25", end_time }))
  }
})

test("preview links only allow complete HTTP(S) and Telegram destinations", () => {
  for (const url of [
    " HTTP://example.org/event ", "https://t.me/+sample", "tg://resolve?domain=sample",
    "https://example.org:8080/?q=分享#详情", "https://example.org/@sample",
  ]) assert.equal(buttonUrlValid(url), true, url)
  for (const url of [
    "javascript:alert(1)", "data:text/html,x", "//example.org", "tg://", "https://", "https:///foo",
    "https://user:password@example.org", "https://@example.org", "https://e.org:0", "https://e.org:123456",
    "https://e.org/bad path", "https://e.org/\\test", "https://e.org/\npath", "https://e.org/" + "x".repeat(2048),
  ]) assert.equal(buttonUrlValid(url), false, url)
})

test("editing retains pause, isolates button edits and only sends editable fields", () => {
  const row = {
    id: 123, my_channel_id: 50, channel_title: "晨报", status: "paused", repeat: "daily",
    schedule_date: "2027-01-18", send_time: "09:00", end_time: null, content: "早上好\n欢迎参加",
    buttons: [{ text: "查看详情", url: "https://example.org" }], last_error: "上次失败",
  }
  const draft = scheduleDraft(row)
  draft.buttons[0].text = " 详情  "
  draft.buttons.push({ text: "联系", url: " tg://resolve?domain=sample " })
  assert.deepEqual(schedulePayload(draft), {
    my_channel_id: 50, repeat: "daily", enabled: false, content: row.content,
    schedule_date: "2027-01-18", send_time: "09:00", end_time: null,
    buttons: [{ text: "详情", url: "https://example.org" }, { text: "联系", url: "tg://resolve?domain=sample" }],
  })
  assert.deepEqual(row.buttons, [{ text: "查看详情", url: "https://example.org" }])
  assert.equal(scheduleDraft({ ...row, status: "completed", enabled: false }).enabled, true)
})

test("errors show the server reason or a readable permission or network hint", () => {
  assert.equal(scheduleError({ response: { data: { detail: "任务正在发送" } } }), "任务正在发送")
  assert.match(scheduleError({ response: { status: 403 } }), /权限/)
  assert.match(scheduleError(new Error("Network Error")), /重试/)
})

test("clone schedules preserve account, target order and album default without mutating saved options", async () => {
  const { cloneDraft, validSource } = await import("../../frontend-shared/scheduledTasks.mjs")
  const draft = cloneDraft(null, [{ id: 20 }, { id: 21, is_default: true }])
  assert.equal(draft.clone.account_id, 21)
  assert.equal(draft.clone.filter_qr_code, false)
  assert.equal(draft.clone.filter_chat_screenshot, false)
  draft.channelIds.push(8, 7, 6)
  draft.clone.source_url = " https://t.me/c/123/456?single "
  draft.clone.ai_rewrite_enabled = true
  const payload = schedulePayload(draft)
  assert.equal(payload.my_channel_id, 8)
  assert.deepEqual(payload.clone.additional_channel_ids, [7, 6])
  assert.equal(payload.clone.source_url, "https://t.me/c/123/456?single")
  assert.ok(validSource(payload.clone.source_url))
  assert.ok(validSource("https://t.me/example/1"))
  for (const bad of ["t.me/example", "t.me/c/42", "https://t.me/example/0", "https://t.me.evil/example/1"]) {
    assert.equal(validSource(bad), false)
  }
  assert.equal("channelIds" in payload, false)
  assert.equal("enable_listener" in payload.clone, false)
  const edited = cloneDraft(payload, [])
  edited.channelIds.pop()
  edited.clone.ai_rewrite_enabled = false
  assert.equal(payload.clone.ai_rewrite_enabled, true)
  assert.deepEqual(payload.clone.additional_channel_ids, [7, 6])
})

test("fixed intervals are anchored to the first Beijing minute across midnight and missed slots", async () => {
  const { intervalLabel } = await import("../../frontend-shared/scheduledTasks.mjs")
  const draft = scheduleDraft({
    repeat: "interval", interval_minutes: 45, schedule_date: "2027-01-31", send_time: "23:45",
  })
  assert.equal(nextSchedule(draft, Date.parse("2027-01-31T15:44:59Z")), "2027-01-31 23:45")
  assert.equal(nextSchedule(draft, Date.parse("2027-01-31T16:30:00Z")), "2027-02-01 01:15")
  assert.equal(intervalLabel(45), "每 45 分钟")
  assert.equal(intervalLabel(120), "每 2 小时")
  assert.equal(intervalLabel(2880), "每 2 天")
  for (const intervalValue of ["", "0", "-1", "1.5", "1e2", "4294967296"]) {
    assert.equal(nextSchedule({ ...draft, intervalValue }, 0), "")
  }
})

test("both scheduled post types convert units, discard inactive fields and support editing", async () => {
  const { cloneDraft } = await import("../../frontend-shared/scheduledTasks.mjs")
  for (const draft of [scheduleDraft(), cloneDraft(null, [{ id: 9 }])]) {
    Object.assign(draft, { repeat: "interval", intervalUnit: 60, intervalValue: "3", end_time: "23:00" })
    const payload = schedulePayload(draft)
    assert.equal(payload.interval_minutes, 180)
    assert.equal(payload.end_time, null)
    assert.equal("intervalUnit" in payload, false)
    assert.equal("intervalValue" in payload, false)
    const edited = scheduleDraft(payload)
    assert.equal(edited.intervalUnit, 60)
    assert.equal(edited.intervalValue, "3")
    assert.equal(schedulePayload({ ...edited, intervalUnit: 1440 }).interval_minutes, 4320)
    assert.equal("interval_minutes" in schedulePayload({ ...draft, repeat: "daily" }), false)
  }
})

test("only a one-off clone can opt in to sending immediately without stale times", async () => {
  const { cloneDraft, sendsImmediately } = await import("../../frontend-shared/scheduledTasks.mjs")
  const draft = cloneDraft(null, [{ id: 1 }])
  draft.channelIds = [11, 12]
  draft.clone.source_url = "https://t.me/example/123"
  assert.equal(sendsImmediately(draft), false)
  Object.assign(draft, { send_now: true, enabled: false, end_time: "08:15", send_time: "09:00" })
  const payload = schedulePayload(draft)
  assert.equal(payload.send_now, true)
  assert.equal(payload.enabled, true)
  assert.equal(payload.end_time, null)
  assert.ok(!("schedule_date" in payload || "send_time" in payload || "interval_minutes" in payload))
  assert.equal(nextSchedule(draft), "")
  assert.deepEqual(payload.clone.additional_channel_ids, [12])
  assert.equal(draft.enabled, false)
  assert.equal(sendsImmediately(cloneDraft({ ...payload, status: "completed" }, [])), false)
  for (const other of [{ ...draft, repeat: "interval" }, { ...draft, repeat: "daily" },
    { ...scheduleDraft(), send_now: true }]) {
    assert.equal(sendsImmediately(other), false)
    assert.equal(schedulePayload(other).send_now, undefined)
    assert.ok(schedulePayload(other).send_time)
  }
})
