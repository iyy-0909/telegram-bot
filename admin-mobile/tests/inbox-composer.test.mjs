import assert from "node:assert/strict"
import test from "node:test"
import { fileURLToPath } from "node:url"
import { createServer } from "vite"
import { createSSRApp } from "vue"
import { renderToString } from "vue/server-renderer"

// Load the actual Vue component and HTTP client without opening a port or mounting polling hooks.
globalThis.window = { scrollY: 0, scrollTo() {}, addEventListener() {}, removeEventListener() {} }
const vite = await createServer({
  root: fileURLToPath(new URL("..", import.meta.url)),
  envFile: false,
  server: { middlewareMode: true, hmr: false, watch: null },
  optimizeDeps: { noDiscovery: true },
})
const [{ default: Inbox }, { http }] = await Promise.all([
  vite.ssrLoadModule("/src/components/MobileAccountInbox.vue"),
  vite.ssrLoadModule("/src/api/client.js"),
]).finally(() => vite.close())

const files = ["a.jpg", "b.png", "c.mp4"].map(name => ({ name, ref: name }))
const message = id => ({ id, telegram_message_id: id + 100, direction: "outgoing" })

async function conversation(onPost) {
  const posts = []
  http.defaults.adapter = async config => {
    let data = { items: [], messages: [] }
    if (config.method === "post") {
      const body = typeof config.data === "string" ? JSON.parse(config.data) : config.data
      posts.push({ url: config.url, body })
      data = await onPost()
    }
    return { config, data, headers: {}, status: 200 }
  }
  const accounts = [1, 2].map(id => ({ id, enabled: true }))
  const props = { accounts, initialAccountId: 1, drafts: new Map() }
  let inbox
  await renderToString(createSSRApp({
    setup() {
      inbox = Inbox.setup(props, { emit() {}, expose() {} })
      return () => null
    },
  }))
  await inbox.openPeer({ id: 7 })
  return { inbox, posts }
}

test("多附件只填入草稿，逐个移除后按顺序发送一次，自动刷新过的消息不重复", async () => {
  const { inbox, posts } = await conversation(() => ({
    ok: true, message: message(3), messages: [message(2), message(3)],
  }))
  const text = "<b>介绍</b>"
  inbox.insertPhrase({ text, rich: true, media: files })
  inbox.pendingFiles.value.splice(1, 1)
  assert.equal(files.length, 3)
  assert.equal(posts.length, 0)
  inbox.messages.value = [message(1), message(3)]
  await Promise.all([inbox.sendMessage(), inbox.sendMessage()])
  assert.deepEqual(posts, [{
    url: "/api/accounts/1/private-chats/7/messages",
    body: { text, format: "html", media: [files[0], files[2]] },
  }])
  assert.deepEqual(inbox.messages.value.map(item => item.id), [1, 2, 3])
  assert.equal(inbox.composer.value, "")
  assert.equal(inbox.pendingFiles.value.length, 0)
})

test("账号和联系人各自保留草稿，失败或回执缺失时不清空也不重发", async () => {
  const { inbox, posts } = await conversation(() => {
    if (posts.length === 1) throw new Error("发送失败")
    if (posts.length === 2) throw Object.assign(new Error("timeout"), { code: "ECONNABORTED" })
    return { ok: true, message: message(1) }
  })
  inbox.insertPhrase({ text: "相册", rich: false, media: files })
  await inbox.openPeer({ id: 8 })
  assert.equal(inbox.pendingFiles.value.length, 0)
  await inbox.handleAccountChange(2)
  await inbox.openPeer({ id: 7 })
  assert.equal(inbox.pendingFiles.value.length, 0)
  await inbox.handleAccountChange(1)
  await inbox.openPeer({ id: 7 })
  await inbox.sendMessage()
  assert.match(inbox.error.value, /发送失败/)
  assert.equal(posts.length, 1)
  await inbox.sendMessage()
  assert.match(inbox.error.value, /发送结果未知/)
  assert.equal(posts.length, 2)
  await inbox.sendMessage()
  assert.match(inbox.error.value, /回执不完整/)
  assert.equal(posts.length, 3)
  assert.equal(inbox.composer.value, "相册")
  assert.deepEqual(inbox.pendingFiles.value, files)
})

