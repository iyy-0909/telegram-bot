<template>
  <section class="task-workspace" :class="{ mobile, 'desk-page': !mobile }" aria-label="任务管理">
    <header v-if="!mobile" class="desk-heading">
      <h1>任务管理</h1>
      <div ref="actions" class="task-actions" />
    </header>
    <el-tabs :model-value="active" :stretch="mobile" class="task-types" :class="{ 'desk-tabs': !mobile }" @update:model-value="select">
      <el-tab-pane v-for="tab in tabs" :key="tab.key" :name="tab.key" :label="tab.label">
        <slot v-if="tab.key === active" />
      </el-tab-pane>
    </el-tabs>
  </section>
</template>

<script setup>
import { provide, ref } from "vue"

defineProps({
  tabs: { type: Array, required: true },
  active: { type: String, required: true },
  select: { type: Function, required: true },
  mobile: Boolean,
})

// Each tab owns its own create action and disabled state.
const actions = ref(null)
provide("taskHeadingActions", actions)
</script>

<style scoped>
.task-workspace { min-width: 0; }
.task-actions { display: flex; align-items: center; gap: 10px; }
.task-actions :deep(.el-button) { margin: 0; }
.mobile .task-types > :deep(.el-tabs__content) { overflow: visible; }
.mobile .task-types > :deep(.el-tabs__header .el-tabs__item) { font-size: 16px; font-weight: 600; }
.mobile .task-types > :deep(.el-tabs__header) { padding: 0 14px; margin: 0; background: var(--el-bg-color); }
@media (max-width: 600px) {
  .task-actions { gap: 6px; }
  .task-actions :deep(.el-button) { padding-inline: 8px; }
  .mobile .task-types > :deep(.el-tabs__header .el-tabs__item) { padding: 0 8px; font-size: 14px; }
}
@media (max-width: 350px) {
  .mobile .task-types > :deep(.el-tabs__header .el-tabs__item) { padding: 0 5px; font-size: 13px; }
}
</style>
