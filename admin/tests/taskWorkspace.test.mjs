import assert from "node:assert/strict"
import test from "node:test"
import { desktopTaskKeys, normalizeTaskKey, taskTabs } from "../../frontend-shared/taskWorkspace.mjs"
import { guideChapters } from "../../frontend-shared/usageGuide.mjs"
import { cloneDraft, schedulePayload } from "../../frontend-shared/scheduledTasks.mjs"

test("两端只显示一个定时入口，沿用多条克隆和监听任务", () => {
  const desktop = taskTabs(["scheduled-tasks", "single-clone", "rules", "clone"])
  const mobile = taskTabs(["more", "listeners", "singles", "clones", "schedules"], true)
  assert.deepEqual(desktopTaskKeys, ["scheduled-tasks", "clone", "rules"])
  assert.deepEqual(desktop.map(x => x.key), desktopTaskKeys)
  assert.deepEqual(mobile.map(x => x.key), ["schedules", "clones", "listeners"])
  assert.deepEqual(desktop.map(x => x.label), ["定时任务", "多条克隆", "监听任务"])
  assert.deepEqual(mobile.map(x => x.label), desktop.map(x => x.label))
  assert.match(desktop[0].hint, /克隆其他频道/)
  assert.equal(mobile[0].hint, desktop[0].hint)
})

test("旧入口映射到定时任务，权限仍按当前用户可用菜单判断", () => {
  for (const key of ["single-clone", "singles", "scheduled-tasks", "schedules"]) {
    assert.equal(normalizeTaskKey(key), "scheduled-tasks")
    assert.equal(normalizeTaskKey(key, true), "schedules")
  }
  assert.equal(normalizeTaskKey("clone"), "clone")
  assert.equal(normalizeTaskKey("listeners", true), "listeners")
  assert.equal(normalizeTaskKey(null), null)
  assert.deepEqual(taskTabs(["rules", "scheduled-tasks"]).map(x => x.key), ["scheduled-tasks", "rules"])
  assert.deepEqual(taskTabs(["listeners", "clones"], true).map(x => x.key), ["clones", "listeners"])
  assert.deepEqual(taskTabs(["home", "more"], true), [])
  assert.deepEqual(taskTabs(["schedules"], true).map(x => x.label), ["定时任务"])
  assert.doesNotMatch(taskTabs(["schedules"], true)[0].hint, /克隆/)
  assert.doesNotMatch(taskTabs(["scheduled-tasks"])[0].hint, /克隆/)
  assert.deepEqual(taskTabs(["clone"]).map(x => x.label), ["多条克隆"])
})

test("教程从定时任务进入两种内容来源，生成文案不触发投递", () => {
  for (const mobile of [false, true]) {
    const chapters = guideChapters({ mobile })
    const single = chapters.find(item => item.id === "single")
    const schedule = chapters.find(item => item.id === "schedule")
    assert.equal(single.page, "scheduled-tasks")
    assert.equal(single.page, schedule.page)
    assert.match(single.path, /定时任务 → 新增定时任务 → 开启「克隆其他频道」/)
    assert.match(schedule.intro, /默认关闭「克隆其他频道」/)
    assert.match(JSON.stringify(schedule.steps), /抖音文案.*不会发送/)
    for (const chapter of chapters) {
      assert.doesNotMatch(JSON.stringify(chapter), /新增单条克隆|single-clone/)
    }
  }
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
