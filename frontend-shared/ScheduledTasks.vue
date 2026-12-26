<template>
  <section class="schedules" :class="{ compact, 'desk-schedules': !mobile }">
    <header>
      <div v-if="mobile">
        <span class="subtle">北京时间 · UTC+8</span>
      </div>
      <Teleport :to="heading" :disabled="!heading">
        <request-button v-if="!mobile" :icon="Refresh" :loading="loading" :disabled="busy" @click="refresh">刷新</request-button>
        <request-button type="primary" :icon="Plus" :disabled="busy || !!error || !channels.length" @click="createTask()">
          新增定时任务
        </request-button>
      </Teleport>
    </header>
    <el-alert v-if="error" type="error" show-icon :title="error" :closable="false">
      <request-button link type="primary" :disabled="busy" @click="refresh">重新加载</request-button>
    </el-alert>
    <div v-else v-loading="loading" class="schedule-list">
      <el-alert v-if="receiptWarning" :title="receiptWarning" type="warning" show-icon :closable="false">
        <request-button link type="primary" :disabled="busy" @click="refresh">查询结果</request-button>
      </el-alert>
      <el-alert v-if="!loading && !channels.length" type="warning" :closable="false" show-icon
        title="暂无可用频道，请先在「我的频道」启用目标频道并绑定可发帖的 Bot。" />
      <div v-if="rows.length" class="filters" :class="{ 'desk-tools': !mobile, 'with-source': canClone }"
        role="search" aria-label="定时任务筛选">
        <TableSearch v-model="keyword" placeholder="搜索频道、文案、视频或帖子链接" label="搜索定时任务" />
        <el-select v-if="canClone" v-model="source" aria-label="内容来源" placeholder="全部来源" clearable>
          <el-option label="自编消息" value="manual" />
          <el-option label="单条克隆" value="clone" />
        </el-select>
        <el-select v-model="status" aria-label="任务状态" placeholder="全部状态" clearable>
          <el-option v-for="(item, key) in states" :key="key" :value="key" :label="item.label" />
        </el-select>
        <request-button :disabled="!keyword && !source && !status" @click="reset">重置</request-button>
        <span v-if="mobile" class="subtle" role="status">共 {{ filteredRows.length }} 条</span>
      </div>
      <el-empty v-if="!loading && !filteredRows.length" :image-size="84" :description="emptyText" />
      <template v-else-if="compact">
        <article v-for="row in pageRows" :key="row.id">
          <div class="identity">
            <strong>{{ row.channel_title }}</strong>
            <el-tag :type="states[row.status].type">{{ states[row.status].label }}</el-tag>
          </div>
          <div class="message"><span class="kind">{{ row.kind }}</span>{{ row.summary }}</div>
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
      <el-table v-else-if="pageRows.length" :data="pageRows" row-key="id" max-height="560" class="desk-table">
        <el-table-column prop="channel_title" label="目标频道" min-width="154" show-overflow-tooltip>
          <template #default="{ row }">
            <div class="task-identity">
              <span class="desk-identity" :style="channelAvatarStyle({ id: row.my_channel_id })" aria-hidden="true">{{ channelInitial({ title: row.channel_title }) }}</span>
              <strong class="task-name" :title="row.channel_title">{{ row.channel_title }}</strong>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="内容" min-width="176" show-overflow-tooltip>
          <template #default="{ row }">
            <div class="subtle">{{ row.kind }}</div>
            <div class="summary">{{ row.summary }}</div>
          </template>
        </el-table-column>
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
      <div :class="{ 'desk-pager': !mobile }">
        <span v-if="!mobile" class="subtle" role="status">共 {{ filteredRows.length }} 条 · 北京时间 UTC+8</span>
        <el-pagination v-if="filteredRows.length > pageSize" v-model:current-page="page"
          layout="prev, pager, next" :pager-count="5" :total="filteredRows.length" :page-size="pageSize" />
      </div>
    </div>
    <ScheduledTaskEditor ref="editor" :api="api" :channels="channels" :mobile="mobile" :refresh="refresh"
      :can-clone="canClone" :request-scope="requestScope" :douyin-api="douyinApi" @saved="notify" />
  </section>