test("只发送附件后切换对话，迟到的成功回执仅清空原草稿", async () => {
  let finish
  const pending = new Promise(resolve => { finish = resolve })
  const { inbox, posts } = await conversation(() => pending)
  inbox.insertPhrase({ text: "", rich: false, media: files })
  const sending = inbox.sendMessage()
  await inbox.openPeer({ id: 8 })
  finish({ ok: true, messages: [message(1), message(2), message(3)] })
  await sending
  assert.equal(posts.length, 1)
  assert.deepEqual(posts[0].body, { text: "", format: "text", media: files })
  assert.equal(inbox.messages.value.length, 0)
  await inbox.openPeer({ id: 7 })
  assert.equal(inbox.pendingFiles.value.length, 0)
})

test("旧单个附件沿用消息接口，富文本说明按渲染后长度拦截", async () => {
  const { inbox, posts } = await conversation(() => ({ ok: true, message: message(1) }))
  const text = "<b>" + "字".repeat(1024) + "</b>"
  inbox.insertPhrase({ text: text + "字", rich: true, media: files[0] })
  await inbox.sendMessage()
  assert.equal(posts.length, 0)
  inbox.composer.value = text
  await inbox.sendMessage()
  assert.deepEqual(posts[0].body, { text, format: "html", media: files[0] })
  assert.equal(inbox.pendingFiles.value.length, 0)
})

test("手选临时文件可追加纯文字常用语，仍使用单文件上传接口", async () => {
  const { inbox, posts } = await conversation(() => ({ ok: true, message: message(1) }))
  const file = new File(["test"], "local.txt")
  inbox.handleFileChange({ target: { files: [file] } })
  inbox.insertPhrase({ text: "说明", rich: false, media: null })
  await inbox.sendMessage()
  assert.equal(posts.length, 1)
  assert.equal(posts[0].url, "/api/accounts/1/private-chats/7/media")
  assert.equal(posts[0].body.get("file").name, file.name)
  assert.equal(posts[0].body.get("caption"), "说明")
  assert.equal(inbox.pendingFiles.value.length, 0)
})

test("可见消息才确认，重复滚动、出站消息和并发刷新不会重复已读", async () => {
  let release
  const { inbox, posts } = await conversation(() => new Promise(done => { release = done }))
  const incoming = { ...message(6), direction: "incoming" }
  inbox.messages.value = [incoming, message(7)]
  const rect = { left: 5, right: 305, top: 200, bottom: 260 }
  const bubble = { getBoundingClientRect: () => rect, contains: item => item === bubble }
  inbox.messageListRef.value = {
    getBoundingClientRect: () => ({ top: 50, bottom: 500 }),
    querySelector: () => bubble,
  }
  const doc = { visibilityState: "hidden", hasFocus: () => true, elementFromPoint: () => bubble }
  globalThis.document = doc
  window.innerHeight = 600
  try {
    await inbox.acknowledgeVisible()
    doc.visibilityState = "visible"
    rect.top = 520
    await inbox.acknowledgeVisible()
    rect.top = 200
    doc.hasFocus = () => false
    await inbox.acknowledgeVisible()
    assert.equal(posts.length, 0)
    doc.hasFocus = () => true
    const first = inbox.acknowledgeVisible()
    await inbox.acknowledgeVisible()
    await new Promise(resolve => setImmediate(resolve))
    assert.deepEqual(posts, [{ url: "/api/accounts/1/private-chats/7/read", body: { message_id: 6 } }])
    release({ ok: true })
    await first
    await inbox.acknowledgeVisible()
    inbox.messages.value = [incoming, message(8)]
    await inbox.acknowledgeVisible()
    assert.equal(posts.length, 1)
  } finally {
    delete globalThis.document
    delete window.innerHeight
  }
})
