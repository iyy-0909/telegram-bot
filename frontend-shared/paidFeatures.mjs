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
]

export function paidPreviews(user) {
  if (user?.role !== "user" || user.plan_tier !== "free" || user.available !== true
    || user.access_state !== "active" || user.status !== "active" || !Array.isArray(user.feature_keys)) return []
  return paidFeatures.filter(feature => !user.feature_keys.includes(feature.key))
}
