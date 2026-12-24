import assert from "node:assert/strict"
import test from "node:test"
import { audioTrack, deliveryPayload, shareLink, sampleTimes, readableError } from "../../frontend-shared/douyinCopy.mjs"
import { aiPromptApi } from "../../frontend-shared/aiPromptApi.mjs"

test("extract one link and discard title, tracking and sharing instructions", () => {
  const short = "https://v.douyin.com/Ab-89/"
  assert.equal(shareLink("分享 # 主题 " + short + "?utm=x 复制此链接"), short)
  assert.equal(shareLink(short + " " + short), "")
  assert.equal(shareLink("https://v.douyin.com.invalid/Abcd/"), "")
  assert.equal(shareLink("https://www.douyin.com/video/1234567890123?x"), "https://www.douyin.com/video/1234567890123")
})

test("capture a bounded chronological sequence of complete four-frame sheets", () => {
  for (const duration of [0.1, 4, 17, 46, 500]) {
    const times = sampleTimes(duration)
    assert.ok(times.length >= 4 && times.length <= 24)
    assert.equal(times.length % 4, 0)
    assert.ok(times.every((t, i) => t > (times[i - 1] ?? 0) && t < duration))
  }
})

test("only the caption endpoint receives sampled images, no delivery requests", async () => {
  const calls = []
  const api = aiPromptApi({ post: (...args) => calls.push(args) }, "/base")
  const signal = new AbortController().signal
  await api.readDouyinVideo("link", signal)
  await api.writeDouyinCopy(["jpeg"], signal, "语音", "补充")
  assert.deepEqual(calls.map(x => x.slice(0, 2)), [
    ["/base/api/ai/douyin/source", { share: "link" }],
    ["/base/api/ai/douyin/caption", { sheets: ["jpeg"], transcript: "语音", notes: "补充" }],
  ])
  assert.ok(calls.every(x => x[2].signal === signal))
  assert.equal(calls[0][2].responseType, "blob")
})

test("read video request errors even when response format was blob", async () => {
  const data = new Blob([JSON.stringify({ detail: "视频不可用" })])
  assert.equal(await readableError({ response: { data, status: 400 } }), "视频不可用")
  assert.match(await readableError({ response: { status: 403 } }), /权限/)
})

test("only video mode attaches the original MP4 and caption limits use UTF16", async () => {
  const channel = { id: 5, binding: "d".repeat(64) }
  const id = "a".repeat(32)
  assert.throws(() => deliveryPayload(id, channel, "video", "🌟".repeat(513)))
  assert.throws(() => deliveryPayload(id, channel, "text", "文".repeat(4097)))
  assert.throws(() => deliveryPayload(id, null, "text", "文"))
  const calls = []
  const api = aiPromptApi({ post: (...args) => calls.push(args) })
  const file = new Blob(["mp4"], {type: "video/mp4"})
  for (const mode of ["text", "video"]) {
    await api.publishDouyin(deliveryPayload(id, channel, mode, "正文"), file)
  }
  assert.equal(calls[0][1].has("video"), false)
  assert.equal(await calls[1][1].get("video").text(), "mp4")
  assert.equal(JSON.parse(calls[1][1].get("payload")).text, "正文")
  await api.douyinReceipt(id)
  assert.equal(calls[2][0], "/api/ai/douyin/receipt")
})

test("voice extraction mixes to one 16 kHz channel and skips silence", async () => {
  const samples = [new Float32Array([0, 1, 0]), new Float32Array([0, 0, -1])]
  globalThis.window = { OfflineAudioContext: class {
    constructor(channels, frames, rate) { assert.equal(rate, 16000) }
    async decodeAudioData() { return { length: 3, numberOfChannels: 2, getChannelData: i => samples[i] } }
  }}
  try {
    const track = await audioTrack(new Blob())
    assert.deepEqual([...new Int16Array(await track.arrayBuffer())], [0,16384,-16383])
    samples.forEach(s => s.fill(0))
    assert.equal(await audioTrack(new Blob()), null)
  } finally {
    delete globalThis.window
  }
})
