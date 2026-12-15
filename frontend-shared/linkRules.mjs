export function linkFallback(value) {
  let config = value
  if (typeof value === "string") {
    try { config = JSON.parse(value) } catch { return "keep" }
  }
  const action = config?.unmatched_action ?? config?.missing_mapping
  if (action === "keep" || action === "delete") return action
  return config?.external_channel_link === "delete" ? "delete" : "keep"
}

export function postLinkConfig(action) {
  return { source_message_link: "target_link", unmatched_action: action === "delete" ? "delete" : "keep" }
}

export function linkSummary(value) {
  const fallback = linkFallback(value) === "delete" ? "删除链接及文字" : "保留原链接"
  return `源帖换成目标帖，未匹配时${fallback}`
}
