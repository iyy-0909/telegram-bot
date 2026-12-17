import assert from "node:assert/strict"
import test from "node:test"
import { aiPromptApi, previewRequestError } from "../../frontend-shared/aiPromptApi.mjs"

test("a slow preview still makes a single POST with the original payload", async () => {
  const calls = []
  const api = aiPromptApi({ post: (...args) => calls.push(args) })
  const payload = { provider: "grok", text: "原文", max_chars: 800, rewrite_ratio: 70 }
  await api.previewAiRewrite(payload)
  assert.deepEqual(calls, [["/api/ai/prompts/preview", payload, { timeout: 620000 }]])
})

test("HTTP failures show their category, code and time without exposing response data", () => {
  for (const [status, pattern] of [[401, /登录/], [403, /权限/], [429, /频繁/],
    [500, /服务/], [502, /服务/], [504, /超时/], [524, /超时/], [200, /未收到完整/]]) {
    const text = previewRequestError({ response: { status, data: { detail: "private data" } } }, 60120)
    assert.match(text, pattern)
    assert.match(text, /源文案已保留/)
    assert.ok(text.includes(`HTTP ${status}，耗时 60 秒`))
    assert.doesNotMatch(text, /private data|检查 AI 配置/)
  }
})

test("validation errors identify the invalid field, never the submitted input", () => {
  for (const [field, expected] of [["text", /16000/], ["provider", /Grok/], ["max_chars", /4000/], ["rewrite_ratio", /比例/]]) {
    const detail = [{ loc: ["body", field], input: "private data" }]
    const text = previewRequestError({ response: { status: 422, data: { detail } } }, 210)
    assert.match(text, expected)
    assert.doesNotMatch(text, /private data/)
  }
})

test("client failures distinguish timeout, interruption, session changes and cancellation", () => {
  for (const [err, expected] of [[{code:"ETIMEDOUT"}, /超时/], [{code:"ECONNABORTED"}, /超时/],
    [{code:"ERR_NETWORK"}, /连接中断/], [{code:"ERR_CANCELED"}, /取消/],
    [{isSessionCanceled:true, code:"ERR_CANCELED"}, /登录/], [{}, /完整/]]) {
    const text = previewRequestError(err, 5050)
    assert.match(text, expected)
    assert.match(text, /耗时 5 秒/)
    assert.doesNotMatch(text, /HTTP|undefined/)
  }
})
