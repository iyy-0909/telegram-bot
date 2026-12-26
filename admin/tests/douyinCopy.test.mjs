import assert from "node:assert/strict"
import test from "node:test"
import {
  audioTrack, captionMetadata, deliveryPayload, draftLengthHint, materialIssue, readDouyinSource, shareLink, sampleTimes, readableError,
} from "../../frontend-shared/douyinCopy.mjs"
import { aiPromptApi } from "../../frontend-shared/aiPromptApi.mjs"

const short = "https://v.douyin.com/Ab-89/"
const video = new File(["mp4\0视频"], "douyin.mp4", { type: "video/mp4" })

test("生成素材以 Unicode 计数，长稿发送提示与 Telegram 的 UTF-16 限制一致", () => {
  assert.equal(materialIssue(video, "字".repeat(8000), "🌟".repeat(500)), "")
  assert.match(materialIssue(short + "字".repeat(4096), "", ""), /4096/)
  assert.match(materialIssue(video, "字".repeat(8001), ""), /8000/)
  assert.match(materialIssue(short, "", "🌟".repeat(501)), /500/)
  assert.equal(draftLengthHint("🌟".repeat(512), true), "")
  assert.match(draftLengthHint("🌟".repeat(513)), /纯文字/)
  assert.match(draftLengthHint("字".repeat(4096), true), /当前任务有视频/)
  assert.match(draftLengthHint("字".repeat(4097)), /4096.*复制全文/)
})

async function multipart(fields) {
  const form = new FormData()
  for (const [key, value] of Object.entries(fields)) form.set(key, value)
  return new Response(form).blob()
}

test("extract only the clean link for downloading the video", () => {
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
    ["/base/api/ai/douyin/source?metadata=true", { share: "link" }],
    ["/base/api/ai/douyin/caption", { sheets: ["jpeg"], transcript: "语音", notes: "补充" }],
  ])
  assert.ok(calls.every(x => x[2].signal === signal))
  assert.equal(calls[0][2].responseType, "blob")
  assert.equal(calls[1][2].timeout, 270000)
})

test("send title, caption and current share text separately, reusing the original video", async () => {
  const metadata = { title: "周六晚场", description: "老客提前订下 6 间 🌟" }
  const data = await multipart({ video, ...metadata })
  const calls = []
  const api = aiPromptApi({ post: (...args) => { calls.push(args); return { data } } })
  const signal = new AbortController().signal
  const share = "原分享文字 " + short + "?utm=x 复制此链接"
  const media = await readDouyinSource(api, shareLink(share), signal)
  assert.equal(media.video.type, "video/mp4")
  assert.deepEqual(await media.video.arrayBuffer(), await video.arrayBuffer())
  for (const input of [share, "更新后的分享文字 " + short, short, short + "?utm=x#id"]) {
    await api.writeDouyinCopy(["jpeg"], signal, "转写", "补充", captionMetadata(input, media))
  }
  assert.deepEqual(calls[0][1], { share: short })
  const body = { sheets: ["jpeg"], transcript: "转写", notes: "补充", ...metadata }
  assert.deepEqual(calls.slice(1).map(call => call[1]), [
    { ...body, share_text: share }, { ...body, share_text: "更新后的分享文字 " + short }, body, body,
  ])
})

test("use the response header when browser XHR strips the multipart boundary from Blob.type", async () => {
  const body = await multipart({ video, title: "生日局", description: "晚场" })
  const api = { readDouyinVideo: () => ({
    data: body.slice(0, body.size, "multipart/form-data"), headers: { "content-type": body.type },
  }) }
  const media = await readDouyinSource(api, short, new AbortController().signal)
  assert.deepEqual(media.metadata, { title: "生日局", description: "晚场" })
  assert.deepEqual(await media.video.arrayBuffer(), await video.arrayBuffer())
})

test("missing page text still allows pasted text while a plain link adds nothing", async () => {
  const data = await multipart({ video })
  const media = await readDouyinSource({ readDouyinVideo: () => ({ data }) }, short, new AbortController().signal)
  assert.deepEqual(captionMetadata(short, media), {})
  const share = "仅此处有标题 " + short
  assert.deepEqual(captionMetadata(share, media), { share_text: share })
  assert.throws(() => captionMetadata("文".repeat(4096) + short, media), /4096/)
})

test("bound page text by Unicode characters, ignoring non-text parts", () => {
  const title = "🌟".repeat(1024)
  const description = "配".repeat(8000)
  const metadata = { title: title + "extra", description: description + "extra" }
  assert.deepEqual(captionMetadata(short, { metadata }), { title, description })
  assert.deepEqual(captionMetadata(short, { metadata: { title: video, description: "  " } }), {})
})

test("legacy MP4s and local files never carry share metadata into caption requests", async () => {
  const signal = new AbortController().signal
  const legacy = await readDouyinSource({ readDouyinVideo: () => ({ data: video }) }, short, signal)
  const local = await readDouyinSource({ readDouyinVideo: () => assert.fail("local file must stay local") }, video, signal)
  for (const media of [legacy, local]) {
    assert.equal(media.video, video)
    assert.deepEqual(captionMetadata("之前的分享 " + short, media), {})
  }
  assert.deepEqual(captionMetadata(video, { metadata: { title: "之前的标题" } }), {})
})

test("malformed video responses and canceled downloads stop before caption generation", async () => {
  const controller = new AbortController()
  const load = data => readDouyinSource({ readDouyinVideo: () => ({ data }) }, short, controller.signal)
  for (const data of [
    new Blob([], { type: "video/mp4" }), new Blob(["bad"], { type: "multipart/form-data;boundary=test" }),
    await multipart({ title: "没有视频" }), await multipart({ video: "bad" }),
    await multipart({ video: new File(["image"], "file.jpg", { type: "image/jpeg" }) }),
  ]) await assert.rejects(load(data), /选择本地视频/)
  controller.abort()
  await assert.rejects(load(video), { name: "AbortError" })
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
