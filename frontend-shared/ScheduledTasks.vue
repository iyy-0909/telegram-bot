<template>
  <section class="schedules" :class="{ compact }">
    <header>
      <div>
        <h2 v-if="!mobile">定时任务</h2>
        <span class="subtle">北京时间 · UTC+8</span>
      </div>
      <request-button v-if="!mobile" :icon="Refresh" :loading="loading" :disabled="busy" @click="refresh">刷新</request-button>
      <request-button type="primary" plain :disabled="busy || !channels.length || !!error"
        @click="edit(null, true)">单条克隆</request-button>
      <request-button type="primary" :icon="Plus" :disabled="busy || !channels.length || !!error"
        @click="edit()">新增任务</request-button>
    </header>
    <el-alert v-if="error" type="error" show-icon :title="error" :closable="false">
      <request-button link type="primary" :disabled="busy" @click="refresh">重新加载</request-button>
    </el-alert>
    <div v-else v-loading="loading" class="schedule-list">
      <el-alert v-if="!loading && !channels.length" type="warning" :closable="false" show-icon
        title="暂无可用频道，请先在「我的频道」启用目标频道并绑定可发帖的 Bot。" />
      <div v-if="rows.length" class="filters">
        <TableSearch v-model="keyword" placeholder="搜索频道、帖子链接或消息" label="搜索定时任务" />
        <el-select v-model="status" aria-label="任务状态" placeholder="全部状态" clearable>
          <el-option v-for="(item, key) in states" :key="key" :value="key" :label="item.label" />
        </el-select>
        <request-button :disabled="!keyword && !status" @click="reset">重置</request-button>
        <span class="subtle" role="status">共 {{ filteredRows.length }} 条</span>
      </div>
      <el-empty v-if="!loading && !filteredRows.length" :image-size="84" :description="emptyText" />
      <template v-else-if="compact">
        <article v-for="row in pageRows" :key="row.id">
          <div class="identity">
            <strong>{{ row.channel_title }}</strong>
            <el-tag :type="states[row.status].type">{{ states[row.status].label }}</el-tag>
          </div>
          <div class="message">{{ row.summary }}</div>
          <p class="subtle">
            {{ frequency(row) }}
            <template v-if="row.end_time"> · 补发截止 {{ row.end_time }}</template>
            <template v-if="row.buttons.length"> · {{ row.buttons.length }} 个按钮</template>
          </p>
          <p v-if="row.next_run_at">下次发送 <b>{{ row.next_run_at }}</b></p>
          <p v-if="row.last_status" class="subtle">{{ lastRun(row) }}</p>
          <p v-if="row.last_error" class="failure">{{ row.last_error }}</p>
          <div class="actions">
            <request-button v-for="action in actions(row)" :key="action" :type="action === '删除' ? 'danger' : 'primary'"
              plain :disabled="busy || row.status === 'sending'" @click="perform(row, action)">{{ action }}</request-button>
          </div>
        </article>
      </template>
      <el-table v-else-if="pageRows.length" :data="pageRows" row-key="id" max-height="560" border>
        <el-table-column prop="channel_title" label="目标频道" min-width="128" show-overflow-tooltip />
        <el-table-column prop="summary" label="消息内容 / 源帖子" min-width="148" show-overflow-tooltip />
        <el-table-column label="按钮" width="62" align="center">
          <template #default="{ row }">{{ row.buttons.length || '—' }}</template>
        </el-table-column>
        <el-table-column label="发送计划" width="180">
          <template #default="{ row }">
            {{ frequency(row) }}
            <div v-if="row.end_time" class="subtle">补发截止 {{ row.end_time }}</div>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="88" align="center">
          <template #default="{ row }">
            <el-tag :type="states[row.status].type">{{ states[row.status].label }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="下次发送 / 上次结果" min-width="190">
          <template #default="{ row }">
            {{ row.next_run_at || '—' }}
            <el-tooltip v-if="row.last_status" :content="row.last_error || lastRun(row)" placement="top">
              <div class="subtle" :class="{ failure: row.last_error }">{{ lastRun(row) }}</div>
            </el-tooltip>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="174" fixed="right" align="center">
          <template #default="{ row }">
            <request-button v-for="action in actions(row)" :key="action" :type="action === '删除' ? 'danger' : 'primary'"
              link :disabled="busy || row.status === 'sending'" @click="perform(row, action)">{{ action }}</request-button>
          </template>
        </el-table-column>
      </el-table>
      <el-pagination v-if="filteredRows.length > pageSize" v-model:current-page="page"
        layout="prev, pager, next" :pager-count="5" :total="filteredRows.length" :page-size="pageSize" />
    </div>
    <ScheduledTaskEditor ref="editor" :api="api" :channels="channels" :mobile="mobile" :refresh="refresh" @saved="notify" />
  </section>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from "vue"
import { Plus, Refresh } from "@element-plus/icons-vue"
import { ElMessage, ElMessageBox } from "element-plus"
import { searchRows } from "./search.mjs"
import { intervalLabel, scheduleError } from "./scheduledTasks.mjs"
import ScheduledTaskEditor from "./ScheduledTaskEditor.vue"

const props = defineProps({ api: { type: Object, required: true }, mobile: Boolean })
const states = {
  pending: { label: "待发送", type: "primary" },
  paused: { label: "已暂停", type: "info" },
  sending: { label: "发送中", type: "warning" },
  completed: { label: "已完成", type: "success" },
  failed: { label: "失败", type: "danger" },
  missed: { label: "已错过", type: "warning" },
}
const media = window.matchMedia("(max-width: 1250px)")
const narrow = ref(media.matches)
const compact = computed(() => props.mobile || narrow.value)
const updateWidth = () => { narrow.value = media.matches }
const editor = ref()
const loading = ref(false)
const acting = ref(false)
const busy = computed(() => loading.value || acting.value)
const error = ref("")
const channels = ref([])
const rows = ref([])
const keyword = ref("")
const status = ref("")
const page = ref(1)
const pageSize = 10
let feedback
let statusTimer
function notify(message, type = "success") {
  feedback?.close()
  feedback = ElMessage({ message, type, duration: type === "error" ? 4800 : 1900 })
}
async function edit(row, clone = false) {
  feedback?.close()
  if (!clone && !row?.clone) return editor.value.open(row)
  acting.value = true
  try {
    const { data } = await props.api.cloneOptions()
    editor.value.open(row, data)
  } catch (e) {
    notify(scheduleError(e), "error")
  } finally {
    acting.value = false
  }
}
const filteredRows = computed(() => {
  const selected = status.value ? rows.value.filter(row => row.status === status.value) : rows.value
  return searchRows(selected, keyword.value, ["channel_title", "summary", "buttons"])
})
const pageRows = computed(() => filteredRows.value.slice((page.value - 1) * pageSize, page.value * pageSize))
const emptyText = computed(() => rows.value.length ? "未找到符合条件的任务，请调整筛选条件。" :
  channels.value.length ? "暂无定时任务，点击「新增任务」设置发送频率和时间。" : "频道配置完成后，点击刷新即可新增任务。")

watch([keyword, status], () => { page.value = 1 })
watch(() => filteredRows.value.length, count => {
  page.value = Math.min(page.value, Math.ceil(count / pageSize) || 1)
})
function reset() {
  keyword.value = ""
  status.value = ""
}
function frequency(row) {
  if (row.repeat === "interval") return intervalLabel(row.interval_minutes) + "一次"
  return (row.repeat === "daily" ? "每天" : row.schedule_date) + " " + row.send_time
}
function lastRun(row) {
  const label = { sent: "已发送", filtered: "已按规则过滤", failed: "失败", missed: "错过" }[row.last_status]
  return label + " " + (row.last_run_at || "")
}

async function refresh({ background = false } = {}) {
  if (loading.value) return
  loading.value = true
  error.value = ""
  try {
    const { data } = await props.api.list()
    const names = new Map(data.channels.map(c => [c.id, c.title || c.username || c.chat_id]))
    rows.value = data.items.map(row => {
      if (!row.clone) return { ...row, summary: row.content }
      return {
        ...row,
        summary: ["单条克隆", row.clone.name, row.clone.source_url].filter(Boolean).join(" · "),
        channel_title: [row.channel_title, ...row.clone.additional_channel_ids.map(id => names.get(id) || "频道不可用")].join("、"),
      }
    })
    channels.value = data.channels
  } catch (e) {
    if (background && ![401, 403].includes(e.response?.status)) return
    error.value = scheduleError(e)
    rows.value = []
    channels.value = []
  } finally {
    loading.value = false
  }
}
// Only re-read the list when a visible page has a pending result to display.
function checkDue() {
  if (document.hidden || busy.value || editor.value?.visible) return
  const due = rows.value.some(row => row.status === "sending" || (
    row.status === "pending" && row.next_run_at &&
    Date.parse(row.next_run_at.replace(" ", "T") + "+08:00") <= Date.now()
  ))
  if (due) refresh({ background: true })
}
function actions(row) {
  if (row.status === "pending") return ["编辑", "暂停", "删除"]
  if (row.status === "paused") return ["编辑", "恢复", "删除"]
  if (row.status === "sending") return ["编辑", "删除"]
  return ["重新安排", "删除"]
}
async function perform(row, action) {
  if (busy.value || row.status === "sending") return
  if (action === "编辑" || action === "重新安排") return edit(row)
  acting.value = true
  try {
    if (action !== "恢复") {
      const hint = action === "删除" ? "删除后无法恢复，已发出的消息不会撤回。" : "暂停期间不会发送消息。"
      await ElMessageBox.confirm(`确认${action}「${row.channel_title}」的定时任务？${hint}`, action + "任务", {
        type: "warning", confirmButtonText: "确认" + action, cancelButtonText: "取消",
      })
    }
    if (action === "删除") await props.api.remove(row.id)
    else await props.api.setEnabled(row.id, action === "恢复")
    notify("任务已" + action)
    await refresh()
  } catch (e) {
    if (e === "cancel" || e === "close") return
    notify(scheduleError(e), "error")
    if ([404, 409].includes(e.response?.status)) await refresh()
  } finally {
    acting.value = false
  }
}

onMounted(() => {
  media.addEventListener("change", updateWidth)
  refresh()
  statusTimer = window.setInterval(checkDue, 6000)
})
onUnmounted(() => {
  media.removeEventListener("change", updateWidth)
  window.clearInterval(statusTimer)
})
defineExpose({ refresh })
</script>

<style scoped>
.schedules { min-width: 0; }
header, .filters, .identity, .actions { display: flex; align-items: center; gap: 10px; }
header { margin-bottom: 16px; }
header > div { flex: 1; }
header .el-button, .actions .el-button { margin: 0; }
h2 { margin: 0 0 3px; font-size: 19px; }
.subtle { color: var(--el-text-color-regular); font-size: var(--el-font-size-small); }
.failure { color: var(--el-color-danger-dark-2); }
.schedule-list {
  padding: 16px; min-height: 150px; background: var(--el-bg-color);
  border: 1px solid var(--el-border-color-light); border-radius: var(--el-border-radius-base);
}
.filters { flex-wrap: wrap; margin-bottom: 14px; }
.el-alert + .filters { margin-top: 14px; }
.filters .table-search { flex: 0 1 360px; margin-bottom: 0; }
.filters .el-select { width: 124px; }
.filters .subtle { margin-left: auto; }
.el-pagination { justify-content: flex-end; margin-top: 12px; }
article { padding: 14px 0; border-top: 1px solid var(--el-border-color-light); overflow-wrap: anywhere; }
article:last-child { padding-bottom: 0; }
.identity { justify-content: space-between; }
.identity .el-tag { flex-shrink: 0; }
article p { margin: 6px 0 0; }
.message { margin-top: 8px; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.actions { margin-top: 12px; }
.actions .el-button { flex: 1; min-height: 40px; }
.compact .schedule-list { padding: 12px; }
.compact header { margin-bottom: 12px; }
.compact header .el-button, .compact .filters .el-button,
.compact .filters :deep(.el-input__wrapper), .compact .filters :deep(.el-select__wrapper) { min-height: 40px; }
@media (max-width: 600px) {
  header { gap: 6px; flex-wrap: wrap; }
  header > div { flex-basis: 100%; }
  header .el-button { padding-inline: 10px; }
  h2 { font-size: 17px; }
  .filters .table-search { flex-basis: 100%; }
  .el-pagination { justify-content: center; }
}
</style>
