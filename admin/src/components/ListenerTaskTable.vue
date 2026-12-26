<template>
  <div class="listener-page">
    <TaskListToolbar
      v-model="activeView"
      v-model:keyword="keyword"
      v-model:status="status"
      label="监听任务"
      :create="() => emit('add')"
      :overview="overview"
      :statuses="statuses"
      :count="filteredTasks.length"
      @change="clearTaskSelection"
    />
    <section v-if="activeView === 'tasks'" class="listener-card" aria-label="展示任务运行状态、最近动作、最后监听时间和最后错误。">
      <el-table
        :data="filteredTasks"
        v-loading="loading"
        row-key="id"
        max-height="clamp(360px, 100dvh - 340px, 740px)"
        class="listener-table desk-table"
        :empty-text="keyword.trim() || status ? '没有匹配的任务，请调整或重置筛选。' : '暂无监听任务，点击“新增监听任务”开始创建。'"
      >
        <el-table-column label="监听任务" min-width="190">
          <template #default="{ row }">
            <div class="task-identity">
              <span class="desk-identity" :style="channelAvatarStyle(row)" aria-hidden="true">{{ channelInitial({ title: row.name || '任' }) }}</span>
              <div class="task-detail">
                <strong class="task-name" :title="row.name">{{ row.name || '任务 #' + row.id }}</strong>
                <div class="muted-line">#{{ row.id }} · 账号 {{ row.account_id || "-" }} / Bot {{ row.bot_id || "按频道绑定" }}</div>
              </div>
            </div>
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
            <StatusTag :status="taskState(row)"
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

        <el-table-column label="操作" width="252" align="center">
          <template #default="{ row }">
            <div class="action-buttons">
              <el-tooltip content="查看该任务执行记录">
                <request-button
                  link type="primary"
                  :icon="Document"
                  aria-label="查看该任务执行记录"
                  @click="openTaskEvents(row.id)"
                />
              </el-tooltip>
              <request-button
                link
                type="primary"
                v-if="!row.enabled"
                :disabled="row.runtime_status === 'waiting_clone'"
                @click="emit('start', row.id)"
              >
                启动
              </request-button>
              <request-button
                link
                type="primary"
                v-else
                @click="emit('stop', row.id)"
              >
                停止
              </request-button>
              <request-button link type="primary" @click="emit('edit', row)">
                编辑
              </request-button>
              <request-button
                link
                type="primary"
                :loading="catchupCheckingId === row.id"
                :disabled="catchupBusy || !row.enabled || row.runtime_status === 'account_error'"
                @click="emit('catchup', row.id)"
              >
                一键补齐
              </request-button>
              <request-button
                link
                type="danger"
                @click="emit('delete', row.id)"
              >
                删除
              </request-button>
            </div>
          </template>
        </el-table-column>
      </el-table>
    </section>

    <TaskHistoryQuery
      v-else
      desktop
      type="listener"
      :tasks="tasks"
      :initial-task-id="eventTaskId"
      :fetch-events="getListenerSendEvents"
      v-slot="{ rows: visibleEvents }"
    >
      <el-table :data="visibleEvents" max-height="492" class="listener-log-table desk-table">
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
import { lazyView } from "../../../frontend-shared/lazyView.mjs"
const TaskHistoryQuery = lazyView(() => import("../../../frontend-shared/TaskHistoryQuery.vue"))
import { getListenerSendEvents } from "../api/listenerTasks"
import { taskOverview } from "../utils/taskOverview"
import { useRequestEmit } from '../../../frontend-shared/requestActions.mjs'

import { computed, ref } from "vue"
import { channelInitial, channelAvatarStyle } from "../../../frontend-shared/channelCard.mjs"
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
const status = ref("")
const statuses = {
  running: "监听中", waiting: "等待消息", waiting_clone: "等待克隆", stopped: "已停止",
  account_error: "账号异常", unregistered: "未注册",
}
const taskState = task => task.runtime_status || (task.enabled ? "running" : "stopped")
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
  const query = keyword.value.trim()
  if (!query && !status.value) return props.tasks

  return props.tasks.filter((task) => {
    if (status.value && taskState(task) !== status.value) return false
    if (!query) return true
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

    return matchesRow(task, query, "tasks", values)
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
.recent-action {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.recent-message {
  color: var(--el-text-color-regular);
  font-size: var(--el-font-size-small);
}
</style>
