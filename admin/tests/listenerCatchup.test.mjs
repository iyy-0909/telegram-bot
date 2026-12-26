import assert from "node:assert/strict"
import test from "node:test"
import { createCatchup, scanProgress, selectedCatchupItems } from "../../frontend-shared/listenerCatchup.mjs"

const firstPage = {
  ok: true, catchup_count: 0, has_more: true, scan_cursor: "", next_cursor: "after-500",
  scanned_from: 1, scanned_through: 500, scan_count: 500, message: "未检测到需要补齐的内容",
}
const secondPage = {
  ok: true, catchup_count: 2, plan_id: "second", scan_cursor: "after-500", has_more: false,
  scanned_from: 501, scanned_through: 502, scan_count: 2,
  items: [{ source_message_id: 501, targets: ["B"] }, { source_message_id: 502, targets: ["A", "B"] }],
}

function dialog(pages, submissions = []) {
  const state = {}
  const checks = []
  const queued = []
  const notices = []
  const confirmations = []
  const actions = createCatchup(state, {
    check: async (...args) => {
      checks.push(args)
      return { data: await pages.shift() }
    },
    enqueue: async (...args) => {
      queued.push(args)
      return { data: await submissions.shift() }
    },
    confirmNext: async () => confirmations.shift(),
    notify: (...args) => notices.push(args),
  })
  return { ...actions, state, checks, queued, notices, confirmations }
}

test("an empty 500-item page can advance, retry the same cursor and queue only the selected next-page gap", async () => {
  const view = dialog([firstPage, { ok: false, message: "检查失败" }, secondPage], [{ ok: true }])
  await view.open(3)
  assert.deepEqual(view.notices, [])
  assert.equal(view.state.visible, true)
  assert.match(scanProgress(view.state.plan), /500 条源消息.*#1 至 #500.*还有消息待检查/)
  await view.submit(() => true)
  assert.deepEqual(view.queued, [])
  await view.next()
  assert.equal(view.state.error, "检查失败")
  assert.equal(view.state.plan.next_cursor, "after-500")
  await view.next()
  assert.equal(view.state.error, "")
  assert.deepEqual(view.checks, [[3], [3, "after-500"], [3, "after-500"]])
  assert.deepEqual(selectedCatchupItems(view.state.plan, 1), [secondPage.items[0]])
  assert.deepEqual(selectedCatchupItems({ ...view.state.plan, selection_order: "latest" }, 1), [secondPage.items[1]])
  view.state.form.limit = 1
  view.state.form.interval_seconds = 7
  await Promise.all([view.submit(() => true), view.submit(() => true)])
  assert.deepEqual(view.queued, [[3, {
    background: true, plan_id: "second", scan_cursor: "after-500", limit: 1, interval_seconds: 7,
  }]])
  assert.equal(view.state.visible, false)
  assert.equal(view.notices[0][0], "success")
})

test("a nonempty page requires explicit confirmation to skip, and a failed continuation preserves selection", async () => {
  const page = { ...secondPage, scan_cursor: "", has_more: true, next_cursor: "next" }
  const view = dialog([page, { ok: false, message: "游标过期，请重新检查" }, { ok: true, catchup_count: 0 }])
  view.confirmations.push(false, true, true)
  await view.open(7)
  view.state.form.limit = 1
  await view.next()
  assert.equal(view.checks.length, 1)
  await view.next()
  assert.match(view.state.error, /游标过期/)
  assert.equal(view.state.form.limit, 1)
  assert.equal(view.state.plan.plan_id, "second")
  await view.next()
  assert.equal(view.state.plan.catchup_count, 0)
  assert.equal(view.state.visible, true)
  assert.deepEqual(view.queued, [])
  assert.deepEqual(view.notices, [])
})

test("plan changes require reconfirmation, including a newly empty page with more to scan", async () => {
  const view = dialog([firstPage, secondPage], [
    { ok: false, message: "计划变化", plan: { ...secondPage, catchup_count: 1, plan_id: "updated" } },
    { ok: false, message: "当前已无待补内容", plan: { ...firstPage, scan_cursor: "after-500", next_cursor: "after-1000" } },
  ])
  await view.open(7)
  await view.next()
  await view.submit(() => false)
  assert.equal(view.queued.length, 0)
  await view.submit(() => true)
  assert.equal(view.queued.length, 1)
  assert.equal(view.state.error, "计划变化")
  assert.equal(view.state.form.limit, 1)
  await view.submit(() => true)
  assert.equal(view.queued[1][1].plan_id, "updated")
  assert.equal(view.state.plan.next_cursor, "after-1000")
  assert.match(view.state.error, /请继续检查/)
  assert.equal(view.state.visible, true)
})

test("closing during a continuation cannot overwrite a new task or clear its progress", async () => {
  let late, current
  const view = dialog([
    firstPage, new Promise(resolve => { late = resolve }), new Promise(resolve => { current = resolve }),
  ])
  await view.open(3)
  const pending = view.next()
  view.reset()
  const reopened = view.open(7)
  late(secondPage)
  await pending
  assert.equal(view.state.checkingId, 7)
  assert.equal(view.state.visible, false)
  current({ ok: true, catchup_count: 0, has_more: false })
  await reopened
  assert.equal(view.state.checkingId, null)
  assert.equal(view.notices.length, 1)
  assert.equal(view.notices[0][0], "success")
})
