<template>
  <section ref="root" class="history-query" :class="{ 'desk-history': desktop }" :aria-label="title">
    <el-card shadow="never" class="history-panel">
      <header>
        <h3>{{ title }}</h3>
        <span>至少填写一项条件，按北京时间查询。</span>
      </header>
      <el-form class="history-fields" :class="{ 'desk-tools': desktop }" label-position="top" @submit.prevent>
        <el-form-item label="任务" class="history-task">
          <el-select v-model="filters.task_id" clearable filterable
            :placeholder="desktop ? '选择任务' : '选择任务或搜索编号'" title="选择任务或搜索编号">
            <el-option v-for="task in tasks" :key="task.id" :value="task.id" :label="'#' + task.id + ' ' + (task.name || task.source_channel || '')" />
          </el-select>
        </el-form-item>
        <el-form-item label="关键词" class="history-keyword">
          <el-input v-model="filters.keyword" maxlength="120" clearable
            :placeholder="desktop ? '关键词' : '任务名、频道、消息或错误'" title="任务名、频道、消息或错误" @keydown.enter="onEnter" />
        </el-form-item>
        <el-form-item label="执行结果" class="history-result">
          <el-select v-model="filters.event_type" clearable :placeholder="desktop ? '执行结果' : '选择结果'">
            <el-option v-for="key in kinds" :key="key" :value="key" :label="labels[key]" />
          </el-select>
        </el-form-item>
        <el-form-item label="执行日期" class="history-day">
          <el-date-picker v-model="filters.day" type="date" value-format="YYYY-MM-DD" :placeholder="desktop ? '执行日期' : '选择日期'" :editable="false" />
        </el-form-item>
        <div class="history-actions">
          <request-button type="primary" :icon="Search" :disabled="!ready" :loading="loading" @click="search(1)">查询</request-button>
          <request-button :disabled="!ready && !filters.keyword && !loading" @click="reset">重置</request-button>
        </div>
      </el-form>
      <el-alert v-if="error" type="error" show-icon :closable="false" :title="error" />
      <div v-else-if="loading" class="history-hint" role="status">
        <el-icon class="is-loading"><Loading /></el-icon> 正在查询执行记录…
      </div>
      <div v-else-if="!result" class="history-hint" role="status">
        <el-icon><Search /></el-icon>{{ ready ? '点击“查询”查看匹配的执行记录' : '选择任务、结果、日期或输入关键词后查询' }}
      </div>
      <el-empty v-else-if="!result.events.length" :image-size="64" description="未找到匹配的执行记录，请调整查询条件。" />
      <template v-else>
        <div class="history-summary" role="status">共 {{ result.total }} 条记录，按时间从新到旧排列</div>
        <CloneReceiptReview v-if="type === 'clone' && reviewReceipt && pendingReceipts.length"
          :rows="pendingReceipts" :save="reviewReceipt" @resolved="search(1)" />
        <slot :rows="result.events" />
        <el-pagination
          v-if="result.total > pageSize" :class="{ 'desk-pager': desktop }" small background layout="prev, pager, next"
          :pager-count="5" :current-page="result.page" :page-size="pageSize" :total="result.total"
          @current-change="search"
        />
      </template>
    </el-card>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, reactive, ref, watch } from "vue"
import { Loading, Search } from "@element-plus/icons-vue"
import CloneReceiptReview from "./CloneReceiptReview.vue"

const props = defineProps({
  desktop: Boolean,
  type: { type: String, required: true },
  tasks: { type: Array, required: true },
  initialTaskId: { type: Number, default: null },
  fetchEvents: { type: Function, required: true },
  reviewReceipt: Function,
})
const title = computed(() => props.type === "listener" ? "监听执行记录" : "克隆执行记录")
const labels = {
  success: "成功", failed: "失败", filtered: "过滤", empty: "空内容", deduped: "去重",
  unconfirmed: "待核对",
  skipped: "跳过", received: "收到", prepared: "准备完成", sending: "发送中",
  disabled: "已禁用", account_error: "账号异常", bot_error: "Bot 异常", permission_error: "权限异常", error: "异常",
}
const kinds = computed(() => Object.keys(labels).filter(key => key !== "unconfirmed" || props.type === "clone"))
const root = ref(null)
const pageSize = 20
const filters = reactive({ task_id: props.initialTaskId, keyword: "", event_type: "", day: null })
const ready = computed(() => Boolean(filters.task_id || filters.keyword.trim() || filters.event_type || filters.day))
const result = ref(null)
const loading = ref(false)
const pendingReceipts = computed(() => (result.value?.events || []).filter(row =>
  row.review_version && row.event_type === "unconfirmed" && row.task_id))
const error = ref("")
let pending

function invalidate() {
  pending?.abort()
  pending = null
  result.value = null
  loading.value = false
  error.value = ""
}
watch(filters, invalidate, { flush: "sync" })
onBeforeUnmount(invalidate)

function reset() {
  Object.assign(filters, { task_id: null, keyword: "", event_type: "", day: null })
  invalidate()
}

function onEnter(event) {
  if (!event.isComposing && event.keyCode !== 229) {
    event.preventDefault()
    search(1)
  }
}

