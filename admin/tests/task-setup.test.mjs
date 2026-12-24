import { test } from "node:test"
import assert from "node:assert/strict"
import { taskChannels, taskFieldErrors, cloneStartLabel, taskName, needsSubscriptionCheck } from "../../frontend-shared/taskSetup.mjs"
import { collectionCell, nextSubmission } from "../../frontend-shared/searchSubmission.mjs"

test("task setup normalizes links and rejects only listener self-delivery", () => {
  assert.deepEqual(taskChannels("https://t.me/s/news/80，@NEWS https://t.me/c/321/5"), ["@news", "-100321"])
  assert.deepEqual(taskChannels('["@test","https://telegram.me/Test/5"]'), ["@test"])
  assert.deepEqual(taskChannels("[]"), [])
  assert.deepEqual(taskFieldErrors("clone", "@news", ["news"], null, true), {})
  assert.ok(taskFieldErrors("clone", "@source", ["news"], null, false).account_id)
  assert.match(taskFieldErrors("listener", ["@first", "@news"], "https://t.me/NEWS/8", 1).target_channels, /源频道/)
  assert.deepEqual(Object.keys(taskFieldErrors("listener", [""], "[]", null, true)), ["source_channel", "target_channels", "account_id"])
})

test("subscription check only runs when source, account or activation changes", () => {
  const row = { enabled: true, source_channel: "@city_daily", account_id: 7 }
  assert.equal(needsSubscriptionCheck(row, 7, ["https://t.me/CITY_daily"], true), false)
  assert.equal(needsSubscriptionCheck(row, 8, ["@city_daily"], true), true)
  assert.equal(needsSubscriptionCheck(row, 7, ["@city_daily", "@other"], true), true)
  assert.equal(needsSubscriptionCheck(null, 7, ["@other"], false), false)
  assert.equal(needsSubscriptionCheck({ ...row, enabled: false }, 7, ["@city_daily"], true), true)
  assert.equal(taskName("clone", "", "@news"), "@news 历史克隆")
  assert.equal(taskName("listener", " chosen ", "@news"), "chosen")
  assert.equal(cloneStartLabel("paused"), "继续")
})

test("continuous entry never carries a previous bot's permissions or review result", () => {
  const form = { my_channel_id: 1, account_id: 8, manual_account_id: "", search_bot_id: 12,
    review_status: "approved", collection_status: "collected", admin_rights: { add_admins: true } }
  const defaults = { search_bot_id: null, review_status: "pending", collection_status: "unknown", admin_rights: {} }
  assert.deepEqual(nextSubmission(form, defaults), {
    ...defaults, submission_mode: "manual", my_channel_id: 1, account_id: 8, manual_account_id: "",
  })
  assert.equal(collectionCell(null).text, "未提交")
  assert.equal(collectionCell({ is_current: true, block_status: "blocked" }).text, "已拉黑")
  assert.equal(collectionCell({ review_status: "reviewing" }).text, "审核中")
})

test("task options start before the editor mounts, remain independent and surface failed loads", async () => {
  const { preloadOptions } = await import("../../frontend-shared/taskSetup.mjs")
  let requests = 0
  const first = preloadOptions(async () => ({ data: [++requests] }))
  const next = preloadOptions(async () => ({ data: [++requests] }))
  const failed = preloadOptions(async () => { throw new Error("forbidden") })
  assert.equal(requests, 2)
  await new Promise(resolve => setImmediate(resolve))
  assert.deepEqual(await next(), [2])
  assert.deepEqual(await first(), [1])
  await assert.rejects(failed(), /forbidden/)
})
