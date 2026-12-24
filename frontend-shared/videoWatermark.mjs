export const defaults = {
  enabled: false, mode: "auto", method: "repair", failure: "skip", target_text: "", regions: [], replacement: "",
}

export const methods = {
  text: "智能文字去除", fixed: "固定透明水印", repair: "画面修复", blur: "局部模糊", crop: "裁剪边缘", replace: "自定义覆盖",
}

export function videoPreviewApi(client, base = "") {
  return async payload => (await client.post(base + "/api/video-watermark/preview", payload, { timeout: 45000 })).data
}

export function rectangle(first, last) {
  const clamp = v => Math.round(Math.max(0, Math.min(1, v)) * 100000) / 100000
  const [x1, x2] = [clamp(first.x), clamp(last.x)].sort((a, b) => a - b)
  const [y1, y2] = [clamp(first.y), clamp(last.y)].sort((a, b) => a - b)
  return { x: x1, y: y1, w: clamp(x2 - x1), h: clamp(y2 - y1) }
}

export function regionError(r) {
  if (!r || Object.keys(r).length !== 4 || ![r.x, r.y, r.w, r.h].every(Number.isFinite)
      || r.x < 0 || r.y < 0 || r.x + r.w > 1.000001 || r.y + r.h > 1.000001) return "选区超出画面"
  if (r.w < 0.01 || r.h < 0.01) return "选区太小，请重新拖动框选"
  if (r.w * r.h > 0.35) return "单个选区不能超过画面的 35%"
  return ""
}

export function watermarkError(value) {
  if (!value) return ""
  const { enabled, mode, method, failure, regions, replacement, target_text } = { ...defaults, ...value }
  if (typeof enabled !== "boolean" || !["auto", "manual"].includes(mode) ||
      !Object.hasOwn(methods, method) || !["skip", "original"].includes(failure) ||
      !Array.isArray(regions) || regions.length > 5 || typeof replacement !== "string") return "视频去水印设置无效"
  if (typeof target_text !== "string" || target_text.length > 256) return "水印文字最多 256 个字符"
  if (target_text) {
    const terms = target_text.split(/\r?\n/)
    if (!target_text.trim() || terms.length > 8 || terms.some(t => t.trim().length > 80)) {
      return "水印文字最多 8 行，每行不超过 80 个字符，不能只填空白"
    }
  }
  if (replacement && (replacement.length > 48000 || !/^data:image\/png;base64,iVBORw0KGgo[A-Za-z0-9+/]+=*$/.test(replacement))) return "请重新选择覆盖图片"
  const regionIssue = regions.map(regionError).find(Boolean)
  if (regionIssue) return regionIssue
  if (!enabled) return ""
  if (method === "replace" && !replacement) return "请先设置用于覆盖的图片或文字"
  if (mode === "auto") return ""
  if (!regions.length) return "请先在参考画面上框选水印"
  if (method === "crop") {
    const margins = [0, 0, 0, 0]
    for (const r of regions) {
      const cuts = [r.x + r.w, r.y + r.h, 1 - r.x, 1 - r.y]
      const side = cuts.indexOf(Math.min(...cuts))
      margins[side] = Math.max(margins[side], cuts[side])
    }
    const [left, top, right, bottom] = margins
    if (Math.max(...margins) > 0.30 || (1 - left - right) * (1 - top - bottom) < 0.60) {
      return "裁剪过多，请缩小选区或改用画面修复"
    }
  }
  return ""
}

export function parseTemplate(raw) {
  const obj = JSON.parse(raw)
  if (!obj || typeof obj !== "object" || Array.isArray(obj) || !Object.hasOwn(obj, "mode") ||
      Object.keys(obj).some(key => !Object.hasOwn(defaults, key))) throw Error("无效的去水印模板")
  const next = { ...defaults, ...obj, enabled: true }
  const error = watermarkError(next)
  if (error) throw Error(error)
  return next
}

export function canvasFrame(source, edge) {
  const w = source.videoWidth || source.naturalWidth || source.width
  const h = source.videoHeight || source.naturalHeight || source.height
  const scale = Math.min(1, edge / Math.max(w, h))
  const canvas = document.createElement("canvas")
  canvas.width = Math.max(1, Math.round(w * scale))
  canvas.height = Math.max(1, Math.round(h * scale))
  const ctx = canvas.getContext("2d")
  ctx.fillStyle = "#182336"
  ctx.fillRect(0, 0, canvas.width, canvas.height)
  ctx.drawImage(source, 0, 0, canvas.width, canvas.height)
  return canvas
}

export function fitFrames(frames, budget, edge, type = "image/png") {
  while (edge >= 80) {
    const encoded = frames.map(frame => canvasFrame(frame, edge).toDataURL(type, 0.85))
    if (encoded.reduce((n, data) => n + data.length, 0) <= budget) return encoded
    edge = Math.floor(edge * 0.8)
  }
  throw Error("画面过大，请更换参考文件")
}

export function sourcePost(form) {
  if (!form) return ""
  if ("source_url" in form) return (form.source_url || "").trim()
  return form.start_message_url?.trim() || form.end_message_url?.trim() || ""
}

export function sourceVideoApi(client, base = "") {
  return async (source_url, account_id, signal, onDownloadProgress) => {
    try {
      const { data } = await client.post(base + "/api/video-watermark/source",
        { source_url, account_id: account_id || null },
        // Bounded Telegram download, then a second transfer to the browser.
        { responseType: "blob", timeout: 5 * 3600_000, signal, onDownloadProgress })
      if (!data?.size || !data.type.startsWith("video/")) throw Error("源视频不可用")
      return data
    } catch (error) {
      if (signal.aborted) throw error
      let body = error.response?.data
      if (body instanceof Blob) {
        try { body = JSON.parse(await body.text()) } catch { body = null }
      }
      const detail = body?.detail || body?.message
      throw Error(typeof detail === "string" ? detail : "下载源视频失败，请检查链接和采集账号后重试")
    }
  }
}
