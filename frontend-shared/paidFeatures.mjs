// 只用于套餐展示，不参与业务权限判定。
export const paidFeatures = [
  {
    key: "channels",
    title: "频道管理",
    headline: "多个频道，集中看权限和收录进度",
    detail: "按分组管理频道，批量检测分发 Bot 能否发帖，查看每个搜索机器人的收录状态。",
    example: "运营多个城市时，选中上海分组，就能分清哪些频道已收录、哪些还在审核。",
  },
  {
    key: "scheduled_tasks",
    title: "定时任务",
    headline: "支持单次、每天或按固定间隔发送",
    detail: "选择目标频道，按北京时间安排发送日期和时间。消息下方可以添加自定义链接按钮。",
    example: "例如每天 18:00 发布营业提醒，客户点击消息下方的「预约」即可打开预约页面。",
  },
  {
    key: "ai_settings",
    title: "AI 配置",
    headline: "同一份素材，改成适合频道的文案",
    detail: "为监听和克隆任务配置改写提示词，统一标题、语气和正文结构。需自备 AI 服务密钥。",
    example: "改写提示词示例：保留原文中的时间和地点，把活动介绍整理成三条要点。",
  },
  {
    key: "system_settings",
    title: "系统设置",
    headline: "过滤推广信息，统一每条消息的落款",
    detail: "在监听和克隆任务中复用关键词过滤、联系方式删除、链接处理和头尾模板。",
    example: "为多个任务选用同一份底部模板。更换联系方式时，更新一次模板即可用于后续分发。",
  },
  {
    key: "notifications",
    title: "消息通知",
    headline: "按账号接收 Telegram 消息提醒",
    detail: "在「账号管理」中选择 ntfy 或 Bark，设置通知标题和正文，测试成功后再启用。",
    example: "例如，只为接待客户的账号开启提醒，在通知标题中显示账号名称，方便区分消息来源。",
  },
]

export function paidPreviews(user) {
  if (user?.role !== "user" || user.plan_tier !== "free" || user.available !== true
    || user.access_state !== "active" || user.status !== "active" || !Array.isArray(user.feature_keys)) return []
  return paidFeatures.filter(feature => !user.feature_keys.includes(feature.key))
}
