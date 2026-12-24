import assert from "node:assert/strict"
import test from "node:test"
import { taskAiValues, taskConfig, targetChannelOptions, validateTaskFields } from "../src/utils/taskEdit.mjs"

const form = { source_channel: "@source", target_channels: '["@target"]', account_id: 1 }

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
