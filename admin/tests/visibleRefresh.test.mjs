import test from "node:test"
import assert from "node:assert/strict"
import { createVisibleRefresh } from "../../frontend-shared/visibleRefresh.mjs"

function setup(t, opts) {
  const doc = new EventTarget()
  globalThis.document = doc
  t.mock.timers.enable({ apis: ["setTimeout"] })
  const sync = createVisibleRefresh({ key: () => "demo", ...opts })
  sync.start()
  t.after(() => {
    sync.stop()
    delete globalThis.document
  })
  function hide(hidden) {
    doc.hidden = hidden
    doc.dispatchEvent(new Event("visibilitychange"))
  }
  return { sync, hide }
}

const settled = () => new Promise(resolve => setImmediate(resolve))

test("隐藏页不轮询，切回后只补一次，卸载释放定时器和监听", async t => {
  const calls = []
  const { sync, hide } = setup(t, {
    load: async ({ silent }) => { calls.push(silent) },
    delay: () => 2500,
  })
  await sync.refresh()
  hide(true)
  t.mock.timers.tick(60000)
  assert.deepEqual(calls, [false])
  hide(false)
  hide(false)
  await settled()
  assert.deepEqual(calls, [false, true])
  t.mock.timers.tick(2500)
  assert.equal(calls.length, 3)
  sync.stop()
  await sync.refresh({ force: true })
  hide(true)
  hide(false)
  t.mock.timers.tick(60000)
  assert.equal(calls.length, 3)
})

test("慢请求与手动刷新合并，切换查询时取消旧请求，旧响应不会恢复旧轮询", async t => {
  let view = "list"
  const calls = []
  const { sync, hide } = setup(t, {
    key: () => view,
    load: ({ signal }) => new Promise(done => calls.push({ signal, done })),
    delay: () => 1000,
  })
  const first = sync.refresh()
  t.mock.timers.tick(60000)
  hide(true)
  hide(false)
  assert.equal(sync.refresh(), first)
  assert.equal(calls.length, 1)
  view = "detail"
  const second = sync.refresh()
  assert.equal(calls[0].signal.aborted, true)
  calls[0].done()
  await first
  t.mock.timers.tick(60000)
  assert.equal(calls.length, 2)
  calls[1].done()
  await second
  t.mock.timers.tick(1000)
  assert.equal(calls.length, 3)
  const refreshed = sync.refresh({ force: true })
  assert.equal(calls[2].signal.aborted, true)
  calls[3].done()
  await refreshed
})

test("空闲和异常分别退避，内容变化或主动刷新恢复初始频率", async t => {
  const delays = []
  const { sync } = setup(t, {
    load: async () => ["unchanged", "unchanged", "failed", "failed", "changed"][delays.length],
    delay: (idle, failures) => { delays.push([idle, failures]); return 5000 },
  })
  for (let n = 0; n < 5; n++) await sync.refresh({ silent: true })
  assert.deepEqual(delays, [[1, 0], [2, 0], [0, 1], [0, 2], [0, 0]])
})

test("没有自动刷新的页面在后台加载时只在前台补一次", async t => {
  const calls = []
  const { sync, hide } = setup(t, { load: async opts => { calls.push(opts.silent) } })
  hide(true)
  await sync.refresh()
  assert.equal(calls.length, 0)
  hide(false)
  await settled()
  hide(true)
  hide(false)
  t.mock.timers.tick(60000)
  assert.deepEqual(calls, [false])
})
