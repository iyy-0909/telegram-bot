<template>
  <div class="task-view-tabs" :class="{ mobile }">
    <el-radio-group v-model="view" aria-label="切换任务视图" @change="emit('change', $event)">
      <el-radio-button value="tasks">任务列表</el-radio-button>
      <el-radio-button :value="mobile ? 'logs' : 'execution'">执行记录</el-radio-button>
    </el-radio-group>
    <div v-if="!mobile && overview" class="overview-grid" aria-label="任务列表统计">
      <div class="overview-card"><span>运行中任务</span><strong>{{ overview.running }}</strong></div>
      <div class="overview-card success"><span>今日成功</span><strong>{{ overview.success }}</strong></div>
      <div class="overview-card warning"><span>今日跳过</span><strong>{{ overview.skipped }}</strong></div>
      <div class="overview-card danger"><span>今日异常</span><strong>{{ overview.failed }}</strong></div>
    </div>
    <Teleport :to="heading" :disabled="!heading">
      <request-button type="primary" :icon="Plus" @click="create()">新增{{ label }}</request-button>
    </Teleport>
  </div>
  <div v-if="!mobile && view === 'tasks'" class="desk-tools task-filters" role="search" :aria-label="label + '筛选'">
    <TableSearch v-model="keyword" class="task-search" :label="'搜索' + label" placeholder="搜索任务名 / 源频道 / 目标频道" />
    <el-select v-model="status" clearable placeholder="全部状态" aria-label="任务状态">
      <el-option v-for="(text, key) in statuses" :key="key" :label="text" :value="key" />
    </el-select>
    <request-button :disabled="!keyword && !status" @click="reset">重置</request-button>
    <span class="task-count" role="status">共 {{ count }} 条</span>
  </div>
</template>

<script setup>
import { inject } from "vue"
import { Plus } from "@element-plus/icons-vue"

const heading = inject("taskHeadingActions", null)
const view = defineModel({ type: String, required: true })
const keyword = defineModel("keyword", { type: String })
const status = defineModel("status", { type: String })
const emit = defineEmits(["change"])
defineProps({
  label: { type: String, required: true },
  create: { type: Function, required: true },
  mobile: Boolean,
  overview: Object,
  statuses: Object,
  count: Number,
})

function reset() {
  keyword.value = ""
  status.value = ""
}
</script>

<style scoped>
.task-view-tabs {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}
.mobile { min-height: 44px; }
.mobile .el-button { min-height: 38px; }
@media (max-width: 480px) {
  .el-radio-group :deep(.el-radio-button__inner) { padding: 10px; font-size: var(--el-font-size-small); }
  .el-button { padding-inline: 10px; min-height: 38px; }
}
</style>
