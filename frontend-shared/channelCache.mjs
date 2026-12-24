// A page cache belongs to one signed-in app instance. Never persist business data.
export function channelCache(now = Date.now) {
  const entries = new Map()
  let owner
  function read(scope, params, fetchPage) {
    if (scope !== owner) {
      entries.clear()
      owner = scope
    }
    const key = JSON.stringify(params)
    const existing = entries.get(key)
    if (existing && existing.until > now()) return existing.promise
    const entry = { until: Infinity }
    entry.promise = fetchPage(params).then(({ data }) => {
      entry.until = now() + 30000
      return data
    }).catch(error => {
      if (entries.get(key) === entry) entries.delete(key)
      throw error
    })
    entries.set(key, entry)
    if (entries.size > 16) entries.delete(entries.keys().next().value)
    return entry.promise
  }
  return { read, clear: () => entries.clear() }
}
