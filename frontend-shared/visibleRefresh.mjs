// One read per active view. Completion, rather than the wall clock, starts the next delay.
export function createVisibleRefresh({ key, load, delay }) {
  let active = null
  let timer = null
  let stopped = false
  let deferred = false
  let idle = 0
  let failures = 0

  function clearTimer() {
    clearTimeout(timer)
    timer = null
  }

  function cancel() {
    clearTimer()
    active?.controller.abort()
    active = null
    deferred = false
    idle = failures = 0
  }

  function schedule() {
    clearTimer()
    if (stopped || !delay || typeof document === "undefined" || document.hidden || !key()) return
    timer = setTimeout(() => refresh({ silent: true }), delay(idle, failures))
  }

  function refresh({ silent = false, force = false } = {}) {
    if (stopped) return
    const target = key()
    if (!target) return cancel()
    if (active && !force && active.target === target) return active.promise
    if (active) cancel()
    clearTimer()
    if (typeof document !== "undefined" && document.hidden) {
      deferred = true
      return
    }
    deferred = false
    if (!silent) idle = failures = 0
    const request = { target, controller: new AbortController() }
    active = request
    request.promise = load({ silent, signal: request.controller.signal }).then(result => {
      if (active !== request) return
      idle = result === "unchanged" ? idle + 1 : 0
      failures = result === "failed" ? failures + 1 : 0
    }).finally(() => {
      if (active !== request) return
      active = null
      schedule()
    })
    return request.promise
  }

  function visibilityChanged() {
    if (document.hidden) clearTimer()
    else if (deferred || delay) refresh({ silent: !deferred })
  }

  function start() {
    stopped = false
    document.addEventListener("visibilitychange", visibilityChanged)
  }

  function stop() {
    stopped = true
    document.removeEventListener("visibilitychange", visibilityChanged)
    cancel()
  }

  return { refresh, start, stop, cancel }
}