</template>

<script setup>
import { computed, inject, onMounted, onUnmounted, ref, watch } from "vue"
import { channelAvatarStyle, channelInitial } from "./channelCard.mjs"
import { Plus, Refresh } from "@element-plus/icons-vue"
import { ElMessage, ElMessageBox } from "element-plus"
import { searchRows } from "./search.mjs"
import { intervalLabel, scheduleError, scheduleRows } from "./scheduledTasks.mjs"
import { receiptText, scheduleConfirmation } from "./scheduledSubmission.mjs"
import ScheduledTaskEditor from "./ScheduledTaskEditor.vue"

const props = defineProps({
  api: { type: Object, required: true },
  mobile: Boolean,
  canClone: Boolean,
  douyinApi: Object,
})
const heading = inject("taskHeadingActions", null)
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
const requestScope = ref("")
const receiptWarning = ref("")
const channels = ref([])
const rows = ref([])
const keyword = ref("")
const status = ref("")
const source = ref("")
const page = ref(1)
const pageSize = 10
let feedback
let statusTimer
function notify(message, type = "success") {
  feedback?.close()
  feedback = ElMessage({ message, type, duration: type === "error" ? 4800 : 1900 })
}
let pendingList
async function createTask(channelId) {
  await pendingList
  if (!editor.value) return
  if (acting.value) return notify("请等待当前操作完成", "info")
  if (error.value || !channels.value.length) {
    notify(error.value || "请先在「我的频道」启用目标频道并绑定可发帖的 Bot", "warning")
    return
  }
  if (channelId && !channels.value.some(item => item.id === channelId)) {
    notify("该频道不可用，请先检查频道状态和 Bot 发帖权限", "warning")
    return
  }
  editor.value.open(null, channelId)
}
const filteredRows = computed(() => {
  const selected = rows.value.filter(row =>
    (!row.clone || props.canClone) &&
    (!status.value || row.status === status.value) &&
    (!source.value || !!row.clone === (source.value === "clone")))
  return searchRows(selected, keyword.value, ["channel_title", "kind", "summary", "buttons"], row => [row.video?.name])
})
const pageRows = computed(() => filteredRows.value.slice((page.value - 1) * pageSize, page.value * pageSize))
const emptyText = computed(() => rows.value.length ? "未找到符合条件的任务，请调整筛选条件。" :
  !channels.value.length ? "频道配置完成后，点击刷新即可新增任务。" :
  "暂无定时任务，点击「新增定时任务」开始创建。")

watch([keyword, source, status], () => { page.value = 1 })
watch(() => filteredRows.value.length, count => {
  page.value = Math.min(page.value, Math.ceil(count / pageSize) || 1)
})
function reset() {
  keyword.value = ""
  status.value = ""
  source.value = ""
}
function frequency(row) {
  if (row.send_now) return "立即发送 · 仅一次"
  if (row.repeat === "interval") return intervalLabel(row.interval_minutes) + "一次"
  return (row.repeat === "daily" ? "每天" : row.schedule_date) + " " + row.send_time
}
function lastRun(row) {
  const label = { sent: "已发送", filtered: "已按规则过滤", failed: "失败", missed: "错过" }[row.last_status]
  return [label + " " + (row.last_run_at || ""), row.last_media_result].filter(Boolean).join(" · ")
}

function refresh(options) {
  if (!pendingList) pendingList = loadList(options).finally(() => { pendingList = null })
  return pendingList
}
async function recoverReceipt() {
  if (editor.value?.visible || !props.canClone) return
  const confirmation = scheduleConfirmation(requestScope.value)
  const id = confirmation.pending()
  receiptWarning.value = ""
  if (!id) return
  try {
    const { data: { item } } = await props.api.receipt(id)
    if (item) {
      confirmation.clear(id)
      notify("已核对上次确认 · " + receiptText(item), "info")
      return
    }
  } catch (e) {
    if (e.response?.headers?.["x-schedule-conflict"] === "deleted") {
      confirmation.clear(id)
      notify(scheduleError(e), "warning")
      return
    }
  }
  receiptWarning.value = "上次立即发送结果待确认。请先查询结果，再次提交将复用上次编号。"
}

