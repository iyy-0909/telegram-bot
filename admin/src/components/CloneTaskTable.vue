<!-- eslint-disable vue/no-multiple-template-root -->
<template>
  <div class="clone-page">
    <TaskListToolbar
      v-model="activeView"
      v-model:keyword="keyword"
      v-model:status="status"
      label="多条克隆"
      :create="() => emit('add')"
      :overview="overview"
      :statuses="statuses"
      :count="filteredTasks.length"
      @change="clearTaskSelection"
    />
    <section v-if="activeView === 'tasks'" class="clone-card" aria-label="按范围同步频道历史消息">
      <el-table
        :data="filteredTasks"
        v-loading="loading"
        row-key="id"
        max-height="clamp(360px, 100dvh - 340px, 740px)"
        class="clone-table desk-table"
        :empty-text="keyword.trim() || status ? '没有匹配的任务，请调整或重置筛选。' : '暂无多条克隆，点击“新增多条克隆”开始创建。'"
      >
        <el-table-column label="多条克隆" min-width="172">
          <template #default="{ row }">
            <div class="task-identity">
              <span class="desk-identity" :style="channelAvatarStyle(row)" aria-hidden="true">{{ channelInitial({ title: row.name || '任' }) }}</span>
              <div class="task-detail">
                <strong class="task-name" :title="row.name">{{ row.name || '任务 #' + row.id }}</strong>
                <div class="card-subtitle">#{{ row.id }} · 进度 {{ row.last_message_id || 0 }}</div>
              </div>
            </div>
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
            <div v-if="row.enabled === false" title="编辑启用后可启动">
              <StatusTag status="disabled" :labels="{ disabled: '已停用' }" />
            </div>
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

        <el-table-column label="操作" width="224" align="center">
          <template #default="{ row }">
            <div class="action-buttons">
              <el-tooltip content="查看该任务发送记录">
                <request-button
                  link type="primary"
                  :icon="Document"
                  aria-label="查看该任务发送记录"
                  @click="openTaskEvents(row.id)"
                />
              </el-tooltip>
              <request-button
                link
                type="primary"
                v-if="!row.worker_running"
                :disabled="row.enabled === false"
                :title="row.enabled === false ? '请先编辑并启用任务' : undefined"
                @click="emit(row.status === 'paused' ? 'resume' : 'start', row.id)"
              >
                {{ cloneStartLabel(row.status) }}
              </request-button>

              <request-button
                link
                type="primary"
                v-if="row.worker_running"
                @click="emit('pause', row.id)"
              >
                暂停
              </request-button>

              <request-button
                link
                type="danger"
                v-if="row.worker_running"
                @click="emit('stop', row.id)"
              >
                停止
              </request-button>

              <request-button
                link type="primary"
                @click="emit('edit', row)"
              >
                编辑
              </request-button>

              <request-button
                link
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
    </section>

    <TaskHistoryQuery
      v-else
      desktop
      type="clone"
      :tasks="tasks"
      :initial-task-id="eventTaskId"
      :fetch-events="getCloneSendEvents"
      :review-receipt="reviewCloneReceipt"
      v-slot="{ rows: visibleEvents }"
    >
      <el-table :data="visibleEvents" max-height="492" class="clone-log-table desk-table">
        <el-table-column prop="time" label="时间" width="184" />

        <el-table-column label="结果" width="90" align="center">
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
    </TaskHistoryQuery>
  </div>
</template>

<script setup>
import TaskListToolbar from "../../../frontend-shared/TaskListToolbar.vue"
import { lazyView } from "../../../frontend-shared/lazyView.mjs"
const TaskHistoryQuery = lazyView(() => import("../../../frontend-shared/TaskHistoryQuery.vue"))
import { getCloneSendEvents, reviewCloneReceipt } from "../api/cloneTasks"
import { cloneStartLabel } from "../../../frontend-shared/taskSetup.mjs"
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
  tasks: {
    type: Array,
    required: true,
  },
  loading: {
    type: Boolean,
    default: false,
  },
})

const keyword = ref("")
const status = ref("")
const statuses = {
  idle: "空闲", running: "运行中", paused: "已暂停", stopped: "已停止", done: "已完成", error: "异常", disabled: "已停用",
}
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
    if (status.value === "disabled") {
      if (task.enabled !== false) return false
    } else if (status.value && (task.status || "idle") !== status.value) {
      return false
    }
    if (!query) return true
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

    return matchesRow(task, query, "tasks", values)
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

</script>

<style scoped>
.handoff-warning { color: var(--el-color-warning-dark-2); }
</style>
