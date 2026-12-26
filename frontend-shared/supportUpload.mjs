function mediaType(file, data) {
  if (data.media_type) return data.media_type
  const type = file.type || data.content_type || ""
  if (type.startsWith("image/")) return type === "image/gif" || /\.gif$/i.test(file.name) ? "animation" : "photo"
  if (type.startsWith("video/")) return "video"
  if (type.startsWith("audio/")) return "audio"
  return "document"
}

// Both editors reuse a reactive form, including when reopening the same Bot.
// Scope the callback to this editor instance AND the latest file selection.
export function createSupportUpload({ form, active, upload, setBusy, notify }) {
  let session = 0
  let latest = 0

  function reset() {
    session++
    setBusy(false)
  }
  function clear() {
    latest++
    setBusy(false)
    form.welcome_media_file_id = ""
    form.welcome_media_type = "text"
  }
  function open() {
    reset()
    const editor = session
    const botId = form.id
    const current = () => editor === session && form.id === botId && active()
    return async request => {
      if (!current()) return
      const ticket = ++latest
      const file = request.file || request
      const valid = () => ticket === latest && current()
      setBusy(true)
      try {
        if (file.size > 50 * 1024 * 1024) throw new Error("欢迎媒体不能超过 50 MB")
        const { data } = await upload(file)
        if (!valid()) return
        const reference = data?.media_ref || data?.file_id
        if (data?.ok === false || !reference) throw new Error(data?.message || "未收到欢迎媒体文件编号，请重新上传")
        form.welcome_media_type = mediaType(file, data)
        form.welcome_media_file_id = reference
        notify("success", "欢迎媒体已上传")
      } catch (error) {
        if (!valid()) return
        const data = error?.response?.data
        notify("error", data?.detail || data?.message || error?.message || "上传欢迎媒体失败")
      } finally {
        if (valid()) setBusy(false)
      }
    }
  }
  return { open, clear, reset }
}
