self.addEventListener("install", event => event.waitUntil(self.skipWaiting()))
self.addEventListener("activate", event => event.waitUntil(self.clients.claim()))

function chatUrl(account, peer) {
  if (![account, peer].every(n => Number.isSafeInteger(n) && n > 0)) return null
  const url = new URL(self.registration.scope)
  url.hash = `inbox/${account}/${peer}`
  return url.href
}

self.addEventListener("push", event => {
  if (!event.data) return
  const { account, peer, label } = event.data.json()
  const url = chatUrl(account, peer)
  if (!url) return
  event.waitUntil(self.registration.showNotification("新私信", {
    body: (label || "Telegram 账号") + " 收到一条新私信",
    tag: `inbox-${account}-${peer}`,
    icon: new URL("inbox-192.png", self.registration.scope).href,
    data: { account, peer },
  }))
})

self.addEventListener("notificationclick", event => {
  event.notification.close()
  const { account, peer } = event.notification.data || {}
  const url = chatUrl(account, peer)
  if (url) event.waitUntil((async () => {
    const windows = await self.clients.matchAll({ type: "window" })
    const target = windows.find(client => client.url === url)
    if (target) return target.focus()
    return self.clients.openWindow(url)
  })())
})
