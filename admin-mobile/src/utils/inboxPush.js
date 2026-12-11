import { http } from "../api/client"

const base = import.meta.env.BASE_URL
let registration

export function pushUnavailable() {
  if (!isSecureContext) return "请通过 HTTPS 打开移动端以开启通知"
  const ios = /iPad|iPhone|iPod/.test(navigator.userAgent)
    || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1)
  if (ios && !navigator.standalone && !matchMedia("(display-mode: standalone)").matches) {
    return "请先添加到主屏幕，再从主屏幕打开并开启通知"
  }
  if (!("Notification" in window && "PushManager" in window && "serviceWorker" in navigator)) {
    return "此浏览器不支持私信通知"
  }
  return ""
}

export function readyWorker() {
  registration ??= navigator.serviceWorker.register(base + "inbox-sw.js", { scope: base })
    .then(() => navigator.serviceWorker.ready).catch(error => { registration = null; throw error })
  return registration
}

export async function localSubscription() {
  const worker = await readyWorker()
  return worker.pushManager.getSubscription()
}

export function pushStatus(account, endpoint) {
  return http.post(`/api/accounts/${account}/push/status`, { endpoint })
}

export function savePush(account, endpoint, keys) {
  return http.put(`/api/accounts/${account}/push`, { endpoint, keys })
}

export function markPushSeen(account, endpoint, peer, message) {
  return http.post(`/api/accounts/${account}/push/seen`, { endpoint, peer_id: peer, message_id: message })
}

export function subscribeBrowser(publicKey) {
  const raw = atob(publicKey.replace(/-/g, "+").replace(/_/g, "/").padEnd(Math.ceil(publicKey.length / 4) * 4, "="))
  return readyWorker().then(worker => worker.pushManager.subscribe({
    userVisibleOnly: true,
    applicationServerKey: Uint8Array.from(raw, c => c.charCodeAt(0)),
  }))
}

export async function disconnectPushDevice() {
  if (!("serviceWorker" in navigator)) return
  const worker = await navigator.serviceWorker.getRegistration(base)
  if (!worker) return
  const sub = await worker.pushManager?.getSubscription()
  if (sub) await sub.unsubscribe()
  for (const notice of await worker.getNotifications()) notice.close()
}
