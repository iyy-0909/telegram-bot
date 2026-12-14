<!-- eslint-disable vue/no-multiple-template-root -->
<template>
  <div class="clone-page">
    <div class="overview-grid">
      <div class="overview-card">
        <span>运行中任务</span>
        <strong>{{ overview.running }}</strong>
      </div>
      <div class="overview-card success">
        <span>今日成功</span>
        <strong>{{ overview.success }}</strong>
      </div>
      <div class="overview-card warning">
        <span>今日跳过</span>
        <strong>{{ overview.skipped }}</strong>
      </div>
      <div class="overview-card danger">
        <span>今日异常</span>
        <strong>{{ overview.failed }}</strong>
      </div>
    </div>

    <el-tabs v-model="activeView" class="task-view-tabs">
      <el-tab-pane label="克隆任务" name="tasks">
  <el-card class="clone-card">
    <template #header>
      <div class="card-header">
        <div>
          <div class="card-title">克隆任务</div>
          <div class="card-subtitle">频道历史克隆任务管理</div>
        </div>

        <div class="header-actions">
          <el-input
            v-model="keyword"
            clearable
            class="task-search"
            placeholder="搜索任务名 / 源频道 / 目标频道"
          />
          <request-button type="primary" @click="emit('add')">
            新增任务
          </request-button>
        </div>
      </div>
    </template>

