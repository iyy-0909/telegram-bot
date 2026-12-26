const previewFieldErrors = {
  text: "请填写 1 到 16000 字的源文案。",
  provider: "请选择可用的模型供应商。",
  max_chars: "最大输出字数应为 100 到 4000 的整数。",
  rewrite_ratio: "改写比例应为 0 到 100 的整数。",
}

export function previewRequestError(err, elapsedMs) {
  const status = err?.response?.status
  const detail = err?.response?.data?.detail
  const seconds = Math.max(0, Math.round(elapsedMs / 1000))
  const info = [status && `HTTP ${status}`, `耗时 ${seconds} 秒`].filter(Boolean).join("，")
  let reason
  if (status === 401 || err?.isSessionCanceled) {
    reason = "登录状态已变化，请确认当前账号后重新登录。"
  } else if (status === 403) {
    reason = "当前账号没有 AI 配置权限，请联系管理员。"
  } else if (status === 422) {
    const field = Array.isArray(detail) ? detail[0]?.loc?.at(-1) : undefined
    reason = Object.hasOwn(previewFieldErrors, field) ? previewFieldErrors[field] : "请检查源文案、最大输出字数和改写比例。"
  } else if ([408, 504, 524].includes(status) || ["ECONNABORTED", "ETIMEDOUT"].includes(err?.code)) {
    reason = "等待试写结果超时，模型可能仍在处理，请勿连续提交。"
  } else if (status === 429) {
    reason = "试写请求过于频繁，请稍后再试。"
  } else if (status >= 500) {
    reason = "试写服务暂时无法返回结果，请稍后再试。"
  } else if (err?.code === "ERR_NETWORK") {
    reason = "连接中断，请检查网络。模型可能仍在处理，请勿连续提交。"
  } else if (err?.code === "ERR_CANCELED") {
    reason = "本次试写已取消。"
  } else {
    reason = "未收到完整的试写结果，请稍后再试。"
  }
  return `${reason}源文案已保留。（${info}）`
}

export function aiPromptApi(http, base = "") {
  const prompts = base + "/api/ai/prompts"
  const history = base + "/api/ai/rewrite-history"
  const commonRules = base + "/api/ai/common-rules"
  return {
    getDouyinSettings: signal => http.get(base + "/api/settings/ai", { signal }),
    readDouyinVideo: (share, signal) => http.post(base + "/api/ai/douyin/source?metadata=true", { share },
      { responseType: "blob", timeout: 90000, signal }),
    transcribeDouyin: (audio, signal) => {
      const form = new FormData()
      form.append("audio", audio, "speech.pcm")
      return http.post(base + "/api/ai/douyin/speech", form, { timeout: 270000, signal })
    },
    writeDouyinCopy: (sheets, signal, transcript = "", notes = "", metadata = {}, provider) =>
      http.post(base + "/api/ai/douyin/caption", {
        sheets, transcript, notes, ...metadata, ...(provider ? { provider } : {}),
      }, { timeout: 270000, signal }),
    douyinChannels: () => http.get(base + "/api/ai/douyin/channels"),
    douyinReceipts: before => http.get(base + "/api/ai/douyin/receipts", { params: { before } }),
    publishDouyin: (payload, video) => {
      const form = new FormData()
      form.append("payload", JSON.stringify(payload))
      if (payload.mode === "video") form.append("video", video, "post.mp4")
      return http.post(base + "/api/ai/douyin/publish", form, { timeout: 360000 })
    },
    douyinReceipt: request_id => http.post(base + "/api/ai/douyin/receipt", { request_id }),
    getAiCommonRules: () => http.get(commonRules),
    updateAiCommonRules: data => http.put(commonRules, data),
    getAiPrompts: () => http.get(prompts),
    getAiPromptPresets: () => http.get(prompts + "/presets"),
    listRewriteHistory: (page, pageSize, signal) => http.get(history, { params: { page, page_size: pageSize }, signal }),
    getRewriteHistory: (id, signal) => http.get(history + "/" + id, { signal }),
    previewAiRewrite: data => http.post(prompts + "/preview", data, { timeout: 620000 }),
    createAiPrompt: data => http.post(prompts, data),
    updateAiPrompt: (id, data) => http.put(prompts + "/" + id, data),
    setDefaultAiPrompt: id => http.post(prompts + "/" + id + "/default"),
    deleteAiPrompt: id => http.delete(prompts + "/" + id),
  }
}
