export function planApi(http, base = "") {
  const path = base + "/api/plan-requests"
  return {
    list: () => http.get(path),
    apply: days => http.post(path, { days }),
    cancel: id => http.post(`${path}/${id}/cancel`),
  }
}

export const planStates = {
  pending: ["待审核", "warning"],
  approved: ["已通过", "success"],
  rejected: ["已拒绝", "danger"],
  cancelled: ["已撤回", "info"],
}

export function planTime(value) {
  if (!value) return "-"
  const date = new Date(value)
  if (!Number.isFinite(date.getTime())) return "-"
  const pad = n => String(n).padStart(2, "0")
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
}

export function extendedExpiry(expiry, days, now = Date.now()) {
  return new Date(Math.max(now, Date.parse(expiry) || 0) + days * 86400000)
}
