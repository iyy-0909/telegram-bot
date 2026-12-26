import assert from "node:assert/strict"
import test from "node:test"
import { fileURLToPath } from "node:url"
import { createServer } from "vite"
import { createSSRApp, reactive } from "vue"
import { renderToString } from "vue/server-renderer"

// Load the actual Vue component and HTTP client without opening a port or mounting polling hooks.
globalThis.window = { scrollY: 0, scrollTo() {}, addEventListener() {}, removeEventListener() {} }
const vite = await createServer({
  root: fileURLToPath(new URL("..", import.meta.url)),
  envFile: false,
  server: { middlewareMode: true, hmr: false, ws: false, watch: null },
  optimizeDeps: { noDiscovery: true },
})
const [{ default: Inbox }, { http }] = await Promise.all([
  vite.ssrLoadModule("/src/components/MobileAccountInbox.vue"),
  vite.ssrLoadModule("/src/api/client.js"),
]).finally(() => vite.close())

const files = ["a.mov", "b.webm", "c.mp4"].map(name => ({ name, ref: name }))
const message = id => ({ id, telegram_message_id: id + 100, direction: "outgoing" })

async function mountInbox({ onPost, onGet, initialAccountId = 1, drafts = new Map() } = {}) {
  const posts = []
  const gets = []
  http.defaults.adapter = async config => {
    let data = { items: [], messages: [] }
    if (config.method === "post") {
      const body = typeof config.data === "string" ? JSON.parse(config.data) : config.data
      posts.push({ url: config.url, body })
      data = await onPost()
    } else {
      gets.push(config.url)
      if (onGet) data = await onGet(config.url)
    }
    return { config, data, headers: {}, status: 200 }
  }
  const accounts = [1, 2, 3].map(id => ({ id, enabled: id !== 3 }))
  const props = { accounts, initialAccountId, drafts }
  let inbox
  await renderToString(createSSRApp({
    setup() {
      inbox = Inbox.setup(props, { emit() {}, expose() {} })
      return () => null
    },
  }))
  return { inbox, posts, gets }
}

async function conversation(onPost) {
  const { inbox, posts } = await mountInbox({ onPost })
  await inbox.openPeer({ id: 7 })
  return { inbox, posts }
}

test("进入账号和再次点击选最新私信，手动切换后刷新或返回会话保留选择", async () => {
  const { inbox, gets } = await mountInbox({
    onGet: url => ({ latest_account_id: 2, unread_by_account: { 1: 5 }, items: [{ id: 7, url }] }),
  })
  await inbox.loadChats()
  assert.deepEqual(gets, ["/api/accounts/1/private-chats", "/api/accounts/2/private-chats"])
  assert.equal(inbox.selectedAccountId.value, 2)
  assert.equal(inbox.peers.value[0].url, gets[1])
  await inbox.handleAccountChange(1)
  await inbox.loadChats()
  assert.equal(inbox.selectedAccountId.value, 1)
  await inbox.openPeer({ id: 7 })
  await inbox.closePeer()
  assert.equal(inbox.selectedAccountId.value, 1)
  await inbox.selectLatestAccount()
  assert.equal(inbox.selectedAccountId.value, 2)
})

test("无消息或最新账号不可用时沿用有效选择，否则取首个已启用账号", async () => {
  for (const [initialAccountId, latest, expected] of [[2, null, 2], [2, 3, 2], [3, 99, 1], [1, undefined, 1]]) {
    const { inbox, gets } = await mountInbox({
      initialAccountId, onGet: () => ({ latest_account_id: latest }),
    })
    await inbox.loadChats()
    assert.equal(inbox.selectedAccountId.value, expected)
    assert.equal(gets.length, 1)
  }
})

test("304 轮询沿用手选账号和列表，主动点账号不带旧标签并重新选择", async () => {
  const { inbox } = await mountInbox()
  await inbox.loadChats()
  const seen = []
  http.defaults.adapter = async config => {
    const tag = config.headers.get("If-None-Match")
    seen.push([config.url, tag])
    if (tag) return { config, status: 304, headers: { etag: tag } }
    return { config, status: 200, headers: { etag: 'W/"list"' },
      data: { items: [{ id: 9 }], latest_account_id: 1 } }
  }
  await inbox.handleAccountChange(2)
  await inbox.sync.refresh({ silent: true })
  assert.equal(inbox.selectedAccountId.value, 2)
  assert.equal(inbox.peers.value[0].id, 9)
  await inbox.selectLatestAccount()
  assert.equal(inbox.selectedAccountId.value, 1)
  assert.deepEqual(seen.map(call => call[1]), [undefined, 'W/"list"', undefined, undefined])
})

test("迟到的最新私信不能覆盖通知指定的会话或用户刚选定的账号", async () => {
  for (const notification of [true, false]) {
    let finish
    const pending = new Promise(resolve => { finish = resolve })
    const { inbox } = await mountInbox({
      onGet: url => url === "/api/accounts/1/private-chats" ? pending : { latest_account_id: 1 },
    })
    const loading = inbox.loadChats()
    await new Promise(resolve => setImmediate(resolve))
    if (notification) await inbox.openNotification(1, 7)
    else await inbox.handleAccountChange(2)
    finish({ latest_account_id: 2, items: [{ id: 55 }] })
    await loading
    if (notification) {
      assert.equal(inbox.activePeer.value.id, 7)
      await inbox.closePeer()
    }
    assert.equal(inbox.selectedAccountId.value, notification ? 1 : 2)
  }
})

