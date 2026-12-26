import assert from "node:assert/strict"
import test from "node:test"
import { taskAiValues, taskConfig, targetChannelOptions, validateTaskFields } from "../src/utils/taskEdit.mjs"
import { listenerChanges } from "../../frontend-shared/taskSetup.mjs"
import { ruleEntries, templateItems } from "../src/utils/templateItems.mjs"

test("reopening a mobile filter preserves group order without changing other rules", () => {
  const rows = [{ id: 8, parent_id: 7 }, { id: 5, parent_id: 1 }, { id: 3, parent_id: 1 }]
  assert.deepEqual(ruleEntries({ id: 1, type: "filter" }, rows).map(r => r.id), [3, 5])
  assert.deepEqual(ruleEntries({ id: 1, type: "link" }, rows).map(r => r.id), [5, 3])
})

const form = { source_channel: "@source", target_channels: '["@target"]', account_id: 1 }

test("clone settings preserve a disabled creation and allow explicit re-enabling without starting", () => {
  const draft = { ...form, enabled: false, status: "idle", single_delay: 2 }
  const create = taskConfig("clone", draft, {})
  assert.equal(create.enabled, false)
  assert.equal(create.status, "idle")
  const saved = { ...draft, id: 4 }
  assert.ok(!("enabled" in taskConfig("clone", { ...saved, name: "改名" }, saved)))
  const enable = taskConfig("clone", { ...saved, enabled: true }, saved)
  assert.equal(enable.enabled, true)
  assert.ok(!("status" in enable))
  assert.equal(taskConfig("clone", saved, { ...saved, enabled: true }).enabled, false)
})

test("mobile listener patches preserve a stop from another client and include explicit toggles", () => {
  const original = { ...form, id: 4, enabled: true, status: "running", edit_version: "before" }
  const payload = draft => taskConfig("listener", draft, original)
  const patch = changes => listenerChanges(payload(original), payload({ ...original, ...changes }))
  assert.deepEqual(patch({ name: "改名" }), { edit_version: "before", name: "改名" })
  assert.deepEqual(patch({ enabled: false }), { edit_version: "before", enabled: false, status: "stopped" })
})

test("mobile filters edit groups in place, retain disabled groups and support adding, deleting and clearing", () => {
  const draft = { type: "filter", items: [
    { id: 1, enabled: true, weight: 3, content: "原关键词" },
    { id: 2, name: "暂时停用", enabled: false, weight: 6, content: "不启用" },
  ] }
  draft.items[0].content = "新关键词\n第二个词"
  draft.items.push({ content: "新增" })
  const items = templateItems(draft)
  assert.deepEqual(items[0], { id: 1, name: "关键词组 1", enabled: true, weight: 3, content: "新关键词\n第二个词" })
  assert.deepEqual(items[1], draft.items[1])
  assert.equal(items[2].id, null)
  assert.equal(items[2].content, "新增")
  draft.items.splice(1, 2)
  assert.equal(templateItems(draft).length, 1)
  draft.items[0].content = "  \n "
  assert.deepEqual(templateItems(draft), [])
})

test("mobile clone checks source identity, rejects invalid limits and preserves explicit zero", () => {
  const clone = { ...form, single_delay: 2, clone_limit: 0 }
  assert.deepEqual(validateTaskFields("clone", clone, false, true), {})
  assert.equal(taskConfig("clone", clone, {}).clone_limit, 0)
  const edited = { ...clone, id: 3 }
  assert.ok(!("clone_limit" in taskConfig("clone", { ...edited, name: "仅改名" }, edited)))
  assert.equal(taskConfig("clone", { ...edited, clone_limit: 2 }, edited).clone_limit, 2)
  assert.ok(validateTaskFields("clone", { ...clone, clone_limit: -1 }, false, true).clone_limit)
  assert.ok(validateTaskFields("clone", { ...clone, start_message_url: "@other/3" }, false, true).start_message_url)
})

test("new tasks follow the default provider, existing tasks retain zero and legacy prompts", () => {
  const defaults = taskAiValues({}, "deepseek")
  assert.equal(defaults.ai_rewrite_provider, "deepseek")
  assert.equal(defaults.ai_prompt_mode, "auto")
  assert.equal(taskAiValues({}).ai_rewrite_provider, "grok")
  assert.equal(taskAiValues({ id: 1 }).ai_prompt_mode, "fixed")
  assert.equal(taskAiValues({ ai_prompt_mode: "fixed" }).ai_prompt_mode, "fixed")
  assert.equal(defaults.ai_rewrite_ratio, 70)
  const values = taskAiValues({
    ai_rewrite_provider: "grok", ai_rewrite_ratio: 0, ai_prompt_mode: "auto",
    ai_prompt_template_id: "5", ai_rewrite_prompt: "保留原文", ai_rewrite_failure_mode: "skip",
  }, "deepseek")
  assert.equal(values.ai_rewrite_ratio, 0)
  assert.equal(values.ai_prompt_mode, "auto")
  assert.equal(values.ai_rewrite_provider, "grok")
  assert.equal(values.ai_prompt_template_id, 5)
  assert.equal(values.ai_rewrite_failure_mode, "skip")
  assert.equal(taskConfig("listener", values, {}).ai_rewrite_prompt, "保留原文")
})

