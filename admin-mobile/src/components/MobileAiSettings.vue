<template>
  <div class="ai-settings">
    <DouyinCopy :api="aiPromptsApi" />
    <el-segmented v-model="tab" block aria-label="AI 改写设置" :options="sections" />

    <MobileAiPromptLibrary v-show="tab === 'prompts'" :refreshing="saving" />
    <section v-show="tab === 'rules'" class="panel">
      <AiCommonRulesEditor :api="aiPromptsApi" :refreshing="saving" :session="session" />
    </section>
    <AiRewritePreview v-show="tab === 'preview'" reveal-result :default-provider="settings.default_provider"
      :preview="aiPromptsApi.previewAiRewrite" />
    <section v-show="tab === 'providers'" class="panel" :aria-busy="saving">
      <el-skeleton v-if="saving && !ready" :rows="5" animated />
      <el-alert v-else-if="!ready" title="模型配置未加载，请点击页面顶部刷新。" type="error" :closable="false" />
      <el-form v-else label-position="top" :disabled="saving" @submit.prevent="save">
        <el-form-item label="默认 AI">
          <el-select v-model="form.default_provider" aria-label="默认 AI">
            <el-option v-for="item in providers" :key="item.key" :label="item.title" :value="item.key" />
          </el-select>
        </el-form-item>
        <p>密钥不会回显。留空保存会保留已配置的密钥。</p>
        <section v-for="item in providers" :key="item.key" class="provider">
          <div class="provider-head">
            <strong>{{ item.title }}</strong>
            <el-tag :type="configured(item.key) ? 'success' : 'info'">{{ configured(item.key) ? "已配置" : "未配置" }}</el-tag>
            <el-popconfirm width="240" title="确定清除已保存的密钥？相关任务将无法调用该模型。" @confirm="clearKey(item.key)">
              <template #reference>
                <request-button text type="danger" :disabled="saving || !configured(item.key)">清除密钥</request-button>
              </template>
            </el-popconfirm>
          </div>
          <el-form-item label="API Key">
            <el-input v-model="form[item.key + '_api_key']" type="password" show-password autocomplete="new-password"
              :aria-label="item.title + ' API Key'" :placeholder="configured(item.key) ? '留空保留当前密钥' : '输入 ' + item.title + ' API Key'" />
          </el-form-item>
          <el-form-item label="默认模型">
            <el-input v-model="form[item.key + '_model']" :placeholder="item.model" :aria-label="item.title + ' 默认模型'" />
          </el-form-item>
        </section>
        <request-button native-type="submit" class="save" type="primary" :loading="saving">保存 AI 配置</request-button>
      </el-form>
    </section>
  </div>
</template>

<script setup>
import { computed, reactive, ref, watch } from "vue"
import { useRequestEmit } from "../../../frontend-shared/requestActions.mjs"
import AiCommonRulesEditor from "../../../frontend-shared/AiCommonRulesEditor.vue"
import DouyinCopy from "../../../frontend-shared/DouyinCopy.vue"
import AiRewritePreview from "../../../frontend-shared/AiRewritePreview.vue"
import MobileAiPromptLibrary from "./MobileAiPromptLibrary.vue"
import { aiPromptsApi } from "../api"
import { getSessionGeneration, isCurrentSession, isCanceledRequest } from "../api/client"

const props = defineProps({
  requestActions: { type: Object, default: () => ({}) },
  settings: { type: Object, required: true },
  saving: Boolean,
})
const rawEmit = defineEmits(["submit"])
const emit = useRequestEmit(rawEmit, props)
const session = {
  getAuthGeneration: getSessionGeneration,
  isAuthGenerationCurrent: isCurrentSession,
  isCanceledAuthRequest: isCanceledRequest,
}
const sections = [
  { label: "提示词库", value: "prompts" },
  { label: "通用规则", value: "rules" },
  { label: "文案试写", value: "preview" },
  { label: "模型", value: "providers" },
]
const tab = ref("prompts")
const providers = [
  { key: "grok", title: "Grok（xAI）", model: "grok-4.3" },
  { key: "deepseek", title: "DeepSeek", model: "deepseek-v4-flash" },
]
const form = reactive({})
const ready = computed(() => providers.some(item => props.settings.providers?.[item.key]))
const configured = key => !!props.settings.providers?.[key]?.configured
watch(() => props.settings, settings => {
  form.default_provider = settings.default_provider === "deepseek" ? "deepseek" : "grok"
  for (const { key, model } of providers) {
    form[key + "_api_key"] = ""
    form[key + "_model"] = settings.providers?.[key]?.model || model
  }
}, { immediate: true })

function save() {
  if (props.saving || !ready.value) return
  const payload = { default_provider: form.default_provider }
  for (const { key, model } of providers) {
    payload[key + "_model"] = form[key + "_model"].trim() || model
    const secret = form[key + "_api_key"].trim()
    if (secret) payload[key + "_api_key"] = secret
  }
  return emit("submit", payload)
}
function clearKey(key) {
  if (!props.saving && configured(key)) return emit("submit", { ["clear_" + key + "_api_key"]: true })
}
</script>

<style scoped>
.ai-settings { min-width: 0; overflow-wrap: anywhere; }
.ai-settings > .douyin-entry { width: 100%; margin-bottom: 12px; }
.ai-settings > .el-segmented { width: 100%; margin-bottom: 12px; --el-segmented-item-selected-bg-color: var(--el-color-primary); }
.ai-settings :deep(.el-segmented__item) { min-height: 40px; padding-inline: 2px; font-size: 13px; }
.panel { padding: 14px; background: var(--panel); border: 1px solid var(--el-border-color-light); border-radius: 8px; }
.panel :deep(.common-rules) { border: 0; padding: 0; margin: 0; }
.panel :deep(.common-rules-header) { flex-direction: column; gap: 8px; align-items: stretch; }
.panel p { margin: 0 0 12px; color: var(--el-text-color-secondary); font-size: 12px; line-height: 1.6; }
.provider { border-top: 1px solid var(--border); }
.provider-head { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; margin: 8px 0; }
.provider-head .el-button { margin-left: auto; padding-inline: 4px; }
.ai-settings :deep(.el-button) { min-height: 40px; }
.save { width: 100%; min-height: 44px; }
.ai-settings :deep(.preview-card) { --el-card-padding: 14px; }
.ai-settings :deep(.preview-options) { grid-template-columns: minmax(0, 1fr); gap: 0; }
.ai-settings :deep(.match-row) { flex-wrap: wrap; }
</style>
