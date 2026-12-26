<template>
  <div class="runtime-dashboard desk-page">
    <OperationsOverview :dashboard="dashboard" :loading="loading" :error="error" :health="health"
      :open="open" :refresh="refreshAll" :reload="refresh" />
    <slot :revision="revision" />
  </div>
</template>

<script setup>
import { ref } from "vue"
import OperationsOverview from "../../../frontend-shared/OperationsOverview.vue"

const props = defineProps({
  dashboard: Object,
  health: Function,
  loading: Boolean,
  error: String,
  refresh: { type: Function, required: true },
  open: { type: Function, required: true },
})
const revision = ref(0)
function refreshAll() {
  revision.value++
  return props.refresh()
}
</script>

<style scoped>
.runtime-dashboard :deep(.heading h2) { font-size: 22px; line-height: 36px; font-weight: 700; }
.runtime-dashboard :deep(.heading .el-button),
.runtime-dashboard :deep(.ops-actions .el-button--primary:not(.is-link)) { min-height: var(--desk-height); }
.runtime-dashboard :deep(:is(.metric, .report, .notice, .ops)) {
  border-color: var(--el-border-color-lighter);
  border-radius: var(--desk-radius);
}
.runtime-dashboard :deep(.metric:hover) { border-color: var(--el-color-primary-light-5); }
.runtime-dashboard :deep(.metric-heading .el-icon:first-child) {
  width: 32px;
  height: 32px;
  background: var(--el-color-primary-light-9);
  color: var(--el-color-primary-dark-2);
  border-radius: 50%;
}
.runtime-dashboard :deep(.ops > header) {
  border-bottom: 1px solid var(--el-border-color-lighter);
  padding-bottom: 14px;
}
.runtime-dashboard :deep(.ops-tools) { flex-direction: row-reverse; }
.runtime-dashboard :deep(.ops-tools .table-search) { width: min(360px, 100%); }
.runtime-dashboard :deep(.ops-subject strong) { font-weight: 600; }
@media (max-width: 900px) {
  .runtime-dashboard :deep(.ops-tools .table-search) { width: 100%; }
  .runtime-dashboard :deep(.ops-tools) { flex-direction: row; }
}
@media (max-width: 640px) {
  .runtime-dashboard :deep(.heading h2) { font-size: 18px; }
}
</style>