test("custom provider IDs survive new and edited listener and clone task submissions", () => {
  const defaults = taskAiValues({}, "p_2")
  assert.equal(defaults.ai_rewrite_provider, "p_2")
  const saved = {
    id: 9, ai_rewrite_provider: "p_1", ai_rewrite_model: "custom-model",
    ai_prompt_mode: "routed", ai_prompt_template_id: 3, ai_rewrite_ratio: 35,
  }
  for (const type of ["listener", "clone"]) {
    const values = taskAiValues(saved, "p_2")
    const submitted = taskConfig(type, { ...saved, ...values }, saved)
    for (const key of Object.keys(saved)) assert.equal(submitted[key], saved[key], key)
  }
})

test("AI inputs stay within the shared task limits", () => {
  const result = taskAiValues({ ai_prompt_template_id: -1, ai_rewrite_ratio: 101, ai_rewrite_max_chars: 0 })
  assert.equal(result.ai_prompt_template_id, null)
  assert.equal(result.ai_rewrite_ratio, 100)
  assert.equal(result.ai_rewrite_max_chars, 100)
  assert.equal(taskAiValues({ ai_rewrite_max_chars: 9999 }).ai_rewrite_max_chars, 4000)
  assert.equal(taskAiValues({ ai_rewrite_ratio: null }).ai_rewrite_ratio, 70)
})

test("editing a clone preserves worker progress, current state and unchanged delays", () => {
  const original = { id: 1, last_message_id: 42, enabled: true, status: "running", single_delay: 2 }
  const data = taskConfig("clone", { ...original, name: "改名" }, original)
  for (const key of ["last_message_id", "status", "enabled", "single_delay"]) assert.ok(!(key in data))
  assert.equal(original.last_message_id, 42)
  const changed = taskConfig("clone", { ...original, enabled: false, single_delay: 4 }, original)
  assert.equal(changed.enabled, false)
  assert.ok(!("status" in changed))
  assert.equal(changed.single_delay, 240)
  assert.equal(taskConfig("clone", { single_delay: 3 }, {}).single_delay, 180)
})

test("only explicit listener state changes include the new status", () => {
  const original = { id: 2, enabled: false, status: "stopped" }
  assert.ok(!("status" in taskConfig("listener", original, original)))
  const changed = taskConfig("listener", { ...original, enabled: true, status: "running" }, original)
  assert.equal(changed.status, "running")
  assert.equal(changed.enabled, true)
})

test("the channel picker keeps saved IDs, case and unlisted targets without adding disabled channels", () => {
  const options = targetChannelOptions([
    { username: "@store", chat_id: "-1001234", title: "门店" },
    { username: "@sale", status: "disabled" },
    { username: "@new", status: "disabled" },
  ], '["-1001234","@Sale","@manual"]')
  assert.deepEqual(options.map(item => item.value), ["-1001234", "@Sale", "@new", "@manual"])
  assert.match(options[0].title, /@store/)
  assert.equal(options[1].disabled, false)
  assert.equal(options[2].disabled, true)
  assert.match(options[3].title, /未加入/)
})

test("listener validation covers aliases, account requirements and paid fields", () => {
  const errors = validateTaskFields("listener", {
    ...form, target_channels: "https://t.me/SOURCE/123", account_id: null,
    ai_rewrite_enabled: true, ai_rewrite_max_chars: 4001, replace_words: "[]",
  }, true, true)
  assert.deepEqual(Object.keys(errors).sort(), ["account_id", "ai_rewrite_max_chars", "replace_words", "target_channels"])
  assert.deepEqual(validateTaskFields("listener", { ...form, replace_words: "bad", ai_rewrite_enabled: true }, true, false), {})
  assert.ok(validateTaskFields("listener", { ...form, replace_words: "bad" }, true, true).replace_words)
})

test("clone validation catches malformed or reversed message ranges, and permits open ranges", () => {
  const clone = { ...form, single_delay: 1, account_id: null, start_message_url: "https://t.me/c/2345/10?single" }
  const check = values => validateTaskFields("clone", { ...clone, ...values }, true, true)
  assert.deepEqual(check({}), {})
  assert.deepEqual(check({ end_message_url: "@source/10" }), {})
  assert.ok(check({ end_message_url: "@source/9" }).end_message_url)
  assert.ok(check({ start_message_url: "https://t.me/source" }).start_message_url)
  assert.ok(check({ single_delay: 0 }).single_delay)
  assert.ok(validateTaskFields("clone", clone, false, true).account_id)
})

test("draft rules require a match while delete-line and empty replacements are valid", () => {
  const check = (...rules) => validateTaskFields("listener", {
    ...form, replace_words: JSON.stringify({ version: 2, rules }),
  }, false, true)
  const remove = { type: "delete_line", match: "删除此行" }
  assert.deepEqual(check(remove, { type: "replace", match: "原词", value: "" }), {})
  assert.match(check(remove, { type: "replace", match: " " }).replace_words, /第 2 条/)
})

test("image filters save independently without changing the task state", () => {
  for (const kind of ["listener", "clone"]) {
    const initial = { id: 8, filter_qr_code: false, filter_chat_screenshot: true }
    const payload = taskConfig(kind, initial, initial)
    assert.equal(payload.filter_chat_screenshot, true)
    assert.equal(payload.filter_qr_code, false)
    const update = taskConfig(kind, { ...initial, filter_chat_screenshot: false, filter_qr_code: true }, initial)
    assert.equal(update.filter_chat_screenshot, false)
    assert.equal(update.filter_qr_code, true)
  }
})