<el-table
      :data="filteredTasks"
      v-loading="loading"
      border
      stripe
      height="492"
      class="clone-table"
      :empty-text="keyword.trim() ? '没有匹配的任务，请调整或清空搜索。' : '暂无克隆任务，请点击“新增任务”创建历史克隆任务。'"
    >
      <el-table-column label="克隆任务" min-width="140">
        <template #default="{ row }">
          <div class="task-name" :title="row.name">{{ row.name }}</div>
          <div class="card-subtitle">#{{ row.id }} · 进度 {{ row.last_message_id || 0 }}</div>
        </template>
      </el-table-column>

      <el-table-column prop="source_channel" label="源频道" min-width="140">
        <template #default="{ row }">
          <CopyText
            :value="row.source_channel"
            :text="row.source_channel"
            tone="primary"
          />
        </template>
      </el-table-column>

      <el-table-column label="目标频道" min-width="150">
        <template #default="{ row }">
          <el-tooltip
            effect="dark"
            :content="formatTargets(row.target_channels)"
            placement="top"
          >
            <span class="target-text">
              {{ formatTargets(row.target_channels) }}
            </span>
          </el-tooltip>
        </template>
      </el-table-column>

      <el-table-column label="状态" width="86" align="center">
        <template #default="{ row }">
          <StatusTag :status="row.status || 'idle'" />
        </template>
      </el-table-column>

      <el-table-column label="执行进程" width="90" align="center">
        <template #default="{ row }">
          <StatusTag :status="row.worker_running ? 'running' : 'stopped'" />
        </template>
      </el-table-column>

      <el-table-column label="完成后监听" width="134" align="center">
        <template #default="{ row }">
          <request-switch
            :model-value="row.enable_listener"
            size="small"
            active-text="开"
            inactive-text="关"
            @change="value => emit('toggle-listener', row, value)"
          />
          <div v-if="row.handoff">
            <el-tooltip :content="row.handoff.detail || row.handoff.label">
              <request-button v-if="row.handoff.id" link size="small" :type="row.handoff.warning ? 'warning' : 'primary'"
                @click="emit('open-listener', row.handoff.id)">
                #{{ row.handoff.id }} {{ row.handoff.label }}
              </request-button>
              <span v-else :class="{ 'handoff-warning': row.handoff.warning }">{{ row.handoff.label }}</span>
            </el-tooltip>
          </div>
        </template>
      </el-table-column>

      <el-table-column label="操作" width="266">
        <template #default="{ row }">
          <div class="action-buttons">
            <el-tooltip content="查看该任务发送记录">
              <request-button
                size="small"
                circle
                :icon="Document"
                aria-label="查看该任务发送记录"
                @click="openTaskEvents(row.id)"
              />
            </el-tooltip>
            <request-button
              size="small"
              type="success"
              v-if="!row.worker_running"
              @click="emit(row.status === 'paused' ? 'resume' : 'start', row.id)"
            >
              {{ cloneStartLabel(row.status) }}
            </request-button>

            <request-button
              size="small"
              type="warning"
              v-if="row.worker_running"
              @click="emit('pause', row.id)"
            >
              暂停
            </request-button>

            <request-button
              size="small"
              type="danger"
              plain
              v-if="row.worker_running"
              @click="emit('stop', row.id)"
            >
              停止
            </request-button>

            <request-button
              size="small"
              @click="emit('edit', row)"
            >
              编辑
            </request-button>

            <request-button
              size="small"
              type="danger"
              :disabled="row.worker_running"
              @click="emit('delete', row.id)"
            >
              删除
            </request-button>
          </div>
        </template>
      </el-table-column>
    </el-table>
  </el-card>
      </el-tab-pane>

      <el-tab-pane label="执行任务" name="execution">
  <el-card class="clone-log-card">
    <template #header>
      <div class="card-header">
        <div>
          <div class="card-title">最近克隆发送结果</div>
          <div class="card-subtitle">
            展示最近发送结果，成功、失败都会显示；建议需要时手动刷新
          </div>
        </div>
        <div class="header-actions">
          <el-tag v-if="eventTaskId" closable type="info" @close="clearTaskFilter">任务 #{{ eventTaskId }}</el-tag>
          <el-input
            v-model="logKeyword"
            clearable
            class="task-search"
            placeholder="搜索任务ID / 目标 / 消息 / 错误"
          />
          <request-button :loading="logsLoading" @click="refreshLogs">
            刷新
          </request-button>
        </div>
      </div>
    </template>
    <el-table
        :data="filteredTaskLogs"
        v-loading="logsLoading"
        border
        stripe
        height="492"
        class="clone-log-table"
        :empty-text="logKeyword.trim() ? '没有匹配的发送记录，请调整或清空搜索。' : '暂无发送结果，任务发送后会显示最近记录。'"
      >
      <el-table-column prop="time" label="时间" width="160" />

      <el-table-column label="结果" width="90" align="center">
        <template #default="{ row }">
          <StatusTag :status="row.result || 'unknown'" />
        </template>
      </el-table-column>

      <el-table-column prop="task_id" label="任务ID" width="90" align="center" />
      <el-table-column label="目标" min-width="140" show-overflow-tooltip>
        <template #default="{ row }">
          <CopyText :value="row.target" :text="row.target" />
        </template>
      </el-table-column>
      <el-table-column prop="source_message_id" label="源消息" width="90" align="center" />
      <el-table-column prop="grouped_id" label="相册ID" width="110" show-overflow-tooltip />

      <el-table-column label="源链接" min-width="190" show-overflow-tooltip>
        <template #default="{ row }">
          <CopyText
            v-if="row.source_message_url"
            :value="row.source_message_url"
            :text="row.source_message_url"
            tone="primary"
          />
          <span v-else>{{ row.source_message_url || "-" }}</span>
        </template>
      </el-table-column>

      <el-table-column label="目标链接" min-width="190" show-overflow-tooltip>
        <template #default="{ row }">
          <CopyText
            v-if="row.target_message_url"
            :value="row.target_message_url"
            :text="row.target_message_url"
            tone="success"
          />
          <span v-else>{{ row.target_message_url || "-" }}</span>
        </template>
      </el-table-column>

      <el-table-column prop="message" label="内容" min-width="260" show-overflow-tooltip />
      <el-table-column prop="error" label="错误" min-width="220" show-overflow-tooltip />
      </el-table>
  </el-card>
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<script setup>
import { cloneStartLabel } from "../../../frontend-shared/taskSetup.mjs"
import { taskOverview } from "../utils/taskOverview"
import { useRequestEmit } from '../../../frontend-shared/requestActions.mjs'

import { computed, ref } from "vue"
import { Document } from "@element-plus/icons-vue"
import CopyText from "./CopyText.vue"
import StatusTag from "./StatusTag.vue"
import { matchesRow } from "../utils/search"

const props = defineProps({
  requestActions: { type: Object, default: () => ({}) },
  tasks: {
    type: Array,
    required: true,
  },
  taskLogs: {
    type: Array,
    default: () => [],
  },
  loading: {
    type: Boolean,
    default: false,
  },
  logsLoading: {
    type: Boolean,
    default: false,
  },
})

const keyword = ref("")
const logKeyword = ref("")
const activeView = ref("tasks")
const eventTaskId = ref(null)

function openTaskEvents(taskId) {
  eventTaskId.value = Number(taskId)
  activeView.value = "execution"
  return emit("view-events", eventTaskId.value)
}

function refreshLogs() {
  return emit("refresh-logs", eventTaskId.value)
}

function clearTaskFilter() {
  eventTaskId.value = null
  return emit("refresh-logs", null)
}

