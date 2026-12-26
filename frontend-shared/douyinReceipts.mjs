// The tab remembers only an opaque confirmation number. The authenticated
// server supplies both its user scope and all human-readable information.
export function receiptTracker(scope, storage, random = globalThis.crypto) {
  if (!/^[a-f0-9]{64}$/.test(scope)) throw new Error("发送身份未确认，请刷新回执后重试")
  const key = "douyin:confirmation:" + scope
  function pending() {
    try {
      const value = (storage || globalThis.sessionStorage).getItem(key)
      return /^[a-f0-9]{32}$/.test(value) ? value : ""
    } catch {
      return ""
    }
  }
  function begin() {
    if (pending()) throw new Error("上次发送尚未核对，请先查询发送回执")
    try {
      const id = Array.from(random.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, "0")).join("")
      const tab = storage || globalThis.sessionStorage
      tab.setItem(key, id)
      if (pending() !== id) throw new Error()
      return id
    } catch {
      throw new Error("浏览器无法保存确认编号，请允许会话存储后重试")
    }
  }
  function clear(id) {
    if (!id || pending() !== id) return
    try {
      const tab = storage || globalThis.sessionStorage
      tab.removeItem(key)
    } catch {
      // The next attempt still checks this claim before sending.
    }
  }
  return { scope, pending, begin, clear }
}

export function pendingResult(status) {
  return status !== "sent" && status !== "rejected"
}

export async function readReceipts(api, storage) {
  const { data } = await api.douyinReceipts()
  const tracker = receiptTracker(data.request_scope, storage)
  const items = [...data.items]
  const id = tracker.pending()
  if (id) {
    // The upload may still be in transit or already outside the recent list.
    // Query the original ID without re-posting the caption or video.
    const found = items.findIndex(row => row.request_id === id)
    const row = found < 0 ? { request_id: id, target_summary: "本页上次发送" } : items.splice(found, 1)[0]
    const { data: result } = await api.douyinReceipt(id)
    items.unshift({ ...row, ...result })
  }
  return { tracker, items, recovered: id, next: data.next_cursor || "" }
}
