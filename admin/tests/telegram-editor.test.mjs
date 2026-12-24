import assert from "node:assert/strict"
import test from "node:test"
import { emojiAction, formats, formatSelection, linkAction } from "../../frontend-shared/telegramFormat.mjs"
import { parseTelegramPreview } from "../../frontend-shared/telegramPreview.mjs"
import { scheduleDraft, schedulePayload } from "../../frontend-shared/scheduledTasks.mjs"

const selection = (selectionStart, selectionEnd) => ({ selectionStart, selectionEnd })
const [bold, italic] = formats

test("首次排版只转义一次，保留表情、选区和换行，再次点击取消格式", () => {
  const first = formatSelection("⭐<b> & 欢迎\n", selection(7, 9), bold, false)
  assert.equal(first.value, "⭐&lt;b&gt; &amp; <b>欢迎</b>\n")
  const range = selection(first.start, first.end)
  assert.equal(formatSelection(first.value, range, bold).value, "⭐&lt;b&gt; &amp; 欢迎\n")
  const nested = formatSelection(first.value, range, italic)
  assert.equal(formatSelection(nested.value, selection(nested.start, nested.end), { key: "clear" }).value, "⭐&lt;b&gt; &amp; 欢迎\n")
})

test("避免截断标签、实体与跨标签选区", () => {
  for (const range of [selection(1, 4), selection(3, 7), selection(4, 15)]) {
    assert.throws(() => formatSelection("<b>字&amp;符</b>后", range, italic))
  }
  assert.equal(formatSelection("第一行\n第二行", selection(0, 7), formats.find(t => t.key === "quote")).value,
    "<blockquote>第一行\n第二行</blockquote>")
})

test("链接限制协议，模板由服务端转义，预览不创建链接、脚本或外部资源", () => {
  for (const url of ["javascript:alert(1)", "https://", 'https://host/"', "tg://bad name"]) {
    assert.throws(() => linkAction(url))
  }
  const url = "tg://resolve?domain=demo&start=1"
  assert.match(linkAction(url).prefix, /&amp;start/)
  assert.ok(linkAction(url, true).prefix.includes(url))
  const nodes = parseTelegramPreview('<a href="https://example.org">查看</a><img src="bad"><script>alert()</script>', true)
  assert.deepEqual(nodes, [{ type: "element", tag: "span", kind: "a", children: [{ type: "text", text: "查看" }] }])
})

test("会员表情使用字符串保存长 ID，预览显示备用表情", () => {
  const action = emojiAction("5368324170671202286", "👩‍💻")
  const { value } = formatSelection("", selection(0, 0), action)
  assert.equal(value, '<tg-emoji emoji-id="5368324170671202286">👩‍💻</tg-emoji>')
  assert.equal(parseTelegramPreview(value, true)[0].children[0].text, "👩‍💻")
  for (const id of ["0", "1e6", "9223372036854775808"]) assert.throws(() => emojiAction(id, "⭐"))
  assert.throws(() => emojiAction("123", "<b>"))
})

test("定时任务只有用户选择格式后才以 HTML 发送", () => {
  const plain = scheduleDraft({ content: "<b>原样</b>" })
  assert.equal(schedulePayload(plain).content_is_html, undefined)
  const rich = scheduleDraft({ ...plain, content_is_html: true })
  assert.equal(schedulePayload(rich).content_is_html, true)
  assert.equal(schedulePayload(rich).content, plain.content)
})
