import { searchAccounts } from "../../../frontend-shared/accountNotifications.mjs"
import { searchRows } from "../../../frontend-shared/search.mjs"
import { receptionLabels, supportReception } from "../../../frontend-shared/supportIdentity.mjs"

export const detailFilters = {
  accounts: {
    label: "自动回复",
    options: { greeting: "问候消息", away: "离线回复", off: "未开启" },
    matches: (row, value) => {
      if (value === "greeting") return row.greeting_enabled
      if (value === "away") return row.away_enabled
      return !row.greeting_enabled && !row.away_enabled
    },
  },
  bots: {
    label: "错误记录",
    options: { error: "有错误", clear: "无错误" },
    matches: (row, value) => Boolean(row.last_error?.trim()) === (value === "error"),
  },
  bindings: {
    label: "分发 Bot",
    matches: (row, value) => row.bot_id === value,
  },
  support: {
    label: "接收消息",
    options: receptionLabels,
    matches: (row, value) => supportReception(row) === value,
  },
}

export function filterAssets(kind, rows, { keyword, status, detail }, { bots = [], notifications } = {}) {
  const matches = kind === "accounts"
    ? searchAccounts(rows, keyword, notifications)
    : searchRows(rows, keyword, kind, row => {
      if (kind === "bots") return []
      const bot = bots.find(item => item.id === row.bot_id)
      return [bot?.name, bot?.username, row.bot_id ? "Bot #" + row.bot_id : ""]
    })
  if (!status && !detail) return matches
  return matches.filter(row => {
    const state = kind === "support" ? row.status : (row.enabled ? "enabled" : "disabled")
    return (!status || state === status) && (!detail || detailFilters[kind].matches(row, detail))
  })
}
