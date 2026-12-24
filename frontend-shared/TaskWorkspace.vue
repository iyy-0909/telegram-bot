<template>
  <section class="task-workspace" :class="{ mobile }" aria-label="任务管理">
    <el-tabs :model-value="active" :stretch="mobile" class="task-types" @update:model-value="select">
      <el-tab-pane v-for="tab in tabs" :key="tab.key" :name="tab.key" :label="tab.label">
        <slot v-if="tab.key === active" />
      </el-tab-pane>
    </el-tabs>
  </section>
</template>

<script setup>
defineProps({
  tabs: { type: Array, required: true },
  active: { type: String, required: true },
  select: { type: Function, required: true },
  mobile: Boolean,
})
</script>

<style scoped>
.task-workspace { min-width: 0; }
.task-types > :deep(.el-tabs__header) { margin-bottom: 16px; }
.task-types > :deep(.el-tabs__content) { overflow: visible; }
.task-types > :deep(.el-tabs__header .el-tabs__item) { font-size: 16px; font-weight: 600; }
.mobile .task-types > :deep(.el-tabs__header) { padding: 0 14px; margin: 0; background: var(--el-bg-color); }
@media (max-width: 600px) {
  .task-types > :deep(.el-tabs__header) { margin-bottom: 10px; }
  .task-types > :deep(.el-tabs__header .el-tabs__item) { padding: 0 8px; font-size: 14px; }
}
@media (max-width: 350px) {
  .task-types > :deep(.el-tabs__header .el-tabs__item) { padding: 0 5px; font-size: 13px; }
}
</style>
