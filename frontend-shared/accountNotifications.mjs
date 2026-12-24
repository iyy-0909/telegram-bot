import { searchRows } from "./search.mjs"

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

function display(item) {
  const active = item.account_enabled && item.enabled && item.configured
  const bark = item.provider === "bark"
  const date = item.last_test_at ? new Date(item.last_test_at + "Z") : null
  return {
    ...item,
    active,
    templateLabel: item.title_template || item.body_template ? "自定义内容" : "默认内容",
    canTest: item.account_enabled && item.configured,
    username: item.account_username ? "@" + item.account_username.replace(/^@/, "") : "无用户名",
    channel: bark ? "Bark" : "ntfy",
    state: !item.account_enabled ? "账号已禁用" : active ? "已启用" : item.configured ? "已关闭" : "未配置",
    destination: (bark ? item.bark_key_hint : item.ntfy_url) || "未配置",
    testLabel: date ? (item.last_test_status === "success" ? "成功 · " : "失败 · ") +
      date.toLocaleString("sv-SE", { hour12: false }) : "尚未测试",
  }
}

// Keep notification fields out of account edits, and never join by list position.
export function indexNotifications(accounts, settings) {
  const byId = new Map(settings.map(item => [item.account_id, item]))
  const rows = new Map()
  for (const account of accounts) {
    const item = byId.get(account.id)
    if (item) rows.set(account.id, display({
      ...item,
      account_enabled: account.enabled && item.account_enabled,
    }))
  }
  return rows
}

export function searchAccounts(accounts, keyword, notifications) {
  return searchRows(accounts, keyword, "accounts", account => {
    const row = notifications?.get(account.id)
    return [
      account.is_default ? "全局默认" : "",
      row?.configured ? row.channel : "", row?.destination, row?.state, row?.templateLabel,
      row?.last_test_status, row?.last_test_message, row?.testLabel,
    ]
  })
}