const filteredTasks = computed(() => {
  if (!keyword.value.trim()) return props.tasks

  return props.tasks.filter((task) => {
    const values = [
      task.id,
      task.name,
      task.source_channel,
      formatTargets(task.target_channels),
      task.status,
      task.last_message_id,
      task.handoff?.label, task.handoff?.id, task.handoff?.detail,
      task.enable_listener ? "监听 开" : "监听 关",
    ]

    return matchesRow(task, keyword.value, "tasks", values)
  })
})

const filteredTaskLogs = computed(() => {
  if (!logKeyword.value.trim()) return props.taskLogs

  return props.taskLogs.filter((row) => {
    const values = [
      row.time,
      row.result,
      row.status,
      row.event_type,
      row.task_id,
      row.task_name,
      row.target,
      row.source_message_id,
      row.grouped_id,
      row.source_message_url,
      row.target_message_url,
      row.message,
      row.error,
      row.bot_name,
    ]

    return matchesRow(row, logKeyword.value, "events", values)
  })
})

const overview = computed(() => taskOverview(filteredTasks.value, (task) => task.worker_running))

const rawEmit = defineEmits([
  "add",
  "edit",
  "delete",
  "start",
  "open-listener",
  "pause",
  "resume",
  "stop",
  "toggle-listener",
  "refresh-logs",
  "view-events",
])
const emit = useRequestEmit(rawEmit, props)

const formatTargets = (value) => {
  if (!value) {
    return "-"
  }

  try {
    const parsed = typeof value === "string" ? JSON.parse(value) : value

    if (Array.isArray(parsed)) {
      return parsed.join(", ")
    }

    return String(parsed)
  } catch (e) {
    return String(value)
  }
}

const targetSummary = (value) => {
  const text = formatTargets(value)
  if (!text || text === "-") return "-"
  const parts = text.split(",").map((item) => item.trim()).filter(Boolean)
  return parts.length > 1 ? `已选 ${parts.length} 个频道` : text
}

</script>

<style scoped>
.handoff-warning { color: var(--el-color-warning-dark-2); }
.clone-page,
.task-view-tabs {
  width: 100%;
}

.overview-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
  margin-bottom: 12px;
}

.overview-card {
  padding: 12px 14px;
  border: 1px solid #ebeef5;
  border-radius: 8px;
  background: #fff;
}

.overview-card span {
  display: block;
  color: #606266;
  font-size: 13px;
}

.overview-card strong {
  display: block;
  margin-top: 6px;
  color: #303133;
  font-size: 24px;
}

.overview-card.success strong {
  color: #67c23a;
}

.overview-card.warning strong {
  color: #e6a23c;
}

.overview-card.danger strong {
  color: #f56c6c;
}

.task-view-tabs :deep(.el-tabs__header) {
  margin-bottom: 12px;
}

.task-view-tabs :deep(.el-tabs__item) {
  min-width: 112px;
  font-weight: 600;
}

.clone-card {
  border-radius: 8px;
}

.clone-log-card {
  margin-top: 0;
  border-radius: 8px;
}

.card-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
}

.header-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: nowrap;
}

.task-search {
  width: 260px;
}

.card-title {
  font-size: 16px;
  font-weight: 600;
  color: #303133;
}

.card-subtitle {
  margin-top: 4px;
  font-size: 12px;
  color: #909399;
}

.clone-table {
  width: 100%;
}

.clone-log-table {
  width: 100%;
}

.task-name,
.target-text {
  display: inline-block;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  vertical-align: middle;
}

.action-buttons {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: nowrap;
}

.action-buttons .el-button {
  margin-left: 0;
}

.copy-text {
  appearance: none;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  border: 1px solid #dcdfe6;
  border-radius: 999px;
  padding: 3px 9px;
  margin: 0;
  max-width: 100%;
  color: inherit;
  background: #ffffff;
  font: inherit;
  text-align: left;
  cursor: pointer;
  vertical-align: middle;
  transition: border-color 0.15s ease, background-color 0.15s ease, color 0.15s ease;
}

.copy-text:hover {
  border-color: #409eff;
  background: #ecf5ff;
  color: #409eff;
}

.copy-text span {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.copy-icon {
  flex: 0 0 auto;
  font-size: 13px;
  opacity: 0.75;
}

.link-primary {
  color: #409eff;
}

.link-success {
  color: #67c23a;
}

@media (max-width: 900px) {
  .overview-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .card-header,
  .header-actions {
    align-items: stretch;
    flex-direction: column;
    width: 100%;
  }

  .task-search {
    width: 100%;
  }

}
</style>
