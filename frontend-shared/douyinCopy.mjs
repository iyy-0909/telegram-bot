import { openMedia } from "./watermarkReference.mjs"
import { fitFrames } from "./videoWatermark.mjs"

export function shareLink(value) {
  const urls = value.match(/https:\/\/(?:v\.douyin\.com\/[a-z0-9_-]{4,80}|(?:www\.|m\.)?(?:iesdouyin|douyin)\.com\/(?:share\/)?video\/\d{10,22})\/?(?=[?#\s，。！、,;；)）】]|$)/gi)
  return urls?.length === 1 ? urls[0] : ""
}

// Material limits count Unicode characters. Telegram delivery limits count UTF-16 units.
export function materialIssue(input, transcript, notes) {
  if (typeof input === "string" && [...input].length > 4096) return "分享文字最多 4096 个字符，请精简后重试"
  if ([...transcript].length > 8000) return "语音转写最多 8000 个字符，请精简后重试"
  if ([...notes].length > 500) return "补充说明最多 500 个字符，请精简后重试"
  return ""
}

export function draftLengthHint(text, hasVideo = false) {
  const size = text.trim().length
  if (size > 4096) return "超过纯文字上限 4096，视频配文上限为 1024。可复制全文，或编辑后再使用。"
  if (size <= 1024) return ""
  return hasVideo ? "当前任务有视频，配文上限为 1024。可复制全文，或精简后填入。"
    : "超过视频配文上限 1024，仍可使用纯文字或复制全文。"
}

export function initialDouyinProvider(profiles, defaultId) {
  const available = profiles.filter(item => item.configured)
  return available.find(item => item.id === defaultId)?.id || available[0]?.id || ""
}

export function douyinModel(profile) {
  return profile?.kind === "deepseek" ? "deepseek-flash" : profile?.model || ""
}

// Preserve the downloaded MP4 bytes. An explicit save never requests a caption.
export function downloadDouyinVideo(video) {
  const link = document.createElement("a")
  const url = URL.createObjectURL(video)
  try {
    link.href = url
    link.download = "抖音视频.mp4"
    document.body.appendChild(link)
    link.click()
  } finally {
    link.remove()
    // Let the browser consume the blob URL before releasing it.
    setTimeout(() => URL.revokeObjectURL(url), 30000)
  }
}

export async function readDouyinSource(api, source, signal) {
  if (source instanceof Blob) return { video: source }
  const { data, headers } = await api.readDouyinVideo(source, signal)
  signal.throwIfAborted()
  const invalid = "视频数据不完整，请重试或选择本地视频"
  if (!(data instanceof Blob) || !data.size) throw Error(invalid)
  // Older servers return the MP4 directly, without title or description.
  if (data.type.startsWith("video/")) return { video: data }
  // XHR may omit the multipart boundary from Blob.type. Preserve the full HTTP header.
  const contentType = headers?.["content-type"] || data.type
  if (!contentType.startsWith("multipart/form-data")) throw Error(invalid)
  let form
  try {
    form = await new Response(data, { headers: { "Content-Type": contentType } }).formData()
  } catch {
    throw Error(invalid)
  }
  const video = form.get("video")
  if (!(video instanceof Blob) || !video.size || video.type !== "video/mp4") throw Error(invalid)
  return { video, metadata: { title: form.get("title"), description: form.get("description") } }
}

// A single video can be shared with different text. Only cache what came from the video page.
export function captionMetadata(input, { metadata }) {
  // Local files have no share text. Legacy caption endpoints reject unknown fields.
  if (typeof input !== "string" || !metadata) return {}
  const text = input.trim()
  const link = shareLink(text)
  if (!link) return {}
  const fields = {}
  for (const [key, limit] of [["title", 1024], ["description", 8000]]) {
    const value = metadata[key]
    if (typeof value === "string" && value.trim()) fields[key] = [...value.trim()].slice(0, limit).join("")
  }
  const onlyUrl = text === link || (text.startsWith(link) && /^[?#]\S*$/.test(text.slice(link.length)))
  if (!onlyUrl) {
    if ([...text].length > 4096) throw Error("分享文字最多 4096 个字符，请精简后重试")
    fields.share_text = text
  }
  return fields
}

export function sampleTimes(seconds) {
  const count = 4 * Math.min(6, Math.max(1, Math.ceil(seconds / 6)))
  return Array.from({ length: count }, (_, i) => seconds * (i + 0.5) / count)
}

// Group four consecutive frames per image to bound request size on both clients.
export async function videoSheets(file, signal) {
  const media = await openMedia(file)
  try {
    if (!media.duration) throw Error("请选择可播放的视频文件")
    if (media.duration > 300) throw Error("请选择 5 分钟以内的短视频")
    const sheets = []
    const times = sampleTimes(media.duration)
    for (const [i, time] of times.entries()) {
      signal.throwIfAborted()
      const frame = await media.frame(time, 640)
      const { width, height } = frame
      if (i % 4 === 0) {
        const sheet = document.createElement("canvas")
        sheet.width = width * 2
        sheet.height = height * 2
        sheets.push(sheet)
      }
      sheets.at(-1).getContext("2d").drawImage(frame, (i % 2) * width, Math.floor((i % 4) / 2) * height)
    }
    return fitFrames(sheets, 910000, 1280, "image/jpeg")
  } finally {
    media.dispose()
  }
}

export async function readableError(error) {
  const status = error?.response?.status
  if (status === 401) return "登录已过期，请重新登录"
  if (status === 403 && typeof error.response?.data?.detail !== "string") return "当前账号没有操作权限，请联系管理员"
  if (status === 413) return "文件过大，请换用较短的视频"
  if (error?.code === "ECONNABORTED") return "请求超时，请稍后重试"
  let data = error?.response?.data
  if (data instanceof Blob) {
    try { data = JSON.parse(await data.text()) } catch { data = null }
  }
  if (typeof data?.detail === "string") return data.detail
  if (!error?.isAxiosError && error?.message) return error.message
  return "请求失败，请检查网络后重试"
}

// Decode in the browser. The speech endpoint receives bounded mono samples only.
export async function audioTrack(file) {
  const Context = window.OfflineAudioContext || window.webkitOfflineAudioContext
  if (!Context) throw Error("浏览器不支持音轨解码")
  const ctx = new Context(1, 1, 16000)
  const decoded = await ctx.decodeAudioData(await file.arrayBuffer())
  if (decoded.length > 300 * 16000) throw Error("音轨超过 5 分钟")
  const tracks = Array.from({ length: decoded.numberOfChannels }, (_, i) => decoded.getChannelData(i))
  const pcm = new Int16Array(decoded.length)
  let peak = 0
  for (let i = 0; i < pcm.length; ++i) {
    let value = 0
    for (const channel of tracks) value += channel[i]
    pcm[i] = Math.round(Math.max(-1, Math.min(1, value / tracks.length)) * 32767)
    peak = Math.max(peak, Math.abs(pcm[i]))
  }
  return peak < 66 ? null : new Blob([pcm], { type: "application/octet-stream" })
}

export function deliveryPayload(id, channel, mode, text) {
  if (!channel?.id || !channel.binding) throw Error("请选择可用的目标频道")
  if (!["text", "video"].includes(mode)) throw Error("请选择发送方式")
  const limit = mode === "video" ? 1024 : 4096
  if (!text.trim() || text.trim().length > limit) throw Error("文案长度须为 1 至 " + limit + " 个字符")
  return { request_id: id, channel_id: channel.id, binding: channel.binding, mode, text: text.trim(), confirmed: true }
}