async function search(page) {
  if (!ready.value || loading.value) return
  const controller = new AbortController()
  pending = controller
  loading.value = true
  error.value = ""
  result.value = null
  const params = { page, limit: pageSize }
  for (const [key, value] of Object.entries(filters)) {
    const trimmed = typeof value === "string" ? value.trim() : value
    if (trimmed) params[key] = trimmed
  }
  try {
    const { data } = await props.fetchEvents(params, controller.signal)
    if (pending !== controller) return
    if (!Array.isArray(data?.events) || !Number.isInteger(data.total)) throw new Error()
    result.value = data
    if (root.value?.getBoundingClientRect().top < 0) root.value.scrollIntoView({ block: "start" })
  } catch (err) {
    if (pending !== controller || err?.code === "ERR_CANCELED") return
    const status = err?.response?.status
    const detail = err?.response?.data?.detail
    if (status === 403) error.value = "当前账号没有查询该任务记录的权限。"
    else if (status === 422) error.value = "查询条件有误，请检查任务编号、日期和关键词。"
    else error.value = typeof detail === "string" ? detail : "查询失败，请检查网络后重新查询。"
  } finally {
    if (pending === controller) {
      pending = null
      loading.value = false
    }
  }
}
</script>

<style scoped>
.history-query { min-width: 0; scroll-margin-top: 108px; container-type: inline-size; }
.history-panel { border-radius: 8px; }
.history-panel :deep(.el-card__body) { padding: 18px; }
header { display: flex; align-items: baseline; gap: 6px 14px; flex-wrap: wrap; }
h3 { font-size: 16px; line-height: 24px; margin: 0; color: var(--el-text-color-primary); }
header span, .history-summary { font-size: 13px; color: var(--el-text-color-regular); }
.history-fields {
  display: grid;
  grid-template-columns: minmax(160px, 1fr) minmax(208px, 1.4fr) minmax(120px, .7fr) 160px auto;
  align-items: end;
  gap: 12px;
  margin: 16px 0;
}
.history-fields :deep(.el-form-item) { min-width: 0; margin: 0; }
.history-fields :deep(.el-form-item__label) { margin: 0 0 5px; font-size: 13px; }
.history-fields :deep(.el-date-editor), .history-fields :deep(.el-select) { width: 100%; min-width: 0; }
.history-actions { display: flex; }
.history-hint, .history-summary { border-top: 1px solid var(--el-border-color-lighter); }
.history-hint { display: flex; justify-content: center; align-items: center; gap: 8px; padding: 44px 0 30px; font-size: 14px; color: var(--el-text-color-regular); }
.history-summary { padding: 14px 0; }
.el-pagination { margin-top: 14px; justify-content: flex-end; }
@container (max-width: 910px) {
  .history-fields { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .history-actions { grid-column: 1 / -1; }
}
@container (max-width: 530px) {
  .history-panel :deep(.el-card__body) { padding: 12px; }
  .history-fields { gap: 10px; margin: 12px 0; }
  .history-query:not(.desk-history) :is(.history-fields .el-form-item:first-child, .history-keyword) { grid-column: 1 / -1; }
  .history-actions > * { flex: 1; min-height: 38px; }
  .history-hint { padding: 24px 0 12px; font-size: 13px; }
  .el-pagination { justify-content: center; }
  .el-pagination :deep(.el-pager li) { margin: 0 1px; }
}

.desk-history .history-panel { border: 0; border-radius: 0; }
.desk-history .history-panel :deep(.el-card__body) { padding: 0; }
.desk-history header { padding: 16px 20px 0; }
.desk-history .history-fields {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.3fr) 140px 166px auto auto;
  grid-template-areas: "task keyword result day query reset";
  gap: 10px;
  margin: 0;
}
.desk-history .history-task { grid-area: task; }
.desk-history .history-keyword { grid-area: keyword; }
.desk-history .history-result { grid-area: result; }
.desk-history .history-day { grid-area: day; }
.desk-history .history-actions { display: contents; }
.desk-history .history-actions .el-button { margin: 0; }
.desk-history .history-actions > :first-child { grid-area: query; }
.desk-history .history-actions > :last-child { grid-area: reset; }
.desk-history .history-fields :deep(.el-form-item__label) {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
}
.desk-history .history-fields :deep(.el-form-item__content) { min-width: 0; }
.desk-history .history-day :deep(.el-date-editor) { height: auto; }
.desk-history .history-summary { padding: 12px 20px; }
.desk-history .history-hint { padding: 44px 12px; text-align: center; }
.desk-history .receipt-notice { margin: 0 20px 12px; }
.desk-history .el-pagination { margin: 0; }
@container (max-width: 910px) {
  .desk-history .history-fields {
    grid-template-columns: minmax(0, 1fr) minmax(0, 1.2fr) auto;
    grid-template-areas: "task keyword query" "result day reset";
  }
}
@container (max-width: 760px) {
  .desk-history header { padding: 12px 12px 0; gap: 4px 12px; }
  .desk-history .history-summary { padding-inline: 12px; }
  .desk-history .receipt-notice { margin-inline: 12px; }
  .desk-history .history-fields { gap: 8px; }
}
@container (max-width: 440px) {
  .desk-history .history-fields { gap: 6px; }
  .desk-history .history-fields :deep(.el-select__wrapper) { padding-inline: 6px; gap: 4px; }
  .desk-history .history-fields :deep(.el-input__wrapper) { padding-inline: 6px; }
  .desk-history .history-day :deep(.el-input__prefix) { display: none; }
  .desk-history .history-day :deep(.el-input__inner) { font-size: 13px; }
  .desk-history .history-actions .el-button { padding-inline: 6px; }
}
</style>
