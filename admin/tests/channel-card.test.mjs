import assert from "node:assert/strict"
import test from "node:test"
import {
  channelAvatarStyle, channelInitial, channelsForTab, collectionSearchValues, missingSubmitterLabel, submitterIdentifier,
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

test("分页在当前会话合并请求，超时、刷新和切换用户后重新加载", async () => {
  const { channelCache } = await import("../../frontend-shared/channelCache.mjs")
  let now = 0
  let count = 0
  const cache = channelCache(() => now)
  const read = (scope = "1:1", params = { page: 1 }) =>
    cache.read(scope, params, async () => ({ data: ++count }))
  assert.deepEqual(await Promise.all([read(), read()]), [1, 1])
  assert.equal(await read("1:1", { page: 2 }), 2)
  assert.equal(await read(), 1)
  now = 30001
  assert.equal(await read(), 3)
  assert.equal(await read("1:2"), 4)
  assert.equal(await read("2:2"), 5)
  cache.clear()
  assert.equal(await read("2:2"), 6)
  cache.clear()
  await assert.rejects(cache.read("1:1", { page: 1 }, async () => { throw new Error("offline") }))
  assert.equal(await read(), 7)
})

test("失效前的慢响应不能覆盖刷新后的频道列表", async () => {
  const { channelCache } = await import("../../frontend-shared/channelCache.mjs")
  const cache = channelCache()
  let release
  const old = cache.read("a", {}, () => new Promise(resolve => { release = resolve }))
  cache.clear()
  const current = () => cache.read("a", {}, async () => ({ data: "new" }))
  await current()
  release({ data: "old" })
  await old
  assert.equal(await current(), "new")
})

test("频道头像优先使用标题的完整字符，缺少标题时使用用户名或占位符", () => {
  assert.equal(channelInitial({ title: " 海风", username: "@music" }), "海")
  assert.equal(channelInitial({ title: "📷 摄影周刊" }), "📷")
  assert.equal(channelInitial({ title: " ", username: "@music" }), "M")
  assert.equal(channelInitial({ username: "@" }), "频")
  assert.equal(channelInitial({}), "频")
  assert.deepEqual(channelAvatarStyle({ id: 3 }), channelAvatarStyle({ id: "3", title: "新名称" }))
})