test("常用语转为纯文本，多视频可逐个移除并按顺序发送一次，自动刷新过的消息不重复", async () => {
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
    body: { text: "介绍", format: "text", media: [files[0], files[2]] },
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

test("发送中退出再进入不能重复提交，其他会话可以独立回复，迟到的回执只清原草稿", async () => {
  let finish
  const pending = new Promise(resolve => { finish = resolve })
  const drafts = reactive(new Map())
  const first = await mountInbox({ drafts, onPost: () => pending })
  await first.inbox.openPeer({ id: 7 })
  first.inbox.composer.value = "首次回复"
  const sending = first.inbox.sendMessage()
  await new Promise(resolve => setImmediate(resolve))
  await first.inbox.closePeer(false)
  await first.inbox.openPeer({ id: 8 })
  assert.equal(first.inbox.loading.value.send, false)
  first.inbox.composer.value = "其他客户"
  await first.inbox.closePeer(false)
  const { inbox, posts } = await mountInbox({ drafts, onPost: () => ({ message: message(2) }) })
  await inbox.openPeer({ id: 7 })
  assert.equal(inbox.loading.value.send, true)
  await inbox.sendMessage()
  assert.equal(posts.length, 0)
  finish({ ok: true, message: message(1) })
  await sending
  assert.equal(inbox.loading.value.send, false)
  assert.equal(inbox.composer.value, "")
  await inbox.openPeer({ id: 8 })
  assert.equal(inbox.composer.value, "其他客户")
})

test("回复超时和回执联系人不符时保留文字或视频并提示先核对，输入法确认键不能误发", async () => {
  for (const video of [false, true]) {
    const { inbox, posts } = await conversation(() => {
      if (posts.length === 1) throw Object.assign(new Error("timeout"), { code: "ECONNABORTED" })
      return { message: { ...message(1), account_id: 1, peer_id: 8 } }
    })
    inbox.composer.value = "核对这条回复"
    if (video) inbox.handleFileChange({ target: { files: [new File(["test"], "a.mp4")] } })
    await inbox.sendMessage({ isComposing: true })
    assert.equal(posts.length, 0)
    await inbox.sendMessage()
    assert.match(inbox.error.value, /结果未知.*核对/)
    await inbox.sendMessage()
    assert.match(inbox.error.value, /回执.*核对/)
    assert.equal(posts.length, 2)
    assert.equal(inbox.composer.value, "核对这条回复")
    assert.equal(inbox.pendingFiles.value.length, Number(video))
    assert.equal(inbox.messages.value.length, 0)
  }
})

test("通知跳转先核对联系人，错误会话不显示、不生成也不发送，刷新成功后恢复", async () => {
  let confirmed = false
  const { inbox, posts } = await mountInbox({
    onPost: () => ({ message: message(1) }),
    onGet: url => url.endsWith("/messages")
      ? { peer: { id: 7, account_id: confirmed ? 2 : 1 }, messages: [message(1)] } : {},
  })
  await inbox.openNotification(2, 7)
  assert.equal(inbox.messages.value.length, 0)
  assert.match(inbox.syncError.value, /会话|联系人/)
  await inbox.handleSpace(space())
  inbox.composer.value = "核对后再发"
  await inbox.sendMessage()
  assert.equal(posts.length, 0)
  confirmed = true
  await inbox.loadMessages()
  await inbox.sendMessage()
  assert.equal(posts[0].url, "/api/accounts/2/private-chats/7/messages")
})

test("发送时手动刷新先发后到，旧列表不会覆盖已确认发送的消息", async () => {
  let finish
  const pending = new Promise(resolve => { finish = resolve })
  let refresh = false
  const { inbox } = await mountInbox({
    onPost: () => ({ message: message(3) }),
    onGet: () => refresh ? pending : { messages: [message(1)] },
  })
  await inbox.openPeer({ id: 7 })
  refresh = true
  const loading = inbox.loadMessages()
  await new Promise(resolve => setImmediate(resolve))
  inbox.composer.value = "新消息"
  await inbox.sendMessage()
  finish({ messages: [message(1), message(2)] })
  await loading
  assert.deepEqual(inbox.messages.value.map(m => m.id), [1, 2, 3])
})

test("旧单个视频沿用消息接口，说明转为纯文本后检查长度", async () => {
  const { inbox, posts } = await conversation(() => ({ ok: true, message: message(1) }))
  const text = "<b>" + "字".repeat(1024) + "</b>"
  inbox.insertPhrase({ text: text + "字", rich: true, media: files[0] })
  await inbox.sendMessage()
  assert.equal(posts.length, 0)
  inbox.insertPhrase({ text, rich: true, media: files[0] })
  await inbox.sendMessage()
  assert.deepEqual(posts[0].body, { text: "字".repeat(1024), format: "text", media: files[0] })
  assert.equal(inbox.pendingFiles.value.length, 0)
})

test("手选视频可追加纯文字常用语，仍使用单文件上传接口", async () => {
  const { inbox, posts } = await conversation(() => ({ ok: true, message: message(1) }))
  const file = new File(["test"], "local.mp4", { type: "video/mp4" })
  inbox.handleFileChange({ target: { files: [file] } })
  inbox.insertPhrase({ text: "说明", rich: false, media: null })
  await inbox.sendMessage()
  assert.equal(posts.length, 1)
  assert.equal(posts[0].url, "/api/accounts/1/private-chats/7/media")
  assert.equal(posts[0].body.get("file").name, file.name)
  assert.equal(posts[0].body.get("caption"), "说明")
  assert.equal(posts[0].body.get("rich"), "false")
  assert.equal(inbox.pendingFiles.value.length, 0)
})

test("拦截非视频文件和混合常用语，保留原输入并按字面发送文本", async () => {
  const { inbox, posts } = await conversation(() => ({ ok: true, message: message(1) }))
  const text = "<b>手输 & 保留</b>"
  inbox.composer.value = text
  for (const file of [new File(["test"], "local.txt"), new File(["test"], "local.mp4", { type: "image/jpeg" })]) {
    inbox.handleFileChange({ target: { files: [file] } })
    assert.match(inbox.error.value, /仅支持视频/)
  }
  inbox.insertPhrase({ text: "覆盖", rich: false, media: [files[0], { name: "a.jpg", ref: "a" }] })
  assert.match(inbox.error.value, /非视频附件/)
  assert.equal(inbox.pendingFiles.value.length, 0)
  await inbox.sendMessage()
  assert.deepEqual(posts[0].body, { text, format: "text", media: null })
})

function space(overrides = {}) {
  return {
    type: "keydown", key: " ", cancelable: true, target: { value: "" },
    preventDefault() { this.prevented = true }, ...overrides,
  }
}

test("空格生成 AI 草稿，不自动发送，重复按键、输入法选词和文本内空格不触发", async () => {
  const { inbox, posts } = await conversation(() => ({ draft: "建议回复" }))
  for (const event of [space({ isComposing: true }), space({ keyCode: 229 }), space({ repeat: true }),
    space({ type: "beforeinput", inputType: "insertFromPaste", data: " " })]) {
    await inbox.handleSpace(event)
  }
  assert.equal(posts.length, 0)
  const event = space()
  await Promise.all([inbox.handleSpace(event), inbox.handleSpace(space())])
  assert.equal(event.prevented, true)
  assert.equal(inbox.composer.value, "建议回复")
  const normal = space()
  await inbox.handleSpace(normal)
  assert.equal(normal.prevented, undefined)
  assert.deepEqual(posts.map(post => post.url), ["/api/accounts/1/private-chats/7/ai-reply"])
})

test("软键盘空格支持重试和仅有 input 事件的情况，切换会话后忽略过期草稿", async () => {
  let finish
  const pending = new Promise(resolve => { finish = resolve })
  const { inbox, posts } = await conversation(() => {
    if (posts.length === 1) throw new Error("生成失败")
    return pending
  })
  const insert = { type: "beforeinput", inputType: "insertText", data: " " }
  await inbox.handleSpace(space(insert))
  assert.match(inbox.error.value, /生成失败/)
  assert.equal(inbox.loading.value.ai, false)
  const event = space({ ...insert, type: "input", target: { value: " " } })
  const result = inbox.handleSpace(event)
  assert.equal(event.target.value, "")
  await new Promise(resolve => setImmediate(resolve))
  await inbox.openPeer({ id: 8 })
  assert.equal(inbox.loading.value.ai, false)
  await inbox.openPeer({ id: 7 })
  finish({ draft: "过期" })
  await result
  assert.equal(posts.length, 2)
  assert.equal(inbox.composer.value, "")
})

test("输入取消或跨账号通知跳转后，迟到的 AI 结果不会替换手动回复或新草稿", async () => {
  let finish
  const pending = new Promise(resolve => { finish = resolve })
  const { inbox, posts } = await mountInbox({
    onPost: () => posts.length < 3 ? pending : { draft: "乙账号的回复" },
    onGet: url => url.includes("/2/") ? { peer: { id: 7, account_id: 2 } } : {},
  })
  await inbox.openPeer({ id: 7 })
  const first = inbox.handleSpace(space())
  await new Promise(resolve => setImmediate(resolve))
  inbox.composer.value = "人工回复"
  inbox.cancelAiReply()
  assert.equal(inbox.loading.value.ai, false)
  inbox.composer.value = ""
  const second = inbox.handleSpace(space())
  await new Promise(resolve => setImmediate(resolve))
  await inbox.openNotification(2, 7)
  await inbox.handleSpace(space())
  finish({ draft: "过期内容" })
  await Promise.all([first, second])
  assert.equal(inbox.composer.value, "乙账号的回复")
  assert.deepEqual(posts.map(p => p.url), [1, 1, 2].map(id => `/api/accounts/${id}/private-chats/7/ai-reply`))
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
