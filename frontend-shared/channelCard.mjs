export const channelLabels = {
  enabled: "频道正常", disabled: "频道已停用", pending: "频道待检测", error: "频道异常", unknown: "频道状态未知",
}

export const activityLabels = {
  enabled: "5 天内有更新", error: "超过 5 天未更新", unknown: "更新时间未知",
}

export function memberCountText(channel) {
  if (!channel?.can_view_member_count || channel.member_count == null || channel.member_count === "") {
    return "不可查看"
  }
  return Number(channel.member_count).toLocaleString("zh-CN")
}

function handle(value) {
  return value ? "@" + value.replace(/^@+/, "") : ""
}

export function botIdentifier(record) {
  return handle(record.username) || `系统 #${record.search_bot_id}`
}

export function submitterIdentifier(record) {
  if (record.telegram_user_id) return String(record.telegram_user_id)
  return handle(record.account_username) || (record.account_id ? `系统 #${record.account_id}` : "")
}

export function collectionSearchValues(channel) {
  return (channel.collected_bots || []).flatMap(record => [botIdentifier(record), submitterIdentifier(record)])
}
