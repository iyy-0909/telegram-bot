const statuses = {
  rewritten: { label: "改写完成", type: "success" },
  preserved: { label: "保留原文", type: "info" },
  fallback: { label: "回退原文", type: "warning" },
  skipped: { label: "已跳过", type: "info" },
  failed: { label: "改写失败", type: "danger" },
}

export function rewriteStatus(key) {
  return Object.hasOwn(statuses, key) ? statuses[key] : { label: "状态未知", type: "info" }
}

export function rewriteSource(record) {
  const names = { preview: "文案试写", clone: "多条克隆", listener: "监听任务", scheduled: "定时任务", task: "任务" }
  const origin = names[record.source_kind] || "任务"
  return record.task_name && record.task_name !== origin ? origin + " · " + record.task_name : origin
}

export function rewriteProvider(provider) {
  return provider === "deepseek" ? "DeepSeek" : provider === "grok" ? "Grok" : provider || "供应商未记录"
}

export function rewriteMode({ provider, mode, calls }) {
  if (provider === "grok" && mode === "auto") return "自动判断力度"
  if (mode === "auto" && (provider !== "deepseek" || (calls?.length && calls[0].stage !== "analysis"))) {
    return "跟随供应商提示词"
  }
  if (mode === "routed" || mode === "auto") return "分类模板"
  return mode === "fixed" ? "固定提示词" : "方式未记录"
}

export function promptRounds(calls) {
  let rewrites = 0
  return (calls || []).map(call => {
    const analysis = call.stage === "analysis"
    const title = analysis ? "分析提示词" : ++rewrites === 1 ? "改写提示词" : "重试提示词"
    return { ...call, title }
  })
}

const beijing = new Intl.DateTimeFormat("sv-SE", {
  timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit",
  hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
})
export function rewriteTime(timestamp) {
  const time = Date.parse(timestamp)
  return Number.isFinite(time) ? beijing.format(time) : "时间未记录"
}

export function historyError(err) {
  const status = err?.response?.status
  if (status === 401 || err?.isSessionCanceled) return "登录状态已变化，请重新登录。"
  if (status === 403) return "当前账号没有查看改写对比的权限。"
  if (status === 404) return "未找到这条记录，请返回列表刷新。"
  return "无法加载改写记录，请检查网络后重试。"
}
