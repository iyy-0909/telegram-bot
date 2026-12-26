import assert from "node:assert/strict"
import test from "node:test"
import {
  audioTrack, captionMetadata, deliveryPayload, douyinModel, downloadDouyinVideo, draftLengthHint, initialDouyinProvider,
  materialIssue, readDouyinSource, shareLink, sampleTimes, readableError,
} from "../../frontend-shared/douyinCopy.mjs"
import { aiPromptApi } from "../../frontend-shared/aiPromptApi.mjs"
import { readReceipts, receiptTracker } from "../../frontend-shared/douyinReceipts.mjs"

const short = "https://v.douyin.com/Ab-89/"
const video = new File(["mp4\0视频"], "douyin.mp4", { type: "video/mp4" })

test("抖音配文选择已配置的默认供应商，视觉模型与后端一致", () => {
  const profiles = [
    { id: "grok", name: "Grok", configured: false },
    { id: "deepseek", name: "DeepSeek", kind: "deepseek", configured: true, model: "text-only" },
    { id: "openai", kind: "openai", configured: true, model: "gpt-5.4-mini" },
    { id: "custom_draft", kind: "compatible", configured: true, model: "vision-1" },
  ]
  for (const item of profiles.slice(1)) assert.equal(initialDouyinProvider(profiles, item.id), item.id)
  assert.equal(initialDouyinProvider(profiles, "grok"), "deepseek")
  assert.equal(initialDouyinProvider(profiles.slice(0, 1), "grok"), "")
  assert.equal(initialDouyinProvider([], "deepseek"), "")
  assert.equal(douyinModel(profiles[1]), "deepseek-flash")
  assert.equal(douyinModel(profiles[2]), "gpt-5.4-mini")
  assert.equal(douyinModel(profiles[3]), "vision-1")
})

test("切换供应商只提交模型标识和素材，设置读取不附带密钥", async () => {
  const calls = []
  const api = aiPromptApi({
    get: (...args) => calls.push(["get", ...args]),
    post: (...args) => calls.push(["post", ...args]),
  }, "/base")
  const signal = new AbortController().signal
  await api.getDouyinSettings(signal)
  assert.deepEqual(calls.shift(), ["get", "/base/api/settings/ai", { signal }])
  for (const provider of ["openai", "custom_draft", "grok"]) {
    await api.writeDouyinCopy(["image"], signal, "语音", "补充", { title: "作品标题" }, provider)
    const [method, url, body, options] = calls.shift()
    assert.equal(method, "post")
    assert.equal(url, "/base/api/ai/douyin/caption")
    assert.deepEqual(body, { sheets: ["image"], transcript: "语音", notes: "补充", title: "作品标题", provider })
    assert.equal(options.signal, signal)
  }
})

test("单独下载保存原视频，不请求付费模型或发布，释放链接", async t => {
  const calls = []
  const api = aiPromptApi({ post: (url) => { calls.push(url); return { data: video } } })
  const source = await readDouyinSource(api, short, new AbortController().signal)
  const link = { clicked: 0, removed: 0, click() { ++this.clicked }, remove() { ++this.removed } }
  const original = globalThis.document
  globalThis.document = { createElement(tag) { assert.equal(tag, "a"); return link },
    body: { appendChild(node) { assert.equal(node, link) } } }
  t.after(() => { if (original) globalThis.document = original; else delete globalThis.document })
  t.mock.method(URL, "createObjectURL", file => { assert.equal(file, video); return "blob:local" })
  const revoke = t.mock.method(URL, "revokeObjectURL", () => {})
  const timer = t.mock.method(globalThis, "setTimeout", () => 1)
  downloadDouyinVideo(source.video)
  assert.deepEqual(calls, ["/api/ai/douyin/source?metadata=true"])
  assert.equal(link.href, "blob:local")
  assert.match(link.download, /\.mp4$/)
  assert.equal(link.clicked, 1)
  assert.equal(link.removed, 1)
  assert.equal(revoke.mock.callCount(), 0)
  timer.mock.calls[0].arguments[0]()
  assert.deepEqual(revoke.mock.calls[0].arguments, ["blob:local"])
})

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

test("断线后按后台用户找回原确认，查询不重发、不存文案和目标", async () => {
  const saved = new Map()
  const tab = { getItem: k => saved.get(k), setItem: (k,v) => saved.set(k,v), removeItem: k => saved.delete(k) }
  const owner = "a".repeat(64)
  const other = "b".repeat(64)
  const id = receiptTracker(owner, tab).begin()
  assert.match(id, /^[a-f0-9]{32}$/)
  assert.deepEqual([...saved.values()], [id])
  assert.equal(receiptTracker(other, tab).pending(), "")
  const calls = []
  let scope = other
  const api = aiPromptApi({
    get: url => {
      assert.equal(url, "/api/ai/douyin/receipts")
      return { data: { request_scope: scope, items: [] } }
    },
    post: (url, body) => {
      assert.equal(url, "/api/ai/douyin/receipt")
      calls.push(body)
      return { data: { status: "sent", message_id: 51 } }
    },
  })
  assert.equal((await readReceipts(api, tab)).items.length, 0)
  assert.equal(calls.length, 0)
  scope = owner
  const { tracker, items, recovered } = await readReceipts(api, tab)
  assert.equal(recovered, id)
  assert.deepEqual(calls, [{ request_id: id }])
  assert.equal(items[0].message_id, 51)
  assert.equal(items[0].request_id, id)
  assert.throws(() => tracker.begin(), /先查询/)
  tracker.clear(id)
  const next = tracker.begin()
  tracker.clear(id)
  assert.notEqual(next, id)
  assert.equal(tracker.pending(), next)
})

test("回执查询失败、存储不可用时保留原确认，不发起替代请求", async () => {
  let pending = "e".repeat(32)
  const tab = { getItem: () => pending, setItem: () => { throw Error() } }
  const scope = "d".repeat(64)
  await assert.rejects(readReceipts({
    douyinReceipts: () => ({ data: { request_scope: scope, items: [] } }),
    douyinReceipt: () => { throw Error("offline") },
  }, tab), /offline/)
  assert.throws(() => receiptTracker(scope, tab).begin(), /先查询/)
  pending = ""
  assert.throws(() => receiptTracker(scope, tab).begin(), /无法保存/)
  assert.throws(() => receiptTracker("", tab), /身份未确认/)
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
