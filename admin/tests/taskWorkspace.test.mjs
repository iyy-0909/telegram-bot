import assert from "node:assert/strict"
import test from "node:test"
import { taskTabs, scheduleRows } from "../../frontend-shared/taskWorkspace.mjs"
import { cloneDraft, schedulePayload } from "../../frontend-shared/scheduledTasks.mjs"

test("desktop and mobile group the same tasks and keep existing routes", () => {
  const desktop = taskTabs(["scheduled-tasks", "single-clone", "rules", "clone"])
  const mobile = taskTabs(["more", "listeners", "singles", "clones", "schedules"], true)
  assert.deepEqual(desktop.map(x => x.label), ["单条克隆", "多条克隆", "监听任务", "定时任务"])
  assert.deepEqual(mobile.map(x => x.label), desktop.map(x => x.label))
  assert.deepEqual(taskTabs(["rules", "scheduled-tasks"]).map(x => x.key), ["rules", "scheduled-tasks"])
  assert.deepEqual(taskTabs(["listeners", "clones"], true).map(x => x.key), ["clones", "listeners"])
  assert.deepEqual(taskTabs(["home", "more"], true), [])
  assert.deepEqual(taskTabs(["schedules"], true).map(x => x.label), ["定时任务"])
  assert.deepEqual(taskTabs(["clone"]).map(x => x.label), ["多条克隆"])
})

test("single posts and text schedules are disjoint before search and pagination", () => {
  const rows = [{ id: 1, clone: null }, { id: 2, clone: { name: "test" } }, { id: 3 }]
  assert.deepEqual(scheduleRows(rows, true), [rows[1]])
  assert.deepEqual(scheduleRows(rows, false), [rows[0], rows[2]])
})

test("single-post creation omits manual Bot selection and legacy edits keep it", () => {
  const accounts = [{ id: 8, is_default: true }]
  const fresh = cloneDraft(null, accounts)
  fresh.channelIds = [5, 7]
  const payload = schedulePayload(fresh)
  assert.equal("bot_id" in payload.clone, false)
  assert.deepEqual(payload.clone.additional_channel_ids, [7])
  payload.clone.bot_id = 9
  assert.equal(schedulePayload(cloneDraft(payload, accounts)).clone.bot_id, 9)
})
