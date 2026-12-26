<template>
  <div class="ai-settings">
    <div class="ai-actions">
      <AiRewriteHistory :api="aiPromptsApi" />
      <DouyinCopy :api="aiPromptsApi" />
    </div>
    <el-segmented v-model="tab" block aria-label="AI 改写设置" :options="sections" />

    <AiSettingsPanel v-show="tab === 'providers'" mobile :settings="settings" :saving="saving"
      :request-actions="{ submit: data => emit('submit', data) }" />
    <MobileAiPromptLibrary v-show="tab === 'prompts'" :refreshing="saving" />
    <section v-show="tab === 'rules'" class="panel">
      <AiCommonRulesEditor :api="aiPromptsApi" :refreshing="saving" :session="session" />
    </section>
    <AiRewritePreview v-show="tab === 'preview'" reveal-result :settings="settings"
      :preview="aiPromptsApi.previewAiRewrite" />
  </div>
</template>

<script setup>
import { ref } from "vue"
import AiSettingsPanel from "../../../frontend-shared/AiSettingsPanel.vue"
import { useRequestEmit } from "../../../frontend-shared/requestActions.mjs"
import AiCommonRulesEditor from "../../../frontend-shared/AiCommonRulesEditor.vue"
import AiRewriteHistory from "../../../frontend-shared/AiRewriteHistory.vue"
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
  { label: "供应商", value: "providers" },
  { label: "提示词库", value: "prompts" },
  { label: "通用规则", value: "rules" },
  { label: "文案试写", value: "preview" },
]
const tab = ref("providers")
</script>

<style scoped>
.ai-settings { min-width: 0; overflow-wrap: anywhere; }
.ai-actions { display: flex; gap: 8px; margin-bottom: 12px; }
.ai-actions :deep(.el-button) { margin: 0; flex: 1; }
.ai-settings > .el-segmented { width: 100%; margin-bottom: 12px; --el-segmented-item-selected-bg-color: var(--el-color-primary); }
.ai-settings :deep(.el-segmented__item) { min-height: 40px; padding-inline: 2px; font-size: 13px; }
.panel { padding: 14px; background: var(--panel); border: 1px solid var(--el-border-color-light); border-radius: 8px; }
.panel :deep(.common-rules) { border: 0; padding: 0; margin: 0; }
.panel :deep(.common-rules-header) { flex-direction: column; gap: 8px; align-items: stretch; }
.ai-settings :deep(.el-button) { min-height: 40px; }
.ai-settings :deep(.preview-card) { --el-card-padding: 14px; }
.ai-settings :deep(.preview-options) { grid-template-columns: minmax(0, 1fr); gap: 0; }
.ai-settings :deep(.match-row) { flex-wrap: wrap; }
</style>
