import assert from 'node:assert/strict'
import test from 'node:test'
import { setImmediate } from 'node:timers/promises'
import { fileURLToPath } from 'node:url'
import { createServer } from 'vite'
import { effectScope, ref, nextTick } from 'vue'

const vite = await createServer({
  root: fileURLToPath(new URL('..', import.meta.url)),
  envFile: false,
  server: { middlewareMode: true, hmr: false, watch: null },
  optimizeDeps: { noDiscovery: true },
})
const { useChannelPages } = await vite.ssrLoadModule(
  '/@fs/' + fileURLToPath(new URL('../../frontend-shared/useChannelPages.mjs', import.meta.url))
).finally(() => vite.close())

function fixture(t, fetchPage, continuous = true) {
  const effects = effectScope()
  t.after(() => effects.stop())
  const view = ref('channels')
  const owner = ref('user:1')
  const problem = ref(false)
  const list = effects.run(() => useChannelPages({
    continuous,
    view: () => view.value,
    scope: () => owner.value,
    filters: () => ({ problem: problem.value }),
    describeError: err => err.message,
    fetchPage,
  }))
  return { ...list, view, owner, problem }
}

const batch = (page, start, total = 23) => ({
  data: { page, total, groups: [], items: Array.from({ length: Math.min(10, total - 10 * (page - 1)) }, (_, i) => ({ id: start + i })) },
})

test('触底合并并发请求，追加去重，详情返回保留列表，最后一批停止请求', async t => {
  const calls = []
  const list = fixture(t, async ({ page }) => {
    calls.push(page)
    return batch(page, [0, 1, 10, 20][page])
  })
  await setImmediate()
  assert.deepEqual(calls, [1])
  await Promise.all([list.loadMore(), list.loadMore()])
  assert.equal(list.rows.value.length, 19)
  list.view.value = null
  await nextTick()
  list.view.value = 'channels'
  await setImmediate()
  assert.equal(list.rows.value.length, 19)
  await list.loadMore()
  await list.loadMore()
  assert.equal(list.hasMore.value, false)
  assert.deepEqual(calls, [1, 2, 3])
  assert.equal(list.rows.value.length, 22)
})

test('追加失败保留已读行，可重试同一批，权限失效清空列表', async t => {
  let fail = true
  const list = fixture(t, async ({ page }) => {
    if (page === 2 && fail) throw new Error('离线')
    if (page === 3) throw Object.assign(new Error('无权限'), { response: { status: 403 } })
    return batch(page, (page - 1) * 10)
  })
  await setImmediate()
  await list.loadMore()
  assert.equal(list.error.value, '离线')
  assert.equal(list.rows.value.length, 10)
  fail = false
  await list.loadMore()
  assert.equal(list.rows.value.length, 20)
  assert.equal(list.error.value, '')
  await list.loadMore()
  assert.equal(list.rows.value.length, 0)
  assert.equal(list.hasMore.value, false)
})

test('筛选或换用户后拒绝追加旧请求，离开列表时刷新会使缓存失效', async t => {
  let resolve
  let start = 1
  const list = fixture(t, ({ page }) => page === 1
    ? Promise.resolve(batch(page, start))
    : new Promise(done => { resolve = done }))
  await setImmediate()
  for (const change of [() => { list.problem.value = true }, () => { list.owner.value = 'user:2' }]) {
    const pending = list.loadMore()
    start += 100
    change()
    await setImmediate()
    resolve(batch(2, 11))
    await pending
    assert.equal(list.rows.value.length, 10)
    assert.equal(list.rows.value[0].id, start)
  }
  list.view.value = null
  await nextTick()
  await list.refresh()
  start = 301
  list.view.value = 'channels'
  await setImmediate()
  assert.equal(list.rows.value[0].id, 301)
})

test('桌面端翻页替换数据，刷新保留当前页', async t => {
  const list = fixture(t, async ({ page }) => batch(page, page * 10), false)
  await setImmediate()
  await list.change(2, 10)
  await list.refresh()
  assert.equal(list.rows.value.length, 10)
  assert.equal(list.rows.value[0].id, 20)
  assert.equal(list.hasMore.value, false)
})
