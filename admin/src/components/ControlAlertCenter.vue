<template>
  <section class="alert-center desk-page">
    <header class="page-header desk-heading">
      <h1>系统告警</h1>
      <div class="header-actions">
        <request-button :icon="Refresh" :loading="loading" @click="loadAlerts">刷新</request-button>
        <request-button
          type="primary"
          :icon="CircleCheck"
          :disabled="loading || !!loadError || !pendingIds.length"
          :loading="acknowledgingAll"
          @click="acknowledgeAll()"
        >
          本页已读 ({{ pendingIds.length }})
        </request-button>
      </div>
    </header>

    <div class="table-panel desk-panel">
      <div class="summary-grid" aria-label="全部告警统计">
        <div class="summary-item summary-item--pending">
          <span>待确认</span><strong>{{ stats?.pending ?? "—" }}</strong>
        </div>
        <div class="summary-item summary-item--error">
          <span>错误</span><strong>{{ stats?.error ?? "—" }}</strong>
        </div>
        <div class="summary-item summary-item--warning">
          <span>警告</span><strong>{{ stats?.warning ?? "—" }}</strong>
        </div>
        <div class="summary-item">
          <span>已确认</span><strong>{{ stats?.acknowledged ?? "—" }}</strong>
        </div>
        <div class="summary-item summary-item--resolved">
          <span>已恢复</span><strong>{{ stats?.resolved ?? "—" }}</strong>
        </div>
      </div>

      <div class="filters desk-tools" role="search" aria-label="告警筛选">
        <el-input
          v-model="filters.q"
          aria-label="搜索系统告警"
          :prefix-icon="Search"
          clearable
          placeholder="搜索标题 / 详情 / 任务 / 频道 / Bot"
          @keyup.enter="applyFilters"
          @clear="applyFilters"
        />
        <el-select v-model="filters.status" aria-label="告警状态" @change="applyFilters">
          <el-option label="全部状态" value="all" />
          <el-option label="待确认" value="pending" />
          <el-option label="已确认" value="acknowledged" />
          <el-option label="已恢复" value="resolved" />
        </el-select>
        <el-select v-model="filters.level" aria-label="告警级别" @change="applyFilters">
          <el-option label="全部级别" value="all" />
          <el-option label="错误" value="error" />
          <el-option label="警告" value="warning" />
          <el-option label="信息" value="info" />
        </el-select>
        <el-button :icon="Filter" class="more-filters" plain :type="advancedLabels.length ? 'primary' : 'default'"
          :title="advancedLabels.join('、') || '更多筛选'" aria-haspopup="dialog" @click="openFilters">
          更多筛选{{ advancedLabels.length ? ' (' + advancedLabels.length + ')' : '' }}
        </el-button>
        <div class="query-actions">
          <request-button type="primary" @click="applyFilters">查询</request-button>
          <request-button link type="primary" @click="resetFilters">重置筛选</request-button>
        </div>
      </div>

      <el-alert v-if="loadError" type="error" show-icon :closable="false" class="load-error">
        <template #title>{{ loadError }}</template>
        <request-button link type="primary" :loading="loading" @click="loadAlerts">重新加载</request-button>
      </el-alert>

      <el-table
        v-else
        v-loading="loading"
        :data="alerts"
        class="desk-table"
        max-height="580"
        empty-text="当前没有匹配的告警，可调整或重置筛选。"
        row-key="id"
        :row-class-name="alertRowClass"
        @row-click="handleRowClick"
      >
        <el-table-column label="告警" :min-width="compact ? 145 : 242" show-overflow-tooltip>
          <template #default="{ row }">
            <div class="alert-title">{{ row.title || "未命名告警" }}</div>
            <template v-if="compact">
              <div>{{ levelLabel(row.level) }} · {{ alertStatusLabel(row.status) }} · {{ row.occurrences || row.repeat_count || 1 }} 次</div>
              <div class="alert-meta">{{ formatTime(row.updated_at || row.created_at) }}</div>
            </template>
            <div class="alert-meta">{{ row.module || "系统" }} · #{{ row.id }}</div>
          </template>
        </el-table-column>
        <el-table-column v-if="!compact" label="时间" width="180">
          <template #default="{ row }">{{ formatTime(row.updated_at || row.created_at) }}</template>
        </el-table-column>
        <el-table-column v-if="!compact" label="级别" width="88" align="center">
          <template #default="{ row }">
            <el-tag class="alert-badge" :class="`alert-badge--${row.level || 'info'}`" size="small"
              :type="row.level === 'error' ? 'danger' : row.level === 'warning' ? 'warning' : 'info'">
              {{ levelLabel(row.level) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column v-if="!compact" label="关联对象" min-width="190" show-overflow-tooltip>
          <template #default="{ row }">{{ contextSummary(row) }}</template>
        </el-table-column>
        <el-table-column v-if="!compact" label="发生次数" width="96" align="center">
          <template #default="{ row }">{{ row.occurrences || Math.max(Number(row.repeat_count || 0), 1) }}</template>
        </el-table-column>
        <el-table-column v-if="!compact" label="状态" width="100" align="center">
          <template #default="{ row }">
            <el-tag class="alert-badge" :class="`alert-badge--${row.status || 'pending'}`" size="small"
              :type="row.status === 'resolved' ? 'success' : row.status === 'acknowledged' ? 'info' : 'warning'">
              {{ alertStatusLabel(row.status) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" align="center" :width="compact ? 108 : 236" :fixed="compact ? false : 'right'">
          <template #default="{ row }">
            <request-button
              v-if="taskType(row)"
              type="primary"
              link
              :icon="Document"
              @click.stop="openTask(row)"
            >任务</request-button>
            <request-button link type="primary" :icon="View" @click.stop="openDetail(row)">详情</request-button>
            <request-button
              v-if="row.status === 'pending'"
              type="primary"
              link
              :icon="CircleCheck"
              :loading="acknowledgingId === row.id"
              @click.stop="acknowledge(row)"
            >
              {{ row.alert_ids?.length > 1 ? "整组已读" : "已读" }}
            </request-button>
          </template>
        </el-table-column>
      </el-table>

      <div v-if="!loadError && total" class="desk-pager">
        <span role="status">共 {{ total }} {{ canGroup && filters.grouped ? "组" : "条" }}</span>
        <el-pagination v-model:current-page="page" background layout="prev, pager, next" :pager-count="5"
          :page-size="pageSize" :total="total" :disabled="loading" @current-change="loadAlerts" />
      </div>
    </div>
    <p class="notice">告警仅在后台接收，Telegram 不再发送告警和重复提醒。云台命令功能不受影响。</p>

    <el-dialog v-model="filtersVisible" title="更多筛选" class="form-dialog" align-center append-to-body width="min(440px, calc(100vw - 24px))">
      <el-form label-position="top" @submit.prevent="applyAdvanced">
        <el-form-item label="告警模块">
          <el-input v-model="draft.module" clearable placeholder="模块，例如 listener_health" />
        </el-form-item>
        <el-checkbox v-if="canGroup" v-model="draft.grouped">合并同任务、同目标的同类告警</el-checkbox>
        <p class="notice">{{ canGroup ? "合并后只显示最新详情，整组已读会确认组内所有告警。" : "仅在未输入关键词且状态是待确认时可以合并同类告警。" }}</p>
      </el-form>
      <template #footer>
        <request-button @click="filtersVisible = false">取消</request-button>
        <request-button type="primary" @click="applyAdvanced">应用筛选</request-button>
      </template>
    </el-dialog>

    <el-dialog v-model="detailVisible" title="告警详情" width="min(680px, calc(100vw - 24px))" align-center class="alert-detail-dialog form-dialog">
      <el-descriptions v-if="selectedAlert" :column="compact ? 1 : 2" border>
        <el-descriptions-item label="告警 ID">{{ selectedAlert.id }}</el-descriptions-item>
        <el-descriptions-item label="状态">{{ alertStatusLabel(selectedAlert.status) }}</el-descriptions-item>
        <el-descriptions-item label="级别">{{ levelLabel(selectedAlert.level) }}</el-descriptions-item>
        <el-descriptions-item label="模块">{{ selectedAlert.module || "系统" }}</el-descriptions-item>
        <el-descriptions-item label="任务 ID">{{ selectedAlert.task_id || "-" }}</el-descriptions-item>
        <el-descriptions-item label="Bot">{{ selectedAlert.bot_name || selectedAlert.support_bot_id || "-" }}</el-descriptions-item>
        <el-descriptions-item label="频道">{{ selectedAlert.channel || "-" }}</el-descriptions-item>
        <el-descriptions-item label="目标">{{ selectedAlert.target || "-" }}</el-descriptions-item>
        <el-descriptions-item label="首次发生">{{ formatTime(selectedAlert.first_sent_at || selectedAlert.created_at) }}</el-descriptions-item>
        <el-descriptions-item label="最近发生">{{ formatTime(selectedAlert.last_sent_at || selectedAlert.updated_at) }}</el-descriptions-item>
        <el-descriptions-item label="确认人">{{ selectedAlert.acknowledged_by || "-" }}</el-descriptions-item>
        <el-descriptions-item label="确认时间">{{ formatTime(selectedAlert.acknowledged_at) }}</el-descriptions-item>
        <el-descriptions-item v-if="selectedAlert.status === 'resolved'" label="恢复原因">{{ selectedAlert.context?.resolution_reason || "任务状态已恢复" }}</el-descriptions-item>
      </el-descriptions>
      <div v-if="selectedAlert" class="detail-block">
        <div class="detail-label">{{ selectedAlert.title }}</div>
        <pre>{{ selectedAlert.detail || "无详细信息" }}</pre>
      </div>
      <template #footer>
        <request-button @click="detailVisible = false">关闭</request-button>
        <request-button
          v-if="selectedAlert?.status === 'pending'"
          type="primary"
          :loading="acknowledgingId === selectedAlert.id"
          @click="acknowledge(selectedAlert, true)"
        >已读并关闭</request-button>
      </template>
    </el-dialog>
  </section>
</template>

<script setup>
import { createVisibleRefresh } from '../../../frontend-shared/visibleRefresh.mjs'
import { useRequestEmit } from '../../../frontend-shared/requestActions.mjs'

const requestProps = defineProps({ requestActions: { type: Object, default: () => ({}) } })

import { computed, onMounted, onBeforeUnmount, reactive, ref } from "vue"
import { CircleCheck, Document, Filter, Refresh, Search, View } from "@element-plus/icons-vue"
import { ElMessage, ElMessageBox } from "element-plus"
import {
  acknowledgeSelectedControlAlerts,
  acknowledgeControlAlert,
  getControlAlerts,
} from "../api/controlAlerts"

const media = window.matchMedia("(max-width: 900px)")
const compact = ref(media.matches)
const updateLayout = () => { compact.value = media.matches }
const alerts = ref([])
const pendingIds = computed(() => alerts.value.filter(row => row.status === "pending").flatMap(row => row.alert_ids || [row.id]))
const stats = ref(null)
const total = ref(0)
const page = ref(1)
const pageSize = 10
const loading = ref(false)
const loadError = ref("")
const acknowledgingId = ref(null)
const acknowledgingAll = ref(false)
const detailVisible = ref(false)
const selectedAlert = ref(null)

const emptyFilters = { q: "", status: "all", level: "all", module: "", grouped: true }
const filters = reactive({ ...emptyFilters, status: "pending" })
const filtersVisible = ref(false)
const draft = reactive({ module: "", grouped: true })
const canGroup = computed(() => filters.status === "pending" && !filters.q.trim())
const advancedLabels = computed(() => [
  filters.module && `模块 ${filters.module}`,
  canGroup.value && !filters.grouped && "不合并告警",
].filter(Boolean))
const rawEmit = defineEmits(["open-task"])
const emit = useRequestEmit(rawEmit, requestProps)

function errorText(error, fallback) {
  return error?.response?.data?.detail || error?.response?.data?.message || error?.message || fallback
}

function alertParams() {
  return { ...filters, limit: pageSize, offset: (page.value - 1) * pageSize }
}

const refresh = createVisibleRefresh({
  key: () => JSON.stringify(alertParams()),
  load: fetchAlerts,
  delay: (_, failures) => 30000 * 2 ** Math.min(failures, 2),
})

function loadAlerts() {
  return refresh.refresh()
}

async function fetchAlerts({ signal, silent }) {
  if (silent && (acknowledgingId.value || acknowledgingAll.value)) return
  loading.value = true
  try {
    const response = await getControlAlerts(alertParams(), signal)
    if (signal.aborted) return
    alerts.value = response.data?.items || []
    loadError.value = ""
    stats.value = response.data?.stats || {}
    total.value = Number(response.data?.total || 0)
  } catch (error) {
    if (signal.aborted) return
    stats.value = null
    loadError.value = errorText(error, "加载系统告警失败")
    return "failed"
  } finally {
    if (!signal.aborted) loading.value = false
  }
}

function openFilters() {
  draft.module = filters.module
  draft.grouped = filters.grouped
  filtersVisible.value = true
}

function applyAdvanced() {
  filters.module = draft.module.trim()
  filters.grouped = draft.grouped
  filtersVisible.value = false
  return applyFilters()
}

function resetFilters() {
  Object.assign(filters, emptyFilters)
  return applyFilters()
}

function applyFilters() {
  page.value = 1
  return loadAlerts()
}

async function acknowledge(row, closeAfter = false) {
  if (row.alert_ids?.length > 1) {
    const confirmed = await acknowledgeAll(row.alert_ids)
    if (confirmed && closeAfter) detailVisible.value = false
    return
  }
  acknowledgingId.value = row.id
  try {
    await acknowledgeControlAlert(row.id)
    ElMessage.success("告警已确认")
    if (closeAfter) detailVisible.value = false
    await refresh.refresh({ force: true })
  } catch (error) {
    ElMessage.error(errorText(error, "确认告警失败"))
  } finally {
    acknowledgingId.value = null
  }
}

async function acknowledgeAll(group) {
  const ids = group || pendingIds.value
  if (!ids.length) return
  try {
    await ElMessageBox.confirm(
      "将" + (group ? "这一组" : "本页") + "的 " + ids.length + " 条待确认告警标记为已读？",
      "批量确认告警",
      { type: "warning", confirmButtonText: "确认已读", cancelButtonText: "取消" },
    )
  } catch (error) {
    if (error === "cancel" || error === "close") return
    throw error
  }

  acknowledgingAll.value = true
  try {
    const response = await acknowledgeSelectedControlAlerts(ids)
    ElMessage.success(response.data?.message || "全部告警已确认")
    page.value = 1
    await refresh.refresh({ force: true })
    return true
  } catch (error) {
    ElMessage.error(errorText(error, "批量确认告警失败"))
  } finally {
    acknowledgingAll.value = false
  }
}

function openDetail(row) {
  selectedAlert.value = row
  detailVisible.value = true
}

function taskType(row) {
  if (!Number(row?.task_id)) return ""
  const explicitType = String(row.context?.task_type || "").trim().toLowerCase()
  if (["listener", "clone"].includes(explicitType)) return explicitType

  const module = String(row.module || "").toLowerCase()
  const title = String(row.title || "")
  if (module.includes("listener") || module.includes("监听") || title.includes("监听")) return "listener"
  if (module.includes("clone") || module.includes("克隆") || title.includes("克隆")) return "clone"
  return ""
}

function openTask(row) {
  const type = taskType(row)
  if (!type) return
  return emit("open-task", { alert: row, taskType: type })
}

function handleRowClick(row) {
  if (taskType(row)) openTask(row)
  else openDetail(row)
}

function alertRowClass({ row }) {
  return taskType(row) ? "alert-row--task" : ""
}

function levelLabel(level) {
  return level === "error" ? "错误" : level === "warning" ? "警告" : "信息"
}

function alertStatusLabel(status) {
  return ({ pending: "待确认", acknowledged: "已确认", resolved: "已恢复" })[status] || status || "待确认"
}

function contextSummary(row) {
  return [
    row.task_id ? `任务 #${row.task_id}` : "",
    row.bot_name || (row.support_bot_id ? `SupportBot #${row.support_bot_id}` : ""),
    row.channel,
    row.target,
  ].filter(Boolean).join(" · ") || "-"
}

function formatTime(value) {
  if (!value) return "-"
  return String(value).replace("T", " ").slice(0, 19)
}

onMounted(() => {
  media.addEventListener("change", updateLayout)
  refresh.start()
  loadAlerts()
})
onBeforeUnmount(() => {
  media.removeEventListener("change", updateLayout)
  refresh.stop()
})
</script>

<style scoped>
.header-actions, .query-actions { display: flex; align-items: center; gap: 10px; }
.header-actions :deep(.el-button), .query-actions :deep(.el-button) { margin: 0; }
.table-panel { container-type: inline-size; }
.summary-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  padding: 16px 0;
  border-bottom: 1px solid var(--el-border-color-lighter);
}
.summary-item { display: flex; align-items: center; justify-content: center; gap: 10px; min-width: 0; }
.summary-item + .summary-item { border-left: 1px solid var(--el-border-color-lighter); }
.summary-item span { color: var(--el-text-color-regular); }
.summary-item strong { font-size: 18px; font-variant-numeric: tabular-nums; color: var(--el-text-color-primary); }
.summary-item--pending strong, .summary-item--warning strong { color: var(--el-color-warning-dark-2); }
.summary-item--error strong { color: var(--el-color-danger-dark-2); }
.summary-item--resolved strong { color: var(--el-color-success-dark-2); }
.filters {
  display: grid;
  grid-template-columns: minmax(0, 360px) 132px 132px max-content max-content;
  justify-content: start;
}
.filters > * { min-width: 0; }
.notice { margin: 0; color: var(--el-text-color-regular); font-size: 13px; line-height: 1.5; }
.load-error { margin-bottom: 14px; }
.alert-title { overflow: hidden; color: var(--el-text-color-primary); font-weight: 600; text-overflow: ellipsis; white-space: nowrap; }
.alert-meta { margin-top: 3px; color: var(--el-text-color-regular); font-size: 12px; }
:deep(.alert-row--task) { cursor: pointer; }
:deep(.alert-row--task:hover > td.el-table__cell) { background: var(--el-color-primary-light-9, #ecf5ff) !important; }
.detail-block { margin-top: 16px; }
.detail-label { margin-bottom: 8px; font-weight: 600; }
.detail-block pre { max-height: 260px; margin: 0; overflow: auto; padding: 12px; border: 1px solid var(--el-border-color, #e5e7eb); border-radius: 4px; background: var(--el-fill-color-light); font: inherit; line-height: 1.6; white-space: pre-wrap; overflow-wrap: anywhere; }
@container (max-width: 800px) {
  .filters { grid-template-columns: repeat(2, minmax(0, 1fr)) max-content; gap: 8px; }
  .filters .el-input { grid-column: span 2; }
  .query-actions { grid-area: 1 / 3; }
}
@container (max-width: 620px) {
  .summary-grid { padding-block: 12px; }
  .summary-item { flex-direction: column; gap: 4px; font-size: 12px; }
  .summary-item strong { font-size: 16px; }
  .query-actions { gap: 6px; }
  .filters :deep(.el-button:not(.is-link)) { padding-inline: 8px; }
  .filters :deep(.el-select__wrapper) { padding-inline: 6px; gap: 2px; }
}
@media (max-width: 900px) {
  .alert-title { white-space: normal; overflow-wrap: anywhere; }
  .table-panel :deep(.cell .el-button) { margin: 0; min-height: 36px; width: 100%; }
  :deep(.alert-detail-dialog .el-descriptions__content) { overflow-wrap: anywhere; }
}
</style>
