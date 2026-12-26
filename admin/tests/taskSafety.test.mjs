import assert from "node:assert/strict"
import test from "node:test"
import { cloneRangeErrors, listenerChanges, listenerDraftChanges, reviewListenerEdit } from "../../frontend-shared/taskSetup.mjs"
import { requireDeletedItem, requireSavedItem } from "../../frontend-shared/formResult.mjs"
import {
  receptionLabels, supportIdentityDraft, supportPayload, supportBotLabel, supportReception, supportSwitchNotice,
} from "../../frontend-shared/supportIdentity.mjs"

test("clone ranges check channel identity and ordering, retaining public/numeric aliases for the server", () => {
  const check = (source, start, end) => cloneRangeErrors({
    source_channel: source, start_message_url: start, end_message_url: end,
  })
  assert.deepEqual(check("https://t.me/FIRST", "@first/2", "https://t.me/s/first/4?single"), {})
  assert.deepEqual(check("-100123", "t.me/c/123/2", "https://t.me/c/123/4"), {})
  assert.deepEqual(check("@first", "t.me/c/123/2", "telegram.me/first/4"), {})
  assert.deepEqual(check("@first", "", ""), {})
  assert.deepEqual(Object.keys(check("@first", "https://t.me/another/7", "@first/4")), ["start_message_url"])
  assert.ok(check("@first", "t.me/c/123/2", "t.me/c/456/4").end_message_url)
  assert.ok(check("-100123", "https://t.me/c/456/2", "").start_message_url)
  assert.ok(check("@first", "https://example.org/first/2", "").start_message_url)
  assert.ok(check("@first", "@first/3", "@first/2").end_message_url)
  for (const invalid of ["first/4", "-100123/3", "@first/3?comment=2", "t.me/first/2147483648"]) {
    assert.ok(check("@first", invalid, "").start_message_url)
  }
})

test("clone limit accepts explicit zero and positive integers only", () => {
  for (const clone_limit of [0, 1, 100]) assert.deepEqual(cloneRangeErrors({ clone_limit }), {})
  for (const clone_limit of [null, undefined, 1.5, -1, NaN, 2147483648]) assert.ok(cloneRangeErrors({ clone_limit }).clone_limit)
})

test("a version conflict keeps unsaved edits and reloads the actual listener state before a second save", async () => {
  const initial = { id: 7, edit_version: "before", enabled: true, name: "old", status: "running", target_channels: "A" }
  const latest = { ...initial, edit_version: "after", enabled: false, status: "stopped", target_channels: "B" }
  const local = listenerDraftChanges(initial, { ...initial, name: "new" })
  const row = await reviewListenerEdit(7, async () => true, async () => ({ data: [latest] }))
  const draft = { ...row, ...local }
  assert.equal(draft.enabled, false)
  assert.equal(draft.target_channels, "B")
  assert.deepEqual(listenerChanges(row, draft), { edit_version: "after", name: "new" })
  assert.deepEqual(listenerDraftChanges(initial, { ...initial, enabled: false }), {})
  assert.equal(await reviewListenerEdit(7, async () => { throw "cancel" }, assert.fail), null)
  await assert.rejects(reviewListenerEdit(7, async () => true, async () => ({ data: [] })), /已保留/)
})

test("listener changes carry the editor version and only user changes", () => {
  const original = { id: 8, name: "old", status: "running", enabled: true, edit_version: "v1",
    video_watermark: { type: "text" }, bot_id: 2 }
  assert.deepEqual(listenerChanges(original, { ...structuredClone(original), name: "new", edit_version: "v2" }),
    { name: "new", edit_version: "v1" })
  assert.deepEqual(listenerChanges(original, { ...original, enabled: false }),
    { enabled: false, status: "stopped", edit_version: "v1" })
  assert.deepEqual(listenerChanges(original, { ...original, bot_id: null }), { bot_id: null, edit_version: "v1" })
  assert.deepEqual(listenerChanges({ enabled: false }, { enabled: true }), { enabled: true, status: "running" })
})

test("switching support modes never serializes both identities or replays an unchanged binding", () => {
  const bound = { id: 3, bot_id: 7, has_bot_token: true }
  const form = { ...bound, ...supportIdentityDraft(bound) }
  assert.deepEqual(supportPayload(form), { id: 3 })
  form.bot_mode = "independent"
  assert.throws(() => supportPayload(form), /Token/)
  form.bot_token = "fake-new"
  assert.deepEqual(supportPayload(form), { id: 3, bot_id: null, bot_token: "fake-new" })
  assert.match(supportSwitchNotice(form, supportPayload(form)), /解除/)
  const independent = { id: 4, bot_id: null, has_bot_token: true }
  const second = { ...independent, ...supportIdentityDraft(independent) }
  assert.deepEqual(supportPayload(second), { id: 4 })
  second.bot_mode = "bound"
  assert.throws(() => supportPayload(second), /选择/)
  second.bot_id = 7
  second.bot_token = "hidden"
  assert.deepEqual(supportPayload(second), { id: 4, bot_id: 7 })
  assert.match(supportSwitchNotice(second, supportPayload(second)), /移除/)
  assert.match(supportBotLabel({ ...bound, bot_available: false }), /不可用/)
  assert.equal(supportBotLabel(independent), "独立 Bot")
})

test("support reception requires an active configuration and a usable identity", () => {
  const active = { polling_enabled: true, bot_available: true, status: "enabled" }
  assert.equal(supportReception(active), "enabled")
  assert.equal(supportReception({ ...active, polling_enabled: false }), "stopped")
  assert.equal(supportReception({ ...active, status: "disabled" }), "disabled")
  assert.equal(supportReception({ ...active, status: "error" }), "error")
  assert.equal(receptionLabels[supportReception({ ...active, bot_available: false })], "身份不可用")
})

test("only a confirmed write to the intended row counts as a save or deletion", () => {
  const failure = { data: { ok: false, message: "template rule not found" } }
  assert.throws(() => requireSavedItem(failure, 6, "模板规则"), /已不存在/)
  assert.throws(() => requireSavedItem({ data: { ok: false, id: 6 } }, 6, "模板规则"))
  assert.throws(() => requireSavedItem({ data: { id: 7 } }, 6, "模板规则"))
  assert.throws(() => requireSavedItem({ data: {} }, null, "模板规则"))
  assert.throws(() => requireDeletedItem(failure, "模板规则"))
  requireSavedItem({ data: { id: 6 } }, 6, "模板规则")
  requireSavedItem({ data: { id: 7 } }, null, "模板规则")
  requireDeletedItem({ data: { ok: true } }, "模板规则")
})
