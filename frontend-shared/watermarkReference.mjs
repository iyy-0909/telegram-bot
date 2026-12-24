import { canvasFrame, fitFrames } from "./videoWatermark.mjs"

function waitMedia(element, event, action) {
  return new Promise((resolve, reject) => {
    const finish = ok => {
      clearTimeout(timer)
      element.removeEventListener(event, success)
      element.removeEventListener("error", failure)
      if (ok) resolve()
      else reject(Error("浏览器无法读取文件，请换用其他视频或截图"))
    }
    const success = () => finish(true)
    const failure = () => finish(false)
    const timer = setTimeout(failure, 10000)
    element.addEventListener(event, success)
    element.addEventListener("error", failure)
    action()
  })
}

export async function openMedia(file) {
  const video = file.type.startsWith("video/") || /\.(mp4|mov|webm|m4v)$/i.test(file.name)
  const element = video ? document.createElement("video") : new Image()
  if (video) {
    element.muted = true
    element.playsInline = true
    element.preload = "auto"
  }
  const url = URL.createObjectURL(file)
  let references
  function dispose() {
    references = undefined
    URL.revokeObjectURL(url)
    element.removeAttribute("src")
    if (video) element.load()
  }
  try {
    await waitMedia(element, video ? "loadeddata" : "load", () => { element.src = url })
    const duration = video ? element.duration : 0
    if (video && (!Number.isFinite(duration) || duration <= 0)) throw Error("无法读取视频时长")
    async function frame(seconds, edge) {
      if (video && Math.abs(element.currentTime - seconds) > 0.001) {
        await waitMedia(element, "seeked", () => { element.currentTime = seconds })
      }
      return canvasFrame(element, edge)
    }
    async function samples() {
      const frames = []
      for (let i = 0; i < 9; i++) frames.push(await frame(duration * (i + 0.5) / 9, 480))
      return fitFrames(frames, 920000, 480)
    }
    // Keep the requested preview separate from the samples used for matching.
    // Both sets share the same dimensions and the existing upload budget.
    async function clip(position, { fixed = false, still = false } = {}) {
      const count = still ? 1 : Math.min(16, Math.floor(duration * 8))
      if (!still && count < 5) throw Error("视频太短，请换用至少 0.7 秒的视频")
      const start = still ? position : Math.max(0, Math.min(position, duration - count / 8))
      const images = []
      // Seek the adjacent frame once. Keep the requested first frame at
      // index zero and exclude all calibration images from video playback.
      const neighbor = fixed && still && start >= 1 / 8 ? await frame(start - 1 / 8, 640) : null
      for (let i = 0; i < count; i++) images.push(await frame(start + i / 8, 640))
      if (fixed) {
        if (!references) {
          const samples = []
          for (let i = 0; i < 9; i++) samples.push(await frame(duration * (i + 0.5) / 9, 640))
          references = samples
        }
        images.push(...references)
      }
      if (neighbor) images.push(neighbor)
      const encoded = fitFrames(images, 920000, 640, "image/jpeg")
      const format = still ? "image" : element.canPlayType('video/mp4; codecs="avc1.42E01E"') ? "mp4" : "webm"
      return {
        frames: encoded.slice(0, count), format, start,
        reference_frames: fixed ? encoded.slice(count, count + 9) : undefined,
        neighbor_frame: neighbor ? encoded[count + 9] : undefined,
      }
    }
    return { url, duration, frame, samples, clip, dispose }
  } catch (error) {
    dispose()
    throw error
  }
}

export function textOverlay(text) {
  const canvas = document.createElement("canvas")
  const ctx = canvas.getContext("2d")
  canvas.height = 64
  canvas.width = Math.min(480, Math.max(120, text.length * 36 + 32))
  ctx.fillStyle = "#182336"
  ctx.fillRect(0, 0, canvas.width, canvas.height)
  ctx.fillStyle = "#ffffff"
  ctx.font = "bold 32px sans-serif"
  ctx.textAlign = "center"
  ctx.textBaseline = "middle"
  ctx.fillText(text, canvas.width / 2, 32, canvas.width - 24)
  return fitFrames([canvas], 48000, 480)[0]
}
