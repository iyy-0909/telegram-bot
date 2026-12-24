<template>
  <div class="listener-page">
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

    <TaskListToolbar v-model="activeView" label="监听任务" :create="() => emit('add')" @change="clearTaskSelection" />
    <el-card v-if="activeView === 'tasks'" class="listener-card">
      <template #header>
        <div class="card-header">
          <div>
            <div class="card-title">监听任务</div>
            <div class="card-subtitle">展示任务运行状态、最近动作、最后监听时间和最后错误。</div>
          </div>

          <div class="header-actions">
            <el-input
              v-model="keyword"
              clearable
              class="task-search"
              placeholder="搜索任务名 / 源频道 / 目标频道"
            />
          </div>
        </div>
      </template>

      <el-table
        :data="filteredTasks"
        v-loading="loading"
        border
        stripe
        height="492"
        class="listener-table"
        :empty-text="keyword.trim() ? '没有匹配的任务，请调整或清空搜索。' : '暂无监听任务，点击“新增监听任务”开始创建。'"
      >
        <el-table-column label="监听任务" min-width="150">
          <template #default="{ row }">
            <div class="task-name" :title="row.name">{{ row.name }}</div>
            <div class="muted-line">#{{ row.id }} · 账号 {{ row.account_id || "-" }} / Bot {{ row.bot_id || "按频道绑定" }}</div>
          </template>
        </el-table-column>

        <el-table-column label="源频道" min-width="140">
          <template #default="{ row }">
            <CopyText
              v-if="row.source_channel"
              :value="row.source_channel"
              :text="row.source_channel"
              tone="primary"
            />
            <span v-else>-</span>
          </template>
        </el-table-column>

        <el-table-column label="目标频道" min-width="150">
          <template #default="{ row }">
            <CopyText
              :value="formatTargets(row.target_channels)"
              :text="formatTargets(row.target_channels)"
              tone="success"
            />
          </template>
        </el-table-column>

        <el-table-column label="状态 / 最后监听" width="130" align="center">
          <template #default="{ row }">
            <StatusTag :status="row.runtime_status || (row.enabled ? 'running' : 'stopped')"
                       :labels="row.runtime_label ? { [row.runtime_status]: row.runtime_label } : {}" />
            <div class="muted-line" :title="row.last_received_at || ''">{{ formatLastReceived(row.last_received_at) }}</div>
          </template>
        </el-table-column>

        <el-table-column label="最近动作" min-width="150">
          <template #default="{ row }">
            <div class="recent-action">
              <StatusTag
                v-if="latestEvent(row.id)"
                :status="latestEvent(row.id).event_type || latestEvent(row.id).status"
              />
              <span v-if="latestEvent(row.id)" class="recent-message" :title="latestEvent(row.id).message || latestEvent(row.id).error">
                {{ latestEvent(row.id).message || latestEvent(row.id).error || "-" }}
              </span>
              <span v-else>-</span>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="操作" width="296">
          <template #default="{ row }">
            <div class="action-buttons">
              <el-tooltip content="查看该任务执行记录">
                <request-button
                  size="small"
                  circle
                  :icon="Document"
                  aria-label="查看该任务执行记录"
                  @click="openTaskEvents(row.id)"
                />
              </el-tooltip>
              <request-button
                size="small"
                type="success"
                v-if="!row.enabled"
                :disabled="row.runtime_status === 'waiting_clone'"
                @click="emit('start', row.id)"
              >
                启动
              </request-button>
              <request-button
                size="small"
                type="warning"
                v-else
                @click="emit('stop', row.id)"
              >
                停止
              </request-button>
              <request-button size="small" @click="emit('edit', row)">
                编辑
              </request-button>
              <request-button
                size="small"
                type="primary"
                plain
                :loading="catchupCheckingId === row.id"
                :disabled="catchupBusy || !row.enabled || row.runtime_status === 'account_error'"
                @click="emit('catchup', row.id)"
              >
                一键补齐
              </request-button>
              <request-button
                size="small"
                type="danger"
                @click="emit('delete', row.id)"
              >
                删除
              </request-button>
            </div>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <TaskHistoryQuery
      v-else
      type="listener"
      :tasks="tasks"
      :initial-task-id="eventTaskId"
      :fetch-events="getListenerSendEvents"
      v-slot="{ rows: visibleEvents }"
    >
      <el-table :data="visibleEvents" border stripe height="492" class="listener-log-table">
        <el-table-column prop="time" label="时间" width="184" />
        <el-table-column label="事件" width="100" align="center">
          <template #default="{ row }">
            <StatusTag :status="row.event_type || row.status" />
          </template>
        </el-table-column>
        <el-table-column prop="task_id" label="任务ID" width="90" align="center" />
        <el-table-column prop="task_name" label="任务名" min-width="140" show-overflow-tooltip />
        <el-table-column prop="source_channel" label="源频道" min-width="130" show-overflow-tooltip />

        <el-table-column label="目标" min-width="140" show-overflow-tooltip>
          <template #default="{ row }">
            <CopyText :value="row.target" :text="row.target" />
          </template>
        </el-table-column>

        <el-table-column label="源链接" min-width="190" show-overflow-tooltip>
          <template #default="{ row }">
            <CopyText
              v-if="row.source_message_url"
              :value="row.source_message_url"
              :text="row.source_message_url"
              tone="primary"
            />
            <span v-else>-</span>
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
            <span v-else>-</span>
          </template>
        </el-table-column>

        <el-table-column prop="bot_name" label="Bot" min-width="120" show-overflow-tooltip />
        <el-table-column prop="message" label="详情" min-width="220" show-overflow-tooltip />
        <el-table-column prop="error" label="错误" min-width="220" show-overflow-tooltip />
      </el-table>
    </TaskHistoryQuery>
  </div>
