import assert from "node:assert/strict"
import test from "node:test"
import { aiPromptApi } from "../../frontend-shared/aiPromptApi.mjs"
import { historyError, promptRounds, rewriteMode, rewriteProvider, rewriteSource, rewriteStatus, rewriteTime } from "../../frontend-shared/aiRewriteComparison.mjs"
import { copyText } from "../../frontend-shared/clipboard.mjs"

test("改写记录按页读取，查看详情只请求一个编号，沿用双端取消信号", async () => {
  const { signal } = new AbortController()
  for (const base of ["", "/base"]) {
    const calls = []
    const api = aiPromptApi({ get: (...args) => calls.push(args) }, base)
    await api.listRewriteHistory(2, 10, signal)
    await api.getRewriteHistory(71, signal)
    assert.deepEqual(calls, [
      [base + "/api/ai/rewrite-history", { params: { page: 2, page_size: 10 }, signal }],
      [base + "/api/ai/rewrite-history/71", { signal }],
    ])
  }
})

test("分析和重试按实际请求排序，保留模型、角色、原文空白及首次被采纳的标记", () => {
  const messages = [{ role: "system", content: "规则" }, { role: "user", content: "  <b>全文</b>\n\n" }]
  const first = { stage: "rewrite", model: "自设模型", selected: true, messages }
  const retry = { ...first, selected: false }
  const rounds = promptRounds([{ stage: "analysis", selected: false }, first, retry])
  assert.deepEqual(rounds.map(round => round.title), ["分析提示词", "改写提示词", "重试提示词"])
  assert.deepEqual(rounds[1], { ...first, title: "改写提示词" })
  assert.equal(rounds[2].selected, false)
  assert.equal(promptRounds([first])[0].title, "改写提示词")
  assert.deepEqual(promptRounds(), [])
})

test("多种改写方式、来源和状态按记录解释，统一显示北京时间", () => {
  assert.equal(rewriteTime("2026-12-25T20:10:00Z"), "2026-12-26 04:10:00")
  assert.equal(rewriteTime(null), "时间未记录")
  assert.equal(rewriteSource({ source_kind: "listener", task_name: "课程通知" }), "监听任务 · 课程通知")
  assert.equal(rewriteSource({ source_kind: "preview", task_name: "文案试写" }), "文案试写")
  assert.equal(rewriteMode({ provider: "deepseek", mode: "auto" }), "分类模板")
  assert.equal(rewriteMode({ provider: "grok", mode: "auto" }), "自动判断力度")
  assert.equal(rewriteMode({ provider: "grok", mode: "routed" }), "分类模板")
  assert.equal(rewriteMode({ mode: "fixed" }), "固定提示词")
  assert.equal(rewriteProvider("deepseek"), "DeepSeek")
  assert.equal(rewriteProvider("grok"), "Grok")
  assert.equal(rewriteStatus("rewritten").type, "success")
  for (const key of ["skipped", "failed", "fallback", "preserved", "unknown"]) {
    assert.notEqual(rewriteStatus(key).type, "success")
  }
})

test("记录错误不透传后端内容，区分权限、登录、已不可见与可重试故障", () => {
  for (const [status, pattern] of [[401, /登录/], [403, /权限/], [404, /未找到/], [500, /重试/]]) {
    const result = historyError({ response: { status, data: { detail: "不公开内容" } } })
    assert.match(result, pattern)
    assert.doesNotMatch(result, /不公开内容/)
  }
})

test("复制全文保留空行、缩进和 HTML 原码，既有复制行为不变", async t => {
  const copied = []
  for (const [key, value] of Object.entries({
    window: { isSecureContext: true },
    navigator: { clipboard: { writeText: text => copied.push(text) } },
  })) {
    const before = Object.getOwnPropertyDescriptor(globalThis, key)
    Object.defineProperty(globalThis, key, { configurable: true, value })
    t.after(() => before ? Object.defineProperty(globalThis, key, before) : delete globalThis[key])
  }
  const source = "   首行\n\n<b>次行</b>\n"
  assert.ok(await copyText(source, { preserveWhitespace: true }))
  assert.ok(await copyText(source))
  assert.deepEqual(copied, [source, source.trim()])
})
