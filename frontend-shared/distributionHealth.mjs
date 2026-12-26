const workerLabels = {
  healthy: "正常", starting: "启动中", stale: "心跳超时", stopped: "已停止", error: "异常",
}

function duration(seconds) {
  if (!Number.isFinite(seconds)) return "未知"
  if (seconds < 60) return Math.floor(seconds) + " 秒"
  if (seconds < 3600) return Math.floor(seconds / 60) + " 分钟"
  return Math.floor(seconds / 3600) + " 小时 " + Math.floor(seconds % 3600 / 60) + " 分钟"
}

function worker(item) {
  return (workerLabels[item.state] || "状态未知") + (item.heartbeat_age_seconds == null
    ? "" : " · 上次心跳 " + duration(item.heartbeat_age_seconds) + "前")
}

// Absent sections are outside the viewer's scope. Never fill them in as zero.
export function healthSummary(data) {
  if (!["ok", "starting", "degraded"].includes(data?.status) || !Array.isArray(data.issues)) {
    throw new Error("分发状态暂不可用")
  }
  const { queue, receipts, listeners } = data.tenant || {}
  const { send_worker, scheduler, disk } = data.system || {}
  const details = []
  const brief = []
  if (queue) {
    brief.push("等待 " + queue.waiting)
    const oldest = queue.waiting ? "，最长已等 " + duration(queue.oldest_wait_seconds) : ""
    details.push(["发送队列", "发送中 " + queue.sending + "，等待 " + queue.waiting + oldest])
  }
  if (receipts) {
    brief.push("未决 " + receipts.pending)
    details.push(["发送回执", "未决 " + receipts.pending + "，其中待核对 " + receipts.unknown])
  }
  if (listeners) {
    const extra = listeners.unexpected ? "，额外注册 " + listeners.unexpected : ""
    details.push(["监听注册", "应注册 " + listeners.expected + "，已注册 " + listeners.registered + "，缺少 " + listeners.missing + extra])
  }
  if (send_worker) details.push(["历史补发队列", worker(send_worker)])
  if (scheduler) details.push(["定时调度", worker(scheduler)])
  if (disk) {
    const available = Number.isFinite(disk.free_bytes) ? (disk.free_bytes / 1024 ** 3).toFixed(2) + " GiB" : ""
    const percent = Number.isFinite(disk.free_percent) ? disk.free_percent.toFixed(1) + "%" : ""
    details.push(["磁盘可用", [available, percent].filter(Boolean).join(" · ") || "暂不可用"])
  }
  const issues = data.issues.map(item => item.message).filter(Boolean)
  if (!details.length && !issues.length) return null
  const checkedAt = Date.parse(data.checked_at)
  if (Number.isFinite(checkedAt)) {
    const time = new Date(checkedAt).toLocaleString("sv-SE", { timeZone: "Asia/Shanghai", hourCycle: "h23" })
    details.push(["检查时间", time + "（北京时间）"])
  }
  const labels = { ok: "分发正常", starting: "分发服务启动中", degraded: "分发有异常" }
  return { status: data.status, title: labels[data.status], brief: brief.join(" · "), details, issues }
}
