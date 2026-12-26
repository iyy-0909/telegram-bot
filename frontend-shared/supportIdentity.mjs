export function supportIdentityDraft(row) {
  const binding = row.bot_id || null
  return {
    bot_mode: binding ? "bound" : "independent",
    original_bot_id: row.id ? binding : null,
    bot_token: "",
    has_bot_token: !binding && Boolean(row.has_bot_token),
  }
}

export function supportIdentityError(form) {
  if (form.bot_mode === "bound") return form.bot_id ? "" : "请选择要复用的 Bot"
  if (!form.has_bot_token && !String(form.bot_token || "").trim()) return "请填写独立客服 Bot 的 Token"
  return ""
}

export function supportPayload(form) {
  const error = supportIdentityError(form)
  if (error) throw new Error(error)
  const { bot_mode, original_bot_id, bot_id, bot_token, has_bot_token, ...payload } = form
  const selected = bot_mode === "bound" ? bot_id : null
  const token = selected ? "" : String(bot_token || "").trim()
  // Do not replay a previous binding when the operator only edits the greeting.
  if (!form.id || selected !== original_bot_id || token) payload.bot_id = selected
  if (token) payload.bot_token = token
  return payload
}

export function supportSwitchNotice(form, payload) {
  if (!form.id || !("bot_id" in payload)) return ""
  if (payload.bot_id && form.has_bot_token) return "将移除原独立 Bot 的 Token，改为复用所选 Bot。确定切换吗？"
  if (payload.bot_token && form.has_bot_token) return "将替换原独立 Bot 的 Token。确定保存吗？"
  if (form.original_bot_id) return "将解除原 Bot 的绑定，后续客服消息将由新 Bot 处理。确定切换吗？"
  return ""
}

export function supportBotLabel(row) {
  if (row.bot_id) {
    const name = row.bot_username || row.bot_name || ""
    return "复用 " + name + " (#" + row.bot_id + ")" + (row.bot_available === false ? " · 不可用" : "")
  }
  return row.has_bot_token ? "独立 Bot" : "未配置"
}

// The switch records intent. Only an available identity can receive updates.
export const receptionLabels = {
  enabled: "已启用", stopped: "未启用", disabled: "已停用", blocked: "身份不可用", error: "接收异常",
}

export function supportReception(row) {
  if (row.status === "disabled") return "disabled"
  if (!row.polling_enabled) return "stopped"
  if (!row.bot_available) return "blocked"
  return row.status === "error" ? "error" : "enabled"
}
