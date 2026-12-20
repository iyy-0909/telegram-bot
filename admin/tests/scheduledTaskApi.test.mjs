import assert from "node:assert/strict"
import test from "node:test"
import { scheduledTaskApi } from "../../frontend-shared/scheduledTaskApi.mjs"

test("scheduled tasks use the configured client and keep buttons when editing", async () => {
  const http = Object.fromEntries(["get", "post", "put", "patch", "delete"].map(method =>
    [method, async (...args) => [method, ...args]]
  ))
  const payload = {
    my_channel_id: 5, repeat: "daily", schedule_date: "2027-02-01", send_time: "10:15",
    end_time: null, content: "活动通知", enabled: true,
    buttons: [{ text: "查看详情", url: "https://example.org/events" }],
  }
  for (const base of ["", "/base"]) {
    const api = scheduledTaskApi(http, base)
    const path = base + "/api/scheduled-tasks"
    assert.deepEqual(await api.cloneOptions(), ["get", path + "/clone-options"])
    assert.deepEqual(await api.list(), ["get", path])
    assert.deepEqual(await api.create(payload), ["post", path, payload])
    assert.deepEqual(await api.update(7, payload), ["put", path + "/7", payload])
    for (const enabled of [false, true]) {
      assert.deepEqual(await api.setEnabled(7, enabled), ["patch", path + "/7/enabled", { enabled }])
    }
    assert.deepEqual(await api.remove(7), ["delete", path + "/7"])
  }
})
