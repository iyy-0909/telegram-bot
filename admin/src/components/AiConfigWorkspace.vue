<template>
  <div class="ai-config-workspace desk-page">
    <header class="page-header desk-heading">
      <h1>AI 配置</h1>
      <div class="page-actions">
        <AiRewriteHistory :api="aiPromptsApi" />
        <DouyinCopy :api="aiPromptsApi" />
        <request-button :icon="Refresh" :loading="loading || settingsLoading" :disabled="settingsSaving" @click="emit('refresh')">刷新</request-button>
      </div>
    </header>

    <el-tabs v-model="section" class="desk-tabs">
      <el-tab-pane label="模型供应商" name="providers">
        <AiSettingsPanel
          :settings="settings"
          :saving="settingsSaving"
          :loading="settingsLoading"
          :request-actions="{ 'submit': ($event) => (emit('save-settings', $event)) }"
        />
      </el-tab-pane>
      <el-tab-pane label="提示词库" name="prompts">
        <AiPromptLibrary
          :prompts="prompts"
          :loading="loading"
          :deleting-id="deletingId"
          :defaulting-id="defaultingId"
          :request-actions="{ 'add': ($event) => (emit('add-prompt')), 'edit': ($event) => (emit('edit-prompt', $event)), 'delete': ($event) => (emit('delete-prompt', $event)), 'set-default': ($event) => (emit('set-default-prompt', $event)) }"
        />
      </el-tab-pane>
      <el-tab-pane label="文案试写" name="preview">
        <AiRewritePreview :settings="settings" :preview="previewAiRewrite" />
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<script setup>
import { ref } from "vue"
import { Refresh } from "@element-plus/icons-vue"
import { useRequestEmit } from '../../../frontend-shared/requestActions.mjs'

import AiPromptLibrary from "./AiPromptLibrary.vue"
import AiSettingsPanel from "../../../frontend-shared/AiSettingsPanel.vue"
import AiRewriteHistory from "../../../frontend-shared/AiRewriteHistory.vue"
import DouyinCopy from "../../../frontend-shared/DouyinCopy.vue"
import AiRewritePreview from "../../../frontend-shared/AiRewritePreview.vue"
import { aiPromptsApi, previewAiRewrite } from "../api/aiPrompts"

const section = ref("providers")
const requestProps = defineProps({
  requestActions: { type: Object, default: () => ({}) },
  settings: { type: Object, default: () => ({ providers: {} }) },
  settingsSaving: Boolean,
  settingsLoading: Boolean,
  prompts: { type: Array, default: () => [] },
  loading: Boolean,
  deletingId: { type: Number, default: null },
  defaultingId: { type: Number, default: null },
})

const rawEmit = defineEmits([
  "refresh",
  "save-settings",
  "add-prompt",
  "edit-prompt",
  "delete-prompt",
  "set-default-prompt",
])
const emit = useRequestEmit(rawEmit, requestProps)
</script>

<style scoped>
.page-actions { display: flex; flex-wrap: wrap; gap: 8px; }
.ai-config-workspace :deep(.el-tab-pane > .el-card) {
  border: 0;
  border-radius: 0 0 var(--desk-radius) var(--desk-radius);
  --el-card-padding: var(--desk-gutter);
}
.ai-config-workspace :deep(.el-card__header) { padding-block: 16px; }
.ai-config-workspace :deep(.el-card__header .el-button) { min-height: var(--desk-height); }
.ai-config-workspace :deep(.provider-card .table-search) { align-items: center; flex-wrap: nowrap; }
.ai-config-workspace :deep(.provider-card .el-table) {
  --el-table-header-text-color: var(--el-text-color-regular);
  --el-table-header-bg-color: var(--el-fill-color-light);
}
.ai-config-workspace :deep(.provider-card th.el-table__cell) { font-size: 13px; font-weight: 600; }
.ai-config-workspace :deep(.preview-card .el-card__body) { max-width: 940px; }
@media (max-width: 600px) {
  .page-actions { width: 100%; gap: 6px; }
  .page-actions :deep(.el-button:last-child) { margin-left: auto; }
}
</style>
