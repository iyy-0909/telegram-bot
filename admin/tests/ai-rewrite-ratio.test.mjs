import assert from "node:assert/strict"
import test from "node:test"
import { rewriteRatioInfo } from "../../frontend-shared/aiRewriteRatio.mjs"

test("Grok shows the rewrite depth at every boundary, including 70 by default and 80", () => {
  for (const [values, label] of [
    [[0], "仅排版"],
    [[1, 20], "轻微润色"],
    [[21, 40], "优化措辞和语序"],
    [[41, 60], "明显改写"],
    [[61, 70, 80, 99], "深度改写"],
    [[100], "保留事实，重新创作"],
  ]) {
    for (const value of values) assert.equal(rewriteRatioInfo("grok", value).label, label, String(value))
  }
})

test("switching providers at the same ratio retains DeepSeek's formatting scale", () => {
  for (const [values, label] of [
    [[0], "只整理排版"],
    [[1, 25], "轻度整理"],
    [[26, 50], "适度整理"],
    [[51, 70, 75], "明显排版调整"],
    [[76, 80, 100], "加强排版"],
  ]) {
    for (const value of values) {
      const grok = rewriteRatioInfo("grok", value)
      const deepseek = rewriteRatioInfo("deepseek", value)
      assert.equal(deepseek.label, label, String(value))
      assert.match(deepseek.summary, /整理整篇版式/)
      assert.notEqual(grok.summary, deepseek.summary)
      assert.deepEqual(rewriteRatioInfo("grok", value), grok)
    }
  }
})
