import assert from "node:assert/strict"
import test from "node:test"
import { createSupportUpload } from "../../frontend-shared/supportUpload.mjs"
import { supportPayload } from "../../frontend-shared/supportIdentity.mjs"

const photo = { file: { name: "test.png", type: "image/png", size: 100 } }
const video = { file: { name: "test.mp4", type: "video/mp4", size: 200 } }

function editor(id = 1) {
  const form = {
    id, bot_mode: "bound", bot_id: 3, original_bot_id: 3,
    welcome_media_type: "audio", welcome_media_file_id: "saved",
  }
  const requests = []
  const messages = []
  const state = { busy: false, visible: true }
  const actions = createSupportUpload({
    form,
    active: () => state.visible,
    upload: file => new Promise((resolve, reject) => {
      requests.push({ file, complete: media_ref => resolve({ data: { media_ref } }), reject })
    }),
    setBusy: busy => { state.busy = busy },
    notify: (...args) => messages.push(args),
  })
  return { form, state, requests, messages, ...actions }
}

test("switching Bot forms during upload keeps the new draft, busy flag and submitted media isolated", async () => {
  const view = editor()
  const uploadA = view.open()
  const first = uploadA(photo)
  view.reset()
  assert.equal(view.state.busy, false)
  Object.assign(view.form, { id: 2, welcome_media_file_id: "B" })
  const uploadB = view.open()
  const second = uploadB(video)
  await uploadA(video)
  assert.equal(view.requests.length, 2)
  view.requests[0].complete("stale-A")
  await first
  assert.equal(view.state.busy, true)
  assert.equal(view.form.welcome_media_file_id, "B")
  assert.equal(view.form.welcome_media_type, "audio")
  assert.deepEqual(view.messages, [])
  view.requests[1].complete("new-B")
  await second
  const payload = supportPayload(view.form)
  assert.equal(payload.welcome_media_file_id, "new-B")
  assert.equal(payload.welcome_media_type, "video")
  assert.equal(view.state.busy, false)
})

test("reopening the same Bot or a new unsaved form invalidates earlier callbacks, even if they finish last", async () => {
  for (const id of [1, null]) {
    const view = editor(id)
    const first = view.open()(photo)
    const second = view.open()(video)
    view.requests[1].complete("latest")
    await second
    view.requests[0].complete("old")
    await first
    assert.equal(supportPayload(view.form).welcome_media_file_id, "latest")
    assert.equal(view.form.welcome_media_type, "video")
    assert.equal(view.messages.length, 1)
  }
})

test("file reselection, clearing and closing invalidate earlier successes and failures", async () => {
  const view = editor()
  const upload = view.open()
  const first = upload(photo)
  const second = upload(video)
  view.requests[1].complete("latest")
  await second
  view.requests[0].reject(new Error("stale failure"))
  await first
  assert.equal(view.form.welcome_media_file_id, "latest")
  assert.equal(view.form.welcome_media_type, "video")
  const third = upload(photo)
  view.clear()
  view.requests[2].complete("discarded")
  await third
  assert.equal(view.form.welcome_media_file_id, "")
  assert.equal(view.form.welcome_media_type, "text")
  const fourth = upload(video)
  view.reset()
  view.state.visible = false
  view.requests[3].complete("cancelled")
  await fourth
  assert.equal(view.form.welcome_media_file_id, "")
  assert.equal(view.state.busy, false)
  assert.deepEqual(view.messages.map(([type]) => type), ["success"])
})

test("failed or oversized replacement preserves the original type and reference, then allows retry", async () => {
  const view = editor()
  const upload = view.open()
  await upload({ file: { size: 50 * 1024 * 1024 + 1 } })
  assert.equal(view.requests.length, 0)
  const missing = upload(photo)
  view.requests[0].complete("")
  await missing
  assert.equal(view.state.busy, false)
  assert.equal(view.form.welcome_media_file_id, "saved")
  assert.equal(view.form.welcome_media_type, "audio")
  const retry = upload(photo)
  view.requests[1].complete("new")
  await retry
  assert.equal(view.form.welcome_media_type, "photo")
  assert.equal(view.form.welcome_media_file_id, "new")
  assert.deepEqual(view.messages.map(([type]) => type), ["error", "error", "success"])
})
