<template>
  <div ref="container" class="message-media">
    <div v-if="error" role="status" class="media-state">
      {{ error }}
      <request-button v-if="retryable" link type="primary" @click="load">重试</request-button>
    </div>
    <div v-else-if="unsupported" class="media-state">
      <strong>{{ message.media_name || "附件" }}</strong>
      <span>此格式暂不支持聊天内预览</span>
    </div>
    <img v-else-if="url && kind === 'image'" :src="url" :alt="message.media_name || '图片消息'" @error="playbackError" />
    <video v-else-if="url && kind === 'video'" :src="url" controls playsinline preload="metadata" @error="playbackError" />
    <audio v-else-if="url && kind === 'audio'" :src="url" controls preload="metadata" @error="playbackError" />
    <object v-else-if="url && kind === 'pdf'" :data="url" type="application/pdf" :aria-label="message.media_name || 'PDF 文档'">
      当前浏览器无法预览此 PDF
    </object>
    <template v-else-if="kind === 'text' && ready">
      <pre>{{ preview || "空文本" }}</pre>
      <small v-if="truncated">仅显示前 64 KB</small>
    </template>
    <span v-else class="media-state" role="status">正在加载媒体…</span>
  </div>
</template>

<script setup>
import { onBeforeUnmount, onMounted, ref } from "vue"
import { getAccountPrivateMessageMedia } from "../api"

const props = defineProps({
  accountId: { type: Number, required: true },
  peerId: { type: Number, required: true },
  message: { type: Object, required: true },
})
const container = ref(null)
const url = ref("")
const kind = ref("")
const error = ref("")
const ready = ref(false)
const unsupported = ref(false)
const retryable = ref(false)
const preview = ref("")
const truncated = ref(false)
let observer
let request
const extensions = {
  jpg: "image/jpeg", jpeg: "image/jpeg", png: "image/png", gif: "image/gif", webp: "image/webp",
  avif: "image/avif", bmp: "image/bmp", mp4: "video/mp4", mov: "video/quicktime",
  webm: "video/webm", m4v: "video/mp4", ogg: "audio/ogg", oga: "audio/ogg", opus: "audio/ogg",
  mp3: "audio/mpeg", m4a: "audio/mp4", wav: "audio/wav", flac: "audio/flac",
  pdf: "application/pdf", txt: "text/plain", csv: "text/csv", log: "text/plain",
}

function previewType(contentType) {
  const mime = (contentType || "").split(";")[0].toLowerCase().trim()
  if (mime.startsWith("image/")) return ["image", mime]
  if (mime.startsWith("video/")) return ["video", mime]
  if (mime.startsWith("audio/")) return ["audio", mime]
  if (mime === "application/pdf") return ["pdf", mime]
  if (["text/plain", "text/csv", "text/markdown"].includes(mime)) return ["text", mime]
  return []
}

// Some older Telegram documents were saved with neither a filename nor a MIME type.
async function detectMedia(blob) {
  const bytes = new Uint8Array(await blob.slice(0, 32).arrayBuffer())
  const header = String.fromCharCode(...bytes)
  if (header.startsWith("\x89PNG\r\n\x1a\n")) return "image/png"
  if (header.startsWith("\xff\xd8\xff")) return "image/jpeg"
  if (header.startsWith("GIF87a") || header.startsWith("GIF89a")) return "image/gif"
  if (header.startsWith("RIFF") && header.slice(8, 12) === "WEBP") return "image/webp"
  if (header.startsWith("RIFF") && header.slice(8, 12) === "WAVE") return "audio/wav"
  if (header.startsWith("OggS")) return "audio/ogg"
  if (header.startsWith("ID3")) return "audio/mpeg"
  if (header.slice(4, 8) === "ftyp") return header.slice(8, 12) === "M4A " ? "audio/mp4" : "video/mp4"
  if (header.startsWith("%PDF-")) return "application/pdf"
  return ""
}

async function load() {
  if (request) return
  const m = props.message
  const suffix = (m.media_name || "").toLowerCase().split(".").pop()
  const tagTypes = { photo: "image/jpeg", video: "video/mp4", animation: "video/mp4", voice: "audio/ogg", audio: "audio/mpeg" }
  const type = previewType(m.media_mime_type)
  let [format, mime] = type.length ? type : previewType(extensions[suffix] || tagTypes[m.media_type])
  const unknown = !m.media_name && (!m.media_mime_type || m.media_mime_type === "application/octet-stream")
  if (!format && !unknown) {
    unsupported.value = true
    return
  }
  const controller = new AbortController()
  request = controller
  try {
    const response = await getAccountPrivateMessageMedia(props.accountId, props.peerId, m.id, controller.signal)
    const blob = response.data
    error.value = ""
    if (!format) {
      [format, mime] = previewType(await detectMedia(blob))
    }
    if (!format || (format === "pdf" && navigator.pdfViewerEnabled === false)) {
      unsupported.value = true
      return
    }
    kind.value = format
    if (format === "text") {
      const maxBytes = 65536
      preview.value = await blob.slice(0, maxBytes).text()
      truncated.value = blob.size > maxBytes
    } else {
      if (format === "pdf" && !(await blob.slice(0, 5).text()).startsWith("%PDF-")) {
        unsupported.value = true
        return
      }
      if (controller.signal.aborted) return
      url.value = URL.createObjectURL(blob.slice(0, blob.size, mime))
    }
    ready.value = true
  } catch (exc) {
    if (controller.signal.aborted) return
    const status = exc?.response?.status
    retryable.value = ![401, 403].includes(status)
    error.value = status === 403 ? "没有查看此附件的权限" : status === 401 ? "请重新登录后查看附件" : "附件加载失败"
  } finally {
    request = null
  }
}

function playbackError() {
  unsupported.value = true
}

onMounted(() => {
  if (!("IntersectionObserver" in window)) return load()
  observer = new IntersectionObserver(entries => {
    if (entries.some(entry => entry.isIntersecting)) {
      observer.disconnect()
      load()
    }
  }, { root: container.value.closest(".message-list"), rootMargin: "100px" })
  observer.observe(container.value)
})
onBeforeUnmount(() => {
  observer?.disconnect()
  request?.abort()
  if (url.value) URL.revokeObjectURL(url.value)
})
</script>

<style scoped>
.message-media { max-width: 100%; min-width: 0; margin-bottom: 4px; }
.message-media img, .message-media video, .message-media audio, .message-media object {
  display: block;
  width: min(60vw, 280px);
  max-width: 100%;
}
.message-media img, .message-media video { max-height: 300px; object-fit: contain; border-radius: 6px; }
.message-media object { height: 280px; border: 0; }
.message-media pre { max-height: 240px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; margin: 0; }
.media-state, .message-media small { color: var(--muted); font-size: 12px; }
.media-state { display: grid; justify-items: start; gap: 3px; overflow-wrap: anywhere; }
</style>
