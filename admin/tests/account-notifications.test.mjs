import test from "node:test"
import assert from "node:assert/strict"
import { filterKeywordError, indexNotifications, notificationFilters, searchAccounts } from "../../frontend-shared/accountNotifications.mjs"
import { hasFeature } from "../../admin-mobile/src/utils/access.js"

const accounts = [
  { id: 8, name: "采集", enabled: true, is_default: true },
  { id: 1, name: "资讯", enabled: false },
  { id: 5, name: "运营", enabled: true },
  { id: 2, name: "待同步", enabled: true },
]
const settings = [
  { account_id: 5, account_enabled: true, provider: "ntfy", configured: false },
  { account_id: 1, account_enabled: true, provider: "bark", configured: true, enabled: true, bark_key_hint: "****1234" },
  { account_id: 8, account_enabled: true, provider: "ntfy", configured: true, enabled: false, ntfy_url: "sample_topic", title_template: "test_title" },
  { account_id: 9, account_enabled: true, configured: true, enabled: true },
]
const rows = indexNotifications(accounts, settings)

test("过滤规则默认只拦截私聊机器人，未保存的修改不影响原设置", () => {
  const saved = notificationFilters()
  assert.deepEqual(saved, { private: "bots", group: "none", channel: "none", forwarded: false, via_bot: false, keywords: "" })
  const draft = notificationFilters(saved)
  draft.group = "bots"
  draft.keywords = "抽奖"
  assert.equal(saved.group, "none")
  assert.equal(saved.keywords, "")
  assert.deepEqual(notificationFilters(draft), draft)
})

test("过滤关键词忽略空行，校验行数和 Unicode 字符数", () => {
  assert.equal(filterKeywordError("  \n词\n".repeat(50)), "")
  assert.match(filterKeywordError("词\n".repeat(51)), /50/)
  assert.equal(filterKeywordError("🎉".repeat(2000)), "")
  assert.match(filterKeywordError("🎉".repeat(2001)), /2000/)
})

test("通知仅按账号 ID 关联，不改变账号数据，不补造缺失记录", () => {
  assert.deepEqual([...rows.keys()], [8, 1, 5])
  assert.equal(rows.get(8).destination, "sample_topic")
  assert.equal(rows.get(1).destination, "****1234")
  assert.equal(rows.get(8).templateLabel, "自定义内容")
  assert.equal(accounts[0].enabled, true)
  assert.equal("ntfy_url" in accounts[0], false)
  assert.equal(searchAccounts(accounts, "", rows), accounts)
})

test("可测试已配置但关闭的通知，禁用或未配置的账号不可测试", () => {
  assert.equal(rows.get(8).canTest, true)
  assert.equal(rows.get(8).active, false)
  assert.equal(rows.get(1).canTest, false)
  assert.equal(rows.get(1).active, false)
  assert.equal(rows.get(5).canTest, false)
  const saved = indexNotifications(accounts, [{ ...settings[2], enabled: true }])
  assert.equal(saved.get(8).active, true)
})

test("渠道搜索忽略未配置的默认渠道，不搜索密钥、正文模板或未授权数据", () => {
  const ids = word => searchAccounts(accounts, word, rows).map(row => row.id)
  assert.deepEqual(ids("ntfy"), [8])
  assert.deepEqual(ids("Bark"), [1])
  assert.deepEqual(ids("全局默认"), [8])
  assert.deepEqual(ids("未配置"), [5])
  assert.deepEqual(ids("test_title"), [])
  assert.deepEqual(searchAccounts(accounts, "sample_topic"), [])
  assert.equal(searchAccounts(accounts, "sample_topic", rows)[0], accounts[0])
  const extra = indexNotifications(accounts, [{ ...settings[1], bark_key: "hidden_key", body_template: "hidden_text" }])
  assert.deepEqual(searchAccounts(accounts, "hidden", extra), [])
})

test("移动端账号管理和通知授权相互独立，通知仍依赖账号权限", () => {
  const allowed = feature_keys => hasFeature({ role: "user", feature_keys }, "notifications")
  assert.equal(allowed(["accounts"]), false)
  assert.equal(allowed(["notifications"]), false)
  assert.equal(allowed(["accounts", "notifications"]), true)
  assert.equal(hasFeature({ role: "admin" }, "notifications"), true)
})
