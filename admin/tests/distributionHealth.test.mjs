import assert from "node:assert/strict"
import test from "node:test"
import { healthSummary } from "../../frontend-shared/distributionHealth.mjs"

test("health summary distinguishes delayed work from unknown receipts and omits unavailable sections", () => {
  const summary = healthSummary({
    status: "degraded", issues: [{ code: "queue", message: "发送等待时间偏长" }],
    tenant: {
      queue: { waiting: 4, sending: 1, oldest_wait_seconds: 3900 },
      receipts: { pending: 3, unknown: 2 }, listeners: null,
    },
    system: null,
  })
  assert.equal(summary.title, "分发有异常")
  assert.deepEqual(summary.issues, ["发送等待时间偏长"])
  assert.equal(summary.brief, "等待 4 · 未决 3")
  assert.deepEqual(summary.details, [
    ["发送队列", "发送中 1，等待 4，最长已等 1 小时 5 分钟"],
    ["发送回执", "未决 3，其中待核对 2"],
  ])
})

test("health summary shows listener registration, zero disk capacity and a missing heartbeat without assuming success", () => {
  const summary = healthSummary({
    status: "starting", issues: [], checked_at: "2026-12-26T16:03:02Z",
    tenant: { listeners: { expected: 2, registered: 1, missing: 1, unexpected: 0 } },
    system: {
      send_worker: { state: "starting", heartbeat_age_seconds: null },
      scheduler: { state: "stale", heartbeat_age_seconds: 150 },
      disk: { free_bytes: 0, free_percent: 0 },
    },
  })
  assert.equal(summary.title, "分发服务启动中")
  assert.deepEqual(summary.details, [
    ["监听注册", "应注册 2，已注册 1，缺少 1"],
    ["历史补发队列", "启动中"],
    ["定时调度", "心跳超时 · 上次心跳 2 分钟前"],
    ["磁盘可用", "0.00 GiB · 0.0%"],
    ["检查时间", "2026-12-27 00:03:02（北京时间）"],
  ])
})

test("an empty or malformed health response does not appear as a healthy service", () => {
  assert.equal(healthSummary({ status: "ok", issues: [], tenant: {}, system: null, checked_at: "2026-12-26T16:03:02Z" }), null)
  assert.throws(() => healthSummary({ status: "running" }), /暂不可用/)
  const result = healthSummary({ status: "ok", issues: [], tenant: { queue: { waiting: 0, sending: 0 } } })
  assert.equal(result.title, "分发正常")
  assert.equal(result.details[0][1], "发送中 0，等待 0")
})
