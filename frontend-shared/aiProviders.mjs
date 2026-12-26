const knownNames = { grok: "Grok（xAI）", deepseek: "DeepSeek", openai: "OpenAI" }

export const promptFields = [
  { value: "rewrite_prompt", label: "频道改写", hint: "写清频道的口吻、信息重点和排版要求。监听与克隆任务会读取这里的设置。" },
  { value: "douyin_prompt", label: "抖音文案", hint: "写清想向订阅者分享的内容和语气。生成视频配文需要模型支持图片输入。" },
  { value: "inbox_prompt", label: "私信拟回复", hint: "私信拟回复使用默认 AI，已配置 Parlant 的账号优先使用 Parlant。" },
]

export function providerId(value, fallback = "grok") {
  return String(value || "").trim() || fallback || "grok"
}

// A settings refresh may be in progress when the editor is mounted. Retain a saved
// provider ID even if the currently loaded list does not include it.
export function providerProfiles(settings) {
  const rows = settings?.profiles || settings?.providers || {}
  return Object.entries(rows).map(([id, row]) => ({
    id, name: row.name || knownNames[id] || id, kind: row.kind || id,
    model: row.model || "", configured: Boolean(row.configured), base_url: row.base_url || "",
    rewrite_prompt: row.rewrite_prompt || "", douyin_prompt: row.douyin_prompt || "",
    inbox_prompt: row.inbox_prompt || "",
  }))
}

export function selectedProfile(profiles, id) {
  return profiles.find(p => p.id === id) || {
    id, kind: id, name: knownNames[id] || "原供应商不可用", unavailable: true,
  }
}

export function changeTaskProvider(form, id) {
  if (!id || id === form.ai_rewrite_provider) return
  form.ai_rewrite_provider = id
  form.ai_rewrite_model = ""
}

export function autoUsesProvider(profile) {
  return profile?.kind !== "deepseek" || Boolean(profile.rewrite_prompt?.trim())
}

export function promptLabel(profile) {
  return autoUsesProvider(profile) ? "跟随供应商提示词" : "自动分析并匹配提示词"
}

export function isBuiltIn(id) {
  return id === "grok" || id === "deepseek"
}

export function providerDraft(row) {
  return {
    id: row?.id, kind: row?.kind || "openai", name: row?.name ?? "OpenAI",
    model: row?.model ?? "gpt-5.4-mini", base_url: row?.base_url || "", api_key: "",
    rewrite_prompt: row?.rewrite_prompt || "", douyin_prompt: row?.douyin_prompt || "",
    inbox_prompt: row?.inbox_prompt || "", make_default: false,
  }
}

export function profilePayload(draft, original) {
  const profile = draft.id ? { id: draft.id } : { kind: draft.kind }
  const fields = ["model", "rewrite_prompt", "douyin_prompt", "inbox_prompt"]
  if (!isBuiltIn(draft.id)) fields.push("name")
  if (draft.kind === "compatible") fields.push("base_url")
  for (const key of fields) {
    const value = draft[key].trim()
    if (!draft.id || value !== original?.[key]) profile[key] = value
  }
  if (draft.api_key.trim()) profile.api_key = draft.api_key.trim()
  if (draft.make_default) profile.make_default = true
  return { profile }
}

export function apiAddressError(value) {
  try {
    const url = new URL(value.trim())
    if (!/^https:\/\//i.test(value.trim()) || url.protocol !== "https:" || !url.hostname || url.username || url.password || /[?#\\\s]/.test(value.trim())) {
      return "请填入公开的 HTTPS 地址，不含账号、密码或查询参数"
    }
  } catch {
    return "请填写完整的 HTTPS 接口地址"
  }
  return ""
}

export function providerError(error) {
  if (error?.response?.status === 403) return "当前账号没有修改 AI 配置的权限，请联系管理员。"
  const detail = error?.response?.data?.detail
  if ([400, 409, 422].includes(error?.response?.status) && typeof detail === "string" && detail) return detail
  if (error?.response?.status === 422) return "请检查供应商名称、模型、地址和提示词长度。"
  return "未能确认是否保存成功，请刷新列表核对后再操作。"
}
