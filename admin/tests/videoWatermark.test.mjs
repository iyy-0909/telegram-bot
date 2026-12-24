import test from "node:test"
import assert from "node:assert/strict"
import { defaults, parseTemplate, rectangle, sourcePost, sourceVideoApi, videoPreviewApi, watermarkError } from "../../frontend-shared/videoWatermark.mjs"
import { cloneDraft } from "../../frontend-shared/scheduledTasks.mjs"
import { validateTaskFields } from "../../admin-mobile/src/utils/taskEdit.mjs"

const box = { x: 0.7, y: 0.02, w: 0.22, h: 0.11 }
const cfg = { ...defaults, enabled: true, mode: "manual", regions: [box] }
test("reverse drag and out-of-bounds touch use percentages", () => {
  assert.deepEqual(rectangle({ x: 0.92, y: 0.13 }, { x: 0.7, y: 0.02 }), box)
  assert.deepEqual(rectangle({ x: -0.01, y: 1.1 }, { x: 0.1, y: 0.8 }), { x: 0, y: 0.8, w: 0.1, h: 0.2 })
})
test("manual validation is shared by both task editors", () => {
  assert.equal(watermarkError(null), "")
  assert.equal(watermarkError({ enabled: true }), "")
  assert.equal(watermarkError({ ...cfg, method: "crop" }), "")
  const invalid = { ...cfg, regions: [] }
  for (const type of ["listener", "clone"]) {
    const form = { video_watermark: invalid }
    assert.match(validateTaskFields(type, form, true, true).video_watermark, /框选/)
    assert.equal(validateTaskFields(type, form, true, false).video_watermark, undefined)
  }
  assert.equal(watermarkError({ ...invalid, enabled: false }), "")
  assert.match(watermarkError({ ...cfg, regions: [{ ...box, y: 0.94 }] }), /画面/)
  assert.match(watermarkError({ ...cfg, method: "crop", regions: [{ ...box, y: 0.4, x: 0.4 }] }), /裁剪/)
  assert.match(watermarkError({ ...cfg, method: "replace" }), /覆盖/)
})
test("template reuse only accepts known settings and bounded boxes", () => {
  assert.deepEqual(parseTemplate(JSON.stringify(cfg)), cfg)
  for (const extra of [{ method: "fake" }, { unknown: 1 }, { replacement: "https://invalid.example" },
    { regions: Array(6).fill(box) }, { regions: [{ ...box, h: "1" }] }]) {
    assert.throws(() => parseTemplate(JSON.stringify({ ...cfg, ...extra })))
  }
  assert.equal(cloneDraft(null, []).clone.video_watermark, null)
})
test("preview uses configured authenticated clients", async () => {
  const client = { post: async (path, payload) => ({ data: { path, payload } }) }
  assert.deepEqual(await videoPreviewApi(client, "/test")({ settings: cfg }),
    { path: "/test/api/video-watermark/preview", payload: { settings: cfg } })
})

test("text watermarks and optional keywords survive templates and mobile validation", () => {
  const text = { ...cfg, method: "text", target_text: "@示例\nDemo TV" }
  assert.deepEqual(parseTemplate(JSON.stringify(text)), text)
  assert.equal(parseTemplate('{"mode":"auto"}').method, "repair")
  for (const type of ["listener", "clone"]) {
    assert.ok(!validateTaskFields(type, { video_watermark: text }, true, true).video_watermark)
  }
  for (const target_text of [false, "   ", "x".repeat(81), "x\n".repeat(9), ["example"]]) {
    assert.match(watermarkError({ ...text, target_text }), /水印文字/)
    assert.throws(() => parseTemplate(JSON.stringify({ ...text, target_text })))
  }
})

