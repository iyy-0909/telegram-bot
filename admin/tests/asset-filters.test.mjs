import assert from "node:assert/strict"
import test from "node:test"
import { filterAssets } from "../src/utils/assetFilters.mjs"

test("账号按状态与自动回复组合筛选，保留两种回复同时开启的记录", () => {
  const rows = [
    { id: 1, name: "示例", greeting_enabled: true, away_enabled: true, enabled: true },
    { id: 2, name: "示例", greeting_enabled: true, enabled: false },
    { id: 3, name: "示例", enabled: true },
  ]
  for (const detail of ["greeting", "away"]) {
    const result = filterAssets("accounts", rows, { keyword: "示例", status: "enabled", detail })
    assert.deepEqual(result, [rows[0]])
    assert.equal(result[0], rows[0])
  }
  assert.deepEqual(filterAssets("accounts", rows, { detail: "off" }), [rows[2]])
  assert.equal(filterAssets("accounts", rows, { status: undefined, detail: "", keyword: " " }), rows)
})

test("账号只有在允许读取通知时才能按通知资料匹配", () => {
  const rows = [{ id: 9, name: "测试", enabled: true, session_path: "private_value" }]
  const notifications = new Map([[9, { configured: true, destination: "example_topic" }]])
  const query = { keyword: "example_topic", status: "enabled" }
  assert.deepEqual(filterAssets("accounts", rows, query, { notifications }), rows)
  assert.deepEqual(filterAssets("accounts", rows, query), [])
  assert.deepEqual(filterAssets("accounts", rows, { keyword: "private_value" }, { notifications }), [])
})

test("Bot 按错误记录、启用状态和用户名筛选，不搜索令牌", () => {
  const rows = [
    { id: 1, enabled: true, username: "@example_bot", token: "private_value", last_error: "权限不足" },
    { id: 2, enabled: false, last_error: "" },
  ]
  assert.deepEqual(filterAssets("bots", rows, { keyword: "https://t.me/example_bot", detail: "error", status: "enabled" }), [rows[0]])
  assert.deepEqual(filterAssets("bots", rows, { detail: "clear" }), [rows[1]])
  assert.deepEqual(filterAssets("bots", rows, { keyword: "private_value" }), [])
})

test("频道绑定筛选使用 Bot 编号，支持已停用和关联信息缺失的记录", () => {
  const bots = [{ id: 20, name: "示例", username: "example_bot", enabled: false }]
  const rows = [{ id: 1, bot_id: 20, enabled: true }, { id: 2, bot_id: 21, enabled: true }]
  assert.deepEqual(filterAssets("bindings", rows, { detail: 20, keyword: "@example_bot", status: "enabled" }, { bots }), [rows[0]])
  assert.deepEqual(filterAssets("bindings", rows, { keyword: "Bot #21" }, { bots }), [rows[1]])
  assert.deepEqual(filterAssets("bindings", rows, { detail: 21, keyword: "示例" }, { bots }), [])
})

test("客服接收状态遵循身份可用性和配置状态，独立 Bot 不参与绑定搜索", () => {
  const bots = [{ id: 42, name: "示例" }]
  const active = { status: "enabled", polling_enabled: true, bot_available: true }
  const rows = [
    { ...active, id: 1, bot_id: 42 },
    { ...active, id: 2, bot_available: false },
    { ...active, id: 3, status: "error" },
    { ...active, id: 4, status: "disabled" },
    { ...active, id: 5, polling_enabled: false },
  ]
  for (const [i, detail] of ["enabled", "blocked", "error", "disabled", "stopped"].entries()) {
    assert.deepEqual(filterAssets("support", rows, { detail }), [rows[i]])
  }
  assert.deepEqual(filterAssets("support", rows, { keyword: "示例", status: "enabled" }, { bots }), [rows[0]])
  assert.deepEqual(filterAssets("support", rows, { detail: "blocked", status: "error" }), [])
})
