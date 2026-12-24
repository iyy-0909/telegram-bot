<template>
  <div class="task-view-tabs" :class="{ mobile }">
    <el-radio-group v-model="view" aria-label="切换任务视图" @change="emit('change', $event)">
      <el-radio-button value="tasks">任务列表</el-radio-button>
      <el-radio-button :value="mobile ? 'logs' : 'execution'">执行记录</el-radio-button>
    </el-radio-group>
    <request-button type="primary" :icon="Plus" @click="create()">新增{{ label }}</request-button>
  </div>
</template>

<script setup>
import { Plus } from "@element-plus/icons-vue"

const view = defineModel({ type: String, required: true })
const emit = defineEmits(["change"])
defineProps({
  label: { type: String, required: true },
  create: { type: Function, required: true },
  mobile: Boolean,
})
</script>

<style scoped>
.task-view-tabs {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}
.task-view-tabs:not(.mobile) { margin-bottom: 12px; }
.mobile { min-height: 44px; }
.mobile .el-button { min-height: 38px; }
@media (max-width: 480px) {
  .el-radio-group :deep(.el-radio-button__inner) { padding: 10px; font-size: var(--el-font-size-small); }
  .el-button { padding-inline: 10px; min-height: 38px; }
}
</style>
