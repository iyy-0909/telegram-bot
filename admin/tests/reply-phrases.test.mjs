import assert from "node:assert/strict"
import test from "node:test"
import {
  attachmentError, editablePhrase, phraseError, phrasePayload, uploadAttachments, visibleLength,
} from "../../frontend-shared/replyPhrases.mjs"

const photo = { ref: "a", name: "商品.jpg", mime: "image/jpeg" }
const video = { ref: "b", name: "介绍.mp4", mime: "video/mp4" }

test("纯文字、富文本、旧单附件及新多附件均能原样读写", () => {
  const raw = [
    "您好", { text: "<b>欢迎</b>", format: "html", media: null },
    { text: "", format: "text", media: photo },
    { text: "商品资料", format: "text", media: [photo, video] },
  ]
  const edited = raw.map(editablePhrase)
  assert.deepEqual(phrasePayload(edited), raw)
  edited.at(-1).attachments.reverse()
  assert.deepEqual(phrasePayload(edited).at(-1).media, [video, photo])
  assert.deepEqual(raw.at(-1).media, [photo, video])
  edited.at(-1).attachments.pop()
  assert.deepEqual(phrasePayload(edited).at(-1).media, video)
  edited.at(-1).attachments.pop()
  assert.equal(phrasePayload(edited).at(-1), "商品资料")
})

test("追加附件时按整条常用语检查数量及每个文件大小", () => {
  const file = { name: "资料.pdf", size: 50 * 1024 * 1024 }
  assert.equal(attachmentError([file, file], 8), "")
  assert.match(attachmentError([file, file], 9), /还能添加 1 个/)
  assert.match(attachmentError([file, { ...file, size: 0 }], 0), /空文件/)
  assert.match(attachmentError([{ ...file, size: file.size + 1 }], 0), /超过 50 MB/)
})

test("可只发附件，带附件时按可见正文的 UTF-16 长度校验", () => {
  const row = editablePhrase({ media: [photo, video], text: "", format: "html" })
  assert.equal(phraseError(row), "")
  row.text = "<b>" + "🎉".repeat(511) + "</b>&amp;好"
  assert.equal(visibleLength(row.text, true), 1024)
  assert.equal(phraseError(row), "")
  row.text += "！"
  assert.match(phraseError(row), /1024/)
  row.attachments = []
  assert.equal(phraseError(row), "")
  row.text = "<b> </b>"
  assert.match(phraseError(row), /填写常用语/)
})

test("部分上传失败后保留顺序，重试只上传尚未成功的文件", async () => {
  const row = editablePhrase({ media: photo })
  const pending = { name: "资料.pdf", size: 1 }
  row.attachments.push({ name: video.name, size: 1 }, pending)
  const requests = []
  const upload = async file => {
    requests.push(file.name)
    if (requests.length === 2) throw new Error("中断")
    return { data: file === pending ? { ...pending, ref: "c" } : video }
  }
  await assert.rejects(uploadAttachments([row], upload), /中断/)
  assert.throws(() => phrasePayload([row]), /上传/)
  assert.deepEqual(row.attachments, [photo, video, pending])
  await uploadAttachments([row], upload)
  assert.deepEqual(requests, [video.name, pending.name, pending.name])
  assert.deepEqual(phrasePayload([row])[0].media.map(file => file.ref), ["a", "b", "c"])
})
