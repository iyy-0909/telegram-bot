import assert from "node:assert/strict"
import test from "node:test"
import {
  apiAddressError, autoUsesProvider, changeTaskProvider, isBuiltIn, profilePayload, providerDraft,
  providerError, providerId, providerProfiles, selectedProfile,
} from "../../frontend-shared/aiProviders.mjs"
import { promptUsageLabel } from "../../frontend-shared/aiContentTypes.mjs"
import { cloneDraft } from "../../frontend-shared/scheduledTasks.mjs"

const settings = {
  default_provider: "p_2",
  profiles: {
    grok: { kind: "grok", name: "Grok", model: "grok-4.3", configured: true },
    deepseek: { kind: "deepseek", name: "DeepSeek", model: "deepseek-v4-flash", configured: false },
    p_1: { kind: "openai", name: "公告", model: "one", configured: true, rewrite_prompt: "公告风格" },
    p_2: { kind: "openai", name: "日常", model: "one", configured: true, rewrite_prompt: "朋友间聊天" },
    p_3: { kind: "compatible", name: "运营", model: "two", configured: true,
      base_url: "https://api.example.com/v1", api_key: "should-never-return" },
  },
}
const rows = providerProfiles(settings)

test("profiles are selected by stable ID and never merge two instances of a model", () => {
  assert.deepEqual(rows.map(row => row.id), ["grok", "deepseek", "p_1", "p_2", "p_3"])
  assert.equal(selectedProfile(rows, "p_1").rewrite_prompt, "公告风格")
  assert.equal(selectedProfile(rows, "p_2").rewrite_prompt, "朋友间聊天")
  assert.equal(selectedProfile(rows, "p_3").api_key, undefined)
  const unavailable = selectedProfile(rows, "retired")
  assert.equal(unavailable.unavailable, true)
  assert.equal(unavailable.id, "retired")
  assert.equal(providerId("custom", "grok"), "custom")
  assert.equal(providerId("", settings.default_provider), "p_2")
  assert.equal(providerProfiles({ providers: { deepseek: { configured: true } } })[0].name, "DeepSeek")
  assert.deepEqual(rows.filter(item => isBuiltIn(item.id)).map(item => item.id), ["grok", "deepseek"])
})

test("only legacy DeepSeek auto mode uses the ratio until a dedicated prompt is saved", () => {
  assert.deepEqual(rows.map(autoUsesProvider), [true, false, true, true, true])
  assert.equal(autoUsesProvider({ kind: "deepseek", rewrite_prompt: "   " }), false)
  assert.equal(autoUsesProvider({ kind: "deepseek", rewrite_prompt: "按频道口吻写" }), true)
})

test("new OpenAI instances carry independent prompts without an overridable official endpoint", () => {
  const draft = providerDraft()
  assert.equal(draft.kind, "openai")
  assert.equal(draft.model, "gpt-5.4-mini")
  Object.assign(draft, {
    name: " 运营 ", api_key: " test-key ", base_url: "https://unused.example.com/v1",
    rewrite_prompt: " 频道 ", douyin_prompt: " 配文 ", inbox_prompt: " 私信 ", make_default: true,
  })
  assert.deepEqual(profilePayload(draft), {
    profile: {
      kind: "openai", name: "运营", model: "gpt-5.4-mini", api_key: "test-key",
      rewrite_prompt: "频道", douyin_prompt: "配文", inbox_prompt: "私信", make_default: true,
    },
  })
})

test("editing sends only explicit changes and can clear a prompt without sending the old API key", () => {
  const original = selectedProfile(rows, "p_2")
  const draft = providerDraft(original)
  assert.equal(draft.api_key, "")
  draft.rewrite_prompt = "   "
  draft.douyin_prompt = "写成频道分享"
  assert.deepEqual(profilePayload(draft, original), {
    profile: { id: "p_2", rewrite_prompt: "", douyin_prompt: "写成频道分享" },
  })
  const builtin = providerDraft(rows[0])
  builtin.name = "此名称不可改"
  builtin.model = "new-model"
  assert.deepEqual(profilePayload(builtin, rows[0]), { profile: { id: "grok", model: "new-model" } })
})

test("compatible endpoints accept a base URL or a full chat endpoint without credentials", () => {
  for (const value of ["https://api.example.com/v1", "https://api.example.com/v1/chat/completions"]) {
    assert.equal(apiAddressError(value), "")
  }
  for (const value of ["", "http://api.example.com", "https:x", "https://u:p@api.example.com",
    "https://api.example.com?a=1", "https://api.example.com/#secret", "https://api.example.com/a b"]) {
    assert.ok(apiAddressError(value), value)
  }
  const original = selectedProfile(rows, "p_3")
  const draft = providerDraft(original)
  draft.base_url = "https://new.example.com/v1"
  draft.api_key = "new-service-token"
  assert.deepEqual(profilePayload(draft, original), {
    profile: { id: "p_3", base_url: "https://new.example.com/v1", api_key: "new-service-token" },
  })
})

test("switching a task to another provider clears only its model override", () => {
  const form = { ai_rewrite_provider: "p_2", ai_rewrite_model: "custom", ai_prompt_mode: "fixed", ai_prompt_template_id: 2 }
  changeTaskProvider(form, "p_2")
  assert.equal(form.ai_rewrite_model, "custom")
  changeTaskProvider(form, "p_3")
  assert.deepEqual(form, { ai_rewrite_provider: "p_3", ai_rewrite_model: "", ai_prompt_mode: "fixed", ai_prompt_template_id: 2 })
})

test("scheduled clones use the current default on create and preserve a saved provider on edit", () => {
  const draft = cloneDraft(null, [], settings.default_provider)
  assert.equal(draft.clone.ai_rewrite_provider, "p_2")
  assert.equal(draft.clone.ai_prompt_mode, "auto")
  draft.clone.ai_rewrite_provider = "p_1"
  draft.clone.ai_rewrite_model = "overridden"
  draft.clone.ai_prompt_mode = "routed"
  const reopened = cloneDraft(draft, [], "p_3").clone
  assert.equal(reopened.ai_rewrite_provider, "p_1")
  assert.equal(reopened.ai_rewrite_model, "overridden")
  assert.equal(reopened.ai_prompt_mode, "routed")
})

test("provider errors show actionable server text without exposing raw request or validation inputs", () => {
  assert.match(providerError({ response: { status: 403 } }), /权限/)
  assert.equal(providerError({ response: { status: 409, data: { detail: "该供应商仍有任务绑定" } } }), "该供应商仍有任务绑定")
  assert.doesNotMatch(providerError({ response: { status: 422, data: { detail: [{ input: "test-key" }] } } }), /test-key/)
  assert.doesNotMatch(providerError(new Error("test-key")), /test-key/)
  assert.doesNotMatch(providerError({ response: { status: 503, data: { detail: "test-key" } } }), /test-key/)
})

test("scheduled prompt references are a subset of the usage total", () => {
  assert.equal(promptUsageLabel({ usage_count: 10, scheduled_task_count: 3 }), "10 个（含定时 3 个）")
  assert.equal(promptUsageLabel({ usage_count: 1 }), "1 个")
})
