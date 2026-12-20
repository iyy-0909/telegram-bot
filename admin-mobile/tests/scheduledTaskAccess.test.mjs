import assert from "node:assert/strict"
import test from "node:test"
import { featureLabel, hasFeature, userFeatureKeys } from "../src/utils/access.js"

test("定时任务需同时具备频道和 Bot 权限，无须采集账号", () => {
  const key = "scheduled_tasks"
  const paid = { role: "user", feature_keys: [key, "channels", "bots"], access_state: "active" }
  assert.equal(featureLabel(key), "定时任务")
  assert.equal(hasFeature(paid, key), true)
  assert.equal(hasFeature({ role: "admin" }, key), true)
  assert.equal(hasFeature({ ...paid, access_state: "expired" }, key), false)
  assert.equal(hasFeature({ ...paid, available: false }, key), false)
  for (const missing of paid.feature_keys) {
    const user = { ...paid, feature_keys: paid.feature_keys.filter(item => item !== missing) }
    assert.equal(userFeatureKeys(user).includes(key), false)
    assert.equal(hasFeature(user, key), false)
  }
})
