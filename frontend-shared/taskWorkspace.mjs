const types = [
  { desktop: "scheduled-tasks", mobile: "schedules", label: "定时任务", hint: "编写消息或上传视频，定时或循环发送" },
  { desktop: "clone", mobile: "clones", label: "多条克隆", hint: "按消息范围批量同步历史内容" },
  { desktop: "rules", mobile: "listeners", label: "监听任务", hint: "持续同步源频道的新消息" },
]

export const desktopTaskKeys = types.map(type => type.desktop)

// Normalize old links and saved selections before checking the current user's permissions.
export function normalizeTaskKey(key, mobile = false) {
  if (["single-clone", "singles", "scheduled-tasks", "schedules"].includes(key)) {
    return mobile ? "schedules" : "scheduled-tasks"
  }
  return key
}

export function taskTabs(keys, mobile = false) {
  const canClone = keys.includes(mobile ? "clones" : "clone")
  return types.map(item => ({
    ...item,
    key: mobile ? item.mobile : item.desktop,
    hint: item.desktop === "scheduled-tasks" && canClone
      ? "编写消息、上传视频或克隆其他频道的单条帖子"
      : item.hint,
  })).filter(item => keys.includes(item.key))
}
