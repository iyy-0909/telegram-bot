import test from "node:test"
import assert from "node:assert/strict"
import { filterKeywordError, notificationFilters } from "../../frontend-shared/accountNotifications.mjs"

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
