import test from "node:test"
import assert from "node:assert/strict"
import { extendedExpiry, planApi } from "../../frontend-shared/planApi.mjs"
import { paidPreviews } from "../../frontend-shared/paidFeatures.mjs"

const free = {
  role: "user", plan_tier: "free", available: true, status: "active", access_state: "active",
  feature_keys: ["dashboard", "listener_tasks", "clone_tasks", "accounts", "bots"],
}

test("preview only paid add-ons without changing the member's actual grants", () => {
  const keys = [...free.feature_keys]
  assert.deepEqual(paidPreviews(free).map(item => item.key), ["channels", "scheduled_tasks", "ai_settings", "system_settings", "notifications"])
  assert.deepEqual(free.feature_keys, keys)
  const custom = { ...free, feature_keys: [...keys, "channels", "notifications"] }
  assert.deepEqual(paidPreviews(custom).map(item => item.key), ["scheduled_tasks", "ai_settings", "system_settings"])
})

test("no upgrade marketing for admins, paid members, unavailable or incomplete sessions", () => {
  assert.deepEqual(paidPreviews(null), [])
  for (const patch of [
    { role: "admin" }, { plan_tier: "paid" }, { available: false }, { access_state: "expired" },
    { status: "disabled" }, { access_state: "pending" }, { feature_keys: null },
  ]) assert.deepEqual(paidPreviews({ ...free, ...patch }), [])
})

test("renewal preserves remaining days without carrying expired time", () => {
  const now = Date.parse("2026-12-15T00:00:00Z")
  const future = "2026-12-25T09:12:00Z"
  assert.equal(extendedExpiry(future, 30, now).toISOString(), "2027-01-24T09:12:00.000Z")
  for (const date of [null, "2026-12-01T00:00:00Z"]) {
    assert.equal(extendedExpiry(date, 30, now).toISOString(), "2027-01-14T00:00:00.000Z")
  }
})

test("plan requests send no owner, price or grant fields", () => {
  const api = planApi({ post: (...args) => args }, "/base")
  assert.deepEqual(api.apply(90), ["/base/api/plan-requests", { days: 90 }])
  assert.deepEqual(api.cancel(2), ["/base/api/plan-requests/2/cancel"])
})
