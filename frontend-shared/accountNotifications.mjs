export function notificationFilters(saved) {
  return {
    private: "bots", group: "none", channel: "none",
    forwarded: false, via_bot: false, keywords: "",
    ...saved,
  }
}

export function filterKeywordError(value) {
  if (Array.from(value).length > 2000) return "过滤关键词合计不能超过 2000 个字符"
  if (value.split("\n").filter(line => line.trim()).length > 50) return "过滤关键词最多 50 行"
  return ""
}
