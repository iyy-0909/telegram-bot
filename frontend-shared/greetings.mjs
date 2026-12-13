export const MAX_GREETINGS = 10

export function greetingDrafts(account = {}) {
  const items = account.greeting_messages?.length
    ? account.greeting_messages
    : [{ text: account.greeting_message || "" }]
  return items.map(item => ({ text: item.text || "", media: item.media ? { ...item.media } : null }))
}

export function greetingError(item) {
  if (item.uploading) return "请等待附件上传完成"
  if (item.error) return item.error
  const body = item.text.replace(/<\/?[a-zA-Z][^>]*>/g, "").trim()
  if (!body && !item.media) return "请填写文字或上传附件"
  if (item.media && body.length > 1024) return "附件说明最多 1024 个字符"
  return ""
}

export function greetingPayload(form) {
  const items = form.greeting_messages || []
  if (form.greeting_enabled && !items.length) throw new Error("请至少添加一条问候消息")
  return items.flatMap((item, index) => {
    if (!form.greeting_enabled && !item.text.trim() && !item.media) return []
    const error = greetingError(item)
    if (error) throw new Error(`第 ${index + 1} 条问候消息：${error}`)
    return [{ text: item.text.trim(), media: item.media }]
  })
}