test("source download uses the exact post or the first supplied range endpoint", async () => {
  assert.equal(sourcePost({ source_url: " https://t.me/example/3 " }), "https://t.me/example/3")
  assert.equal(sourcePost({ start_message_url: "first", end_message_url: "last" }), "first")
  assert.equal(sourcePost({ start_message_url: " ", end_message_url: "last" }), "last")
  assert.equal(sourcePost({ source_channel: "@example" }), "")
  const controller = new AbortController()
  const data = new Blob(["demo"], { type: "video/mp4" })
  const client = { post: async (path, payload, options) => {
    assert.equal(path, "/test/api/video-watermark/source")
    assert.deepEqual(payload, { account_id: 2, source_url: "https://t.me/example/3" })
    assert.equal(options.responseType, "blob")
    assert.ok(options.timeout > 290000)
    assert.equal(options.signal, controller.signal)
    return { data }
  } }
  assert.equal(await sourceVideoApi(client, "/test")("https://t.me/example/3", 2, controller.signal), data)
})

test("source download makes a blob error readable", async () => {
  const client = { post: async () => {
    const data = new Blob([JSON.stringify({ detail: "没有可用视频" })])
    throw Object.assign(Error("network"), { response: { data } })
  } }
  await assert.rejects(sourceVideoApi(client)("link", 1, new AbortController().signal), /没有可用视频/)
})

test("fixed text preview keeps the selected time and reuses only this video's samples", async t => {
  const { openMedia } = await import("../../frontend-shared/watermarkReference.mjs")
  const seeks = []
  class Video extends EventTarget {
    videoWidth = 640
    videoHeight = 360
    duration = 18
    set src(url) { queueMicrotask(() => this.dispatchEvent(new Event("loadeddata"))) }
    set currentTime(time) {
      this.time = time
      seeks.push(time)
      queueMicrotask(() => this.dispatchEvent(new Event("seeked")))
    }
    get currentTime() { return this.time || 0 }
    canPlayType() { return "probably" }
    removeAttribute() {}
    load() {}
  }
  function canvas() {
    return {
      getContext() {
        return { fillRect() {}, drawImage: source => { this.time = source.time } }
      },
      toDataURL() { return String(this.time) },
    }
  }
  const previous = globalThis.document
  globalThis.document = { createElement: tag => tag === "video" ? new Video() : canvas() }
  t.after(() => {
    if (previous) globalThis.document = previous
    else delete globalThis.document
  })
  const media = await openMedia(new Blob(["video"], { type: "video/mp4" }))
  t.after(() => media.dispose())
  const still = await media.clip(7.8, { fixed: true, still: true })
  assert.deepEqual(still.frames, ["7.8"])
  assert.equal(still.neighbor_frame, "7.675")
  assert.equal(still.reference_frames.length, 9)
  const before = seeks.length
  const clip = await media.clip(3, { fixed: true })
  assert.equal(clip.neighbor_frame, undefined)
  assert.equal(clip.frames.length, 16)
  assert.equal(clip.frames[0], "3")
  assert.deepEqual(clip.reference_frames, still.reference_frames)
  assert.equal(seeks.length - before, 16)
  const regular = await media.clip(3)
  assert.equal(regular.neighbor_frame, undefined)
  assert.equal(regular.reference_frames, undefined)
})

test("large source video keeps cancellation and reports progress to the editor", async () => {
  const controller = new AbortController()
  const progress = () => {}
  const client = { post: async (_, __, options) => {
    assert.ok(options.timeout > 8100_000)
    assert.equal(options.signal, controller.signal)
    assert.equal(options.onDownloadProgress, progress)
    return { data: new Blob(["clip"], { type: "video/mp4" }) }
  } }
  await sourceVideoApi(client)("https://t.me/example/4", 3, controller.signal, progress)
})

test("fixed translucent mode survives a template round trip and requires manual boxes", () => {
  const fixed = { ...cfg, method: "fixed", target_text: "demo" }
  assert.deepEqual(parseTemplate(JSON.stringify(fixed)), fixed)
  assert.match(watermarkError({ ...fixed, regions: [] }), /框选/)
  assert.equal(watermarkError({ ...fixed, mode: "auto", regions: [] }), "")
  for (const type of ["listener", "clone"]) {
    assert.ok(!validateTaskFields(type, { video_watermark: fixed }, true, true).video_watermark)
  }
})
