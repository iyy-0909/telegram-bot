// Existing storage keys and deep links still point to their original task list.
const types = [
  { desktop: "single-clone", mobile: "singles", label: "单条克隆", hint: "按计划发送一个帖子或整组相册" },
  { desktop: "clone", mobile: "clones", label: "多条克隆", hint: "按消息范围批量同步历史内容" },
  { desktop: "rules", mobile: "listeners", label: "监听任务", hint: "持续同步源频道的新消息" },
  { desktop: "scheduled-tasks", mobile: "schedules", label: "定时任务", hint: "编写消息，定时或循环发送" },
]

export const desktopTaskKeys = types.map(type => type.desktop)

export function taskTabs(keys, mobile = false) {
  return types.map(item => ({ ...item, key: mobile ? item.mobile : item.desktop }))
    .filter(item => keys.includes(item.key))
}

export function scheduleRows(items, cloneOnly) {
  return items.filter(row => Boolean(row.clone) === cloneOnly)
}
