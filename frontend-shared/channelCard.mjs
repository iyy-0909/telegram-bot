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
  const username = String(value || "").trim().replace(/^(?:https?:\/\/)?(?:t\.me|telegram\.me)\//i, "")
    .replace(/^@+/, "").replace(/\/$/, "")
  return /^[a-z][a-z0-9_]*$/i.test(username) ? "@" + username : ""
}

export function botIdentifier(record) {
  return handle(record.username) || `系统 #${record.search_bot_id}`
}

export function submitterIdentifier(record) {
  return handle(record.account_username) || handle(record.manual_account_id) || handle(record.telegram_user_id)
}

export function missingSubmitterLabel(record) {
  return record.account_id || record.telegram_user_id || record.manual_account_id ? "暂无用户名" : "未登记"
}

export function collectionSearchValues(channel) {
  return (channel.collected_bots || []).flatMap(record => [
    botIdentifier(record), submitterIdentifier(record), record.telegram_user_id, record.manual_account_id,
  ])
}

export function channelsForTab(channels, disabled) {
  return channels.filter(channel => (channel.status === "disabled") === disabled)
}

export function runningChannelTasks(overview) {
  return (overview?.tasks || []).filter(task => task.is_running === true)
}

export function taskRoleText(task) {
  return task.roles.map(role => role === "source" ? "源频道" : "目标频道").join(" / ")
}
