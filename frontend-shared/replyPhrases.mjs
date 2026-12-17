import { parseTelegramPreview } from "./telegramPreview.mjs"

export const MAX_MEDIA = 10
export const MAX_PHRASES = 50

export function mediaList(media) {
  return Array.isArray(media) ? media.slice() : media ? [media] : []
}

export function packMedia(list) {
  return list.length > 1 ? list.slice() : list[0] || null
}

function flatten(nodes) {
  return nodes.map(node => node.type === "text" ? node.text : flatten(node.children)).join("")
}

export function visibleText(text, rich) {
  return rich ? flatten(parseTelegramPreview(text)) : text
}

export function visibleLength(text, rich = false) {
  return visibleText(text, rich).length
}

export function editablePhrase(item = "") {
  const value = typeof item === "string" ? { text: item } : item
  return {
    key: Symbol(), text: value.text || "", format: value.format || "text",
    attachments: mediaList(value.media), touched: false,
  }
}

export function attachmentError(files, existingCount) {
  if (existingCount + files.length > MAX_MEDIA) return `每条最多 ${MAX_MEDIA} 个附件，还能添加 ${MAX_MEDIA - existingCount} 个`
  const invalid = files.find(file => !file.size || file.size > 50 * 1024 * 1024)
  if (invalid) return `${invalid.name} ${invalid.size ? "超过 50 MB" : "是空文件"}，请重新选择`
  return ""
}

export function phraseError(phrase) {
  const { text, format, attachments } = phrase
  if (text.length > 4000) return "常用语最多 4000 个字符"
  if (attachments.length > MAX_MEDIA) return `每条最多 ${MAX_MEDIA} 个附件`
  const body = visibleText(text, format === "html")
  if (!attachments.length && !body.trim()) return "请填写常用语或添加附件"
  if (attachments.length && body.length > 1024) return "附件说明最多 1024 个字符"
  return ""
}

export function phrasePayload(phrases) {
  return phrases.map(({ text, format, attachments }) => {
    if (attachments.some(item => !item.ref)) throw new Error("请等待所有附件上传完成")
    return format === "text" && !attachments.length ? text : { text, format, media: packMedia(attachments) }
  })
}

// Keep each successful upload in its original position when a later upload fails.
export async function uploadAttachments(phrases, upload) {
  for (const phrase of phrases) {
    for (const [index, file] of phrase.attachments.entries()) {
      if (file.ref) continue
      const { data } = await upload(file, phrase, index)
      if (!data?.ref) throw new Error("文件上传未完成")
      phrase.attachments[index] = data
    }
  }
}
