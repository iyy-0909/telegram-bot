import assert from "node:assert/strict"
import test from "node:test"
import { fileURLToPath } from "node:url"
import { createServer } from "vite"
import { createSSRApp } from "vue"
import { renderToString } from "vue/server-renderer"
import { createActionRunner } from "../../frontend-shared/requestActions.mjs"

const vite = await createServer({
  root: fileURLToPath(new URL("..", import.meta.url)),
  envFile: false,
  server: { middlewareMode: true, hmr: false, watch: null },
  optimizeDeps: { noDiscovery: true },
})
const { default: Explorer } = await vite.ssrLoadModule("/src/components/MobileChannelExplorer.vue")
  .finally(() => vite.close())

function deferred() {
  let resolve
  const promise = new Promise(done => { resolve = done })
  return { promise, resolve }
}

async function explorer(requestActions) {
  const events = []
  let view
  await renderToString(createSSRApp({
    setup() {
      view = Explorer.setup({ requestActions }, {
        emit: (...args) => events.push(args),
        expose() {},
      })
      return () => null
    },
  }))
  return { view, events }
}

test("频道查询等待详情请求，筛选输入仍走普通事件", async () => {
  const { promise, resolve } = deferred()
  const ids = []
  const { view, events } = await explorer({ open: id => { ids.push(id); return promise } })
  const button = createActionRunner()
  const query = () => view.openChannel({ id: 7 }, true)
  const result = button.run(query)
  button.run(query)
  assert.equal(button.pending, true)
  assert.deepEqual(ids, [7])
  assert.equal(view.taskScope.value, "running")
  view.emit("update:keyword", "示例")
  assert.deepEqual(events, [["update:keyword", "示例"]])
  resolve(true)
  assert.equal(await result, true)
  assert.equal(button.pending, false)
})

test("删除频道等待确认及刷新，取消或失败后可以重试", async () => {
  const confirmation = deferred()
  const refresh = deferred()
  const row = { id: 7 }
  let attempts = 0
  const { view } = await explorer({
    async delete(channel) {
      assert.equal(channel.id, row.id)
      attempts++
      if (attempts === 1) return false
      if (attempts === 2) throw new Error("offline")
      await confirmation.promise
      return refresh.promise
    },
  })
  const button = createActionRunner()
  const remove = () => view.emit("delete", row)
  assert.equal(await button.run(remove), false)
  await assert.rejects(button.run(remove), /offline/)
  const result = button.run(remove)
  assert.equal(button.pending, true)
  confirmation.resolve()
  await confirmation.promise
  button.run(remove)
  assert.equal(button.pending, true)
  assert.equal(attempts, 3)
  refresh.resolve()
  await result
  assert.equal(button.pending, false)
})
