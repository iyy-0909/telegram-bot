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
    assert.deepEqual(await api.receipt("a".repeat(32)), ["post", path + "/receipt", { request_id: "a".repeat(32) }])
    assert.deepEqual(await api.create(payload), ["post", path, payload])
    assert.deepEqual(await api.update(7, payload), ["put", path + "/7", payload])
    for (const enabled of [false, true]) {
      const revision = "c".repeat(64)
      assert.deepEqual(await api.setEnabled(7, enabled, revision), ["patch", path + "/7/enabled", { enabled, revision }])
    }
    assert.deepEqual(await api.remove(7), ["delete", path + "/7"])
  }
})

test("视频只在新选或替换时使用 multipart，预览通过同一认证客户端", async () => {
  const client = Object.fromEntries(["get", "post", "put"].map(method =>
    [method, async (...args) => [method, ...args]]
  ))
  const payload = {
    my_channel_id: 2, content: "<b>新年</b>", content_is_html: true, enabled: false, repeat: "once",
    schedule_date: "2027-01-01", send_time: "12:00", buttons: [{ text: "更多", url: "https://example.org" }],
  }
  const file = new File(["test video"], "预告.MP4", { type: "video/mp4" })
  const progress = () => {}
  const controller = new AbortController()
  for (const base of ["", "/base"]) {
    const api = scheduledTaskApi(client, base)
    const path = base + "/api/scheduled-tasks"
    for (const [method, url, form, options] of [
      await api.create(payload, file, progress), await api.update(8, payload, file, progress),
    ]) {
      assert.equal(url, path + (method === "post" ? "/video" : "/8/video"))
      assert.deepEqual([...form.keys()], ["payload", "video"])
      assert.deepEqual(JSON.parse(form.get("payload")), payload)
      assert.equal(form.get("video").name, file.name)
      assert.equal(await form.get("video").text(), await file.text())
      assert.equal(options.onUploadProgress, progress)
      assert.ok(options.timeout > 30000)
    }
    const [method, url, options] = await api.previewVideo(8, controller.signal)
    assert.equal(method, "get")
    assert.equal(url, path + "/8/video")
    assert.equal(options.responseType, "blob")
    assert.equal(options.signal, controller.signal)
    for (const untouched of [payload, { ...payload, remove_video: true }]) {
      assert.deepEqual(await api.update(8, untouched, null), ["put", path + "/8", untouched])
    }
  }
})