</template>

<script setup>
import TaskListToolbar from "../../../frontend-shared/TaskListToolbar.vue"
import TaskHistoryQuery from "../../../frontend-shared/TaskHistoryQuery.vue"
import { getListenerSendEvents } from "../api/listenerTasks"
import { taskOverview } from "../utils/taskOverview"
import { useRequestEmit } from '../../../frontend-shared/requestActions.mjs'

import { computed, ref } from "vue"
import { Document } from "@element-plus/icons-vue"
import CopyText from "./CopyText.vue"
import StatusTag from "./StatusTag.vue"
import { matchesRow } from "../utils/search"

const props = defineProps({
  requestActions: { type: Object, default: () => ({}) },
  catchupCheckingId: { type: Number, default: null },
  catchupBusy: { type: Boolean, default: false },
  tasks: {
    type: Array,
    required: true,
  },
  loading: {
    type: Boolean,
    default: false,
  },
})

const rawEmit = defineEmits(["add", "edit", "delete", "start", "stop", "catchup"])
const emit = useRequestEmit(rawEmit, props)
const keyword = ref("")
const activeView = ref("tasks")
const eventTaskId = ref(null)

function clearTaskSelection(view) {
  if (view === "tasks") eventTaskId.value = null
}

function showList() {
  activeView.value = "tasks"
  eventTaskId.value = null
}
defineExpose({ showList })

function openTaskEvents(taskId) {
  eventTaskId.value = Number(taskId)
  activeView.value = "execution"
}

const filteredTasks = computed(() => {
  if (!keyword.value.trim()) return props.tasks

  return props.tasks.filter((task) => {
    const latest = latestEvent(task.id)
    const values = [
      task.id,
      task.name,
      task.source_channel,
      formatTargets(task.target_channels),
      task.status,
      task.runtime_label,
      task.runtime_status,
      task.account_id,
      task.bot_id,
      latest?.message,
      latest?.error,
    ]

    return matchesRow(task, keyword.value, "tasks", values)
  })
})

const overview = computed(() => taskOverview(filteredTasks.value, (task) =>
  task.runtime_status ? ["running", "waiting"].includes(task.runtime_status) : task.enabled,
))

const latestEventMap = computed(() => {
  const map = new Map()
  for (const task of props.tasks) {
    if ("latest_event" in task) map.set(task.id, task.latest_event)
  }

  return map
})

function latestEvent(taskId) {
  return latestEventMap.value.get(taskId)
}

function formatLastReceived(value) {
  if (!value) return "-"

  const raw = String(value)
  const normalized = /[zZ]|[+-]\d{2}:?\d{2}$/.test(raw)
    ? raw
    : `${raw.replace(" ", "T")}Z`
  const time = new Date(normalized)

  if (Number.isNaN(time.getTime())) {
    return value
  }

  const seconds = Math.max(Math.floor((Date.now() - time.getTime()) / 1000), 0)

  if (seconds < 60) return "刚刚"

  const minutes = Math.floor(seconds / 60)
  if (minutes < 60) return `${minutes} 分钟前`

  const hours = Math.floor(minutes / 60)
  if (hours < 24) return `${hours} 小时前`

  const days = Math.floor(hours / 24)
  if (days < 30) return `${days} 天前`

  return value
}

function formatTargets(value) {
  if (!value) return "-"

  try {
    const parsed = typeof value === "string" ? JSON.parse(value) : value
    return Array.isArray(parsed) ? parsed.join(", ") : String(parsed)
  } catch {
    return String(value)
  }
}
</script>

<style scoped>
.listener-page {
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
  border-radius: 8px;
  background: #fff;
  border: 1px solid #ebeef5;
}

.overview-card span {
  display: block;
  color: #606266;
  font-size: 13px;
}

.overview-card strong {
  display: block;
  margin-top: 6px;
  font-size: 24px;
  color: #303133;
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

.listener-card {
  border-radius: 8px;
}

.card-header,
.header-actions {
  display: flex;
  align-items: center;
  gap: 16px;
}

.card-header {
  justify-content: space-between;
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

.task-search {
  width: 260px;
}

.listener-table,
.listener-log-table {
  width: 100%;
}

.recent-action {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.recent-message,
.muted-line {
  color: #606266;
  font-size: 12px;
}

.task-name,
.recent-message {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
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
