<template>
  <span v-if="channel.running_task_count == null" class="task-unavailable">
    运行中任务 · {{ channel.running_task_count === null ? "无权限" : "未知" }}
  </span>
  <request-button
    v-else
    link
    type="primary"
    class="channel-task-link"
    :aria-label="`查看${channel.title || channel.username || '频道'}的运行中任务，共 ${channel.running_task_count} 项`"
    @click="open()"
  >
    运行中任务 <strong>{{ channel.running_task_count }}</strong>
    <el-icon aria-hidden="true"><ArrowRight /></el-icon>
  </request-button>
</template>

<script setup>
import { ArrowRight } from "@element-plus/icons-vue"

defineProps({
  channel: { type: Object, required: true },
  open: { type: Function, required: true },
})
</script>

<style scoped>
.task-unavailable { color: var(--el-text-color-secondary); font-size: 13px; }
.channel-task-link.el-button {
  margin: 0;
  padding: 0;
  min-height: 28px;
  color: var(--el-color-primary-dark-2);
  font-size: 13px;
}
.channel-task-link.el-button:hover { color: var(--el-color-primary); }
.channel-task-link strong { margin: 0 4px 0 6px; font-size: 15px; font-variant-numeric: tabular-nums; }
.channel-task-link:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: 2px; }
@media (max-width: 900px) {
  .channel-task-link.el-button { min-height: 40px; }
}
</style>
