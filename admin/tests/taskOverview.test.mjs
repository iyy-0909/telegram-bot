import assert from "node:assert/strict"
import test from "node:test"
import { taskOverview } from "../src/utils/taskOverview.js"

test("task totals include historical results of stopped tasks without counting them as active", () => {
  const tasks = [
    { active: false, today: { success: 62, failed: 1 } },
    { active: true, today: { success: 3, skipped: 5 } },
    { active: false },
  ]
  assert.deepEqual(taskOverview(tasks, task => task.active), {
    running: 1, success: 65, skipped: 5, failed: 1,
  })
})