async function loadList({ background = false } = {}) {
  loading.value = true
  error.value = ""
  try {
    const { data } = await props.api.list()
    rows.value = scheduleRows(data.items, data.channels, props.canClone)
    channels.value = data.channels
    requestScope.value = data.request_scope
    if (!background) await recoverReceipt()
    return data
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
  if (action === "编辑" || action === "重新安排") return editor.value.open(row)
  acting.value = true
  try {
    if (action === "恢复" && row.send_now) {
      await ElMessageBox.confirm('恢复后将立即向「' + row.channel_title + '」发送一次。', "恢复单条克隆", {
        type: "warning", confirmButtonText: "确认发送", cancelButtonText: "取消",
      })
    } else if (action !== "恢复") {
      const hint = action === "删除" ? "删除后无法恢复，已发出的消息不会撤回。" : "暂停期间不会发送消息。"
      await ElMessageBox.confirm(`确认${action}「${row.channel_title}」的定时任务（${row.kind}）？${hint}`, action + "任务", {
        type: "warning", confirmButtonText: "确认" + action, cancelButtonText: "取消",
      })
    }
    if (action === "删除") await props.api.remove(row.id)
    else await props.api.setEnabled(row.id, action === "恢复", row.revision)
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
defineExpose({ refresh, createTask })
</script>

<style scoped>
.schedules { min-width: 0; }
header, .filters, .identity, .actions { display: flex; align-items: center; gap: 10px; }
header { margin-bottom: 16px; }
header > div { flex: 1; }
header .el-button, .actions .el-button { margin: 0; }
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
.kind { margin-right: 8px; color: var(--el-color-primary-dark-2); font-size: var(--el-font-size-small); }
.summary { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.message { margin-top: 8px; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.actions { margin-top: 12px; }
.actions .el-button { flex: 1; min-height: 40px; }
.compact .schedule-list { padding: 12px; }
.compact header { margin-bottom: 12px; }
.compact header .el-button, .compact .filters .el-button,
.compact .filters :deep(.el-input__wrapper), .compact .filters :deep(.el-select__wrapper) { min-height: 40px; }
@media (max-width: 600px) {
  header { gap: 6px; flex-wrap: wrap; }
  header > div { min-width: max-content; }
  header .el-button { padding-inline: 10px; }
  .filters { gap: 8px 6px; }
  .filters .table-search { flex-basis: 100%; }
  .filters .el-select { flex: 1; width: 0; min-width: 106px; }
  .filters :deep(.el-select__wrapper) { padding-inline: 8px; gap: 4px; }
  .filters .el-button { padding-inline: 8px; }
  .el-pagination { justify-content: center; }
}

.desk-schedules > header { display: contents; }
.desk-schedules .schedule-list {
  padding: 0;
  border: 0;
  border-radius: 0;
}
.desk-schedules .filters {
  display: grid;
  grid-template-columns: minmax(0, 360px) 144px auto;
  justify-content: start;
  margin: 0;
}
.desk-schedules .filters.with-source {
  grid-template-columns: minmax(0, 360px) 144px 144px auto;
}
.desk-schedules .filters .el-select { width: 100%; min-width: 0; }
.desk-schedules article { padding: 14px 20px; }
.desk-schedules .desk-pager > span { margin-right: auto; }
.desk-schedules .el-pagination { margin: 0; }
@media (max-width: 900px) {
  .desk-schedules article { padding-inline: 12px; }
}
@media (max-width: 640px) {
  .desk-schedules .filters { grid-template-columns: minmax(0, 1fr) auto; }
  .desk-schedules .filters.with-source { grid-template-columns: repeat(2, minmax(0, 1fr)) auto; }
  .desk-schedules .filters .table-search { grid-column: 1 / -1; }
  .desk-schedules .desk-pager > span { margin-right: 0; }
}
</style>
