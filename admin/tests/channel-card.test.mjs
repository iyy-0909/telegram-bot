import assert from "node:assert/strict"
import test from "node:test"
import {
  channelsForTab, collectionSearchValues, missingSubmitterLabel, submitterIdentifier,
} from "../../frontend-shared/channelCard.mjs"

test("仅已停用频道移入独立标签，异常与待检测频道仍可处理", () => {
  const rows = ["enabled", "disabled", "error", "pending", null].map(status => ({ status }))
  assert.deepEqual(channelsForTab(rows, true), [rows[1]])
  assert.deepEqual(channelsForTab(rows, false), [rows[0], ...rows.slice(2)])
})

test("提交账号优先显示真实用户名，保留原数字 ID 用于搜索", () => {
  const record = { account_username: "Editor_1", telegram_user_id: "12345678", username: "@index_bot" }
  assert.equal(submitterIdentifier(record), "@Editor_1")
  assert.equal(submitterIdentifier({ account_username: "@editor" }), "@editor")
  assert.equal(submitterIdentifier({ manual_account_id: "https://t.me/editor" }), "@editor")
  const values = collectionSearchValues({ collected_bots: [record] })
  for (const value of ["@index_bot", "@Editor_1", "12345678"]) assert.ok(values.includes(value))
})

test("没有用户名时区分未登记和仅有数字 ID 的账号", () => {
  for (const record of [{ telegram_user_id: "123" }, { manual_account_id: "456" }, { account_id: 12 }]) {
    assert.equal(submitterIdentifier(record), "")
    assert.equal(missingSubmitterLabel(record), "暂无用户名")
  }
  assert.equal(missingSubmitterLabel({}), "未登记")
})
