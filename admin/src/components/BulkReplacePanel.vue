<template>
  <section class="page desk-page">
    <header class="page-header desk-heading">
      <h1>批量替换</h1>
    </header>

    <section class="panel-card desk-panel" aria-label="批量替换配置">
      <div class="result-header">
        <h2>扫描配置</h2>
        <p>仅扫描系统已保存的发送记录，可编辑频道历史消息的文本或媒体说明。</p>
      </div>
      <el-form :disabled="previewLoading || executeLoading" label-position="top" class="filter-form">
        <div class="form-grid">
          <el-form-item label="选择频道" class="channel-field" required :error="channelError">
            <ChannelSelect v-model="form.channel_ids" multiple value-key="id" placeholder="请选择一个或多个我的频道" />
          </el-form-item>
          <el-form-item label="操作类型" class="operation-field">
            <el-select v-model="form.action_type">
              <el-option label="替换内容" value="replace" />
              <el-option label="删除整条内容" value="delete_message" />
            </el-select>
          </el-form-item>
          <el-form-item label="扫描范围" class="scope-field">
            <el-button :icon="Filter" :title="scopeSummary" aria-haspopup="dialog" @click="openScope">
              {{ scopeSummary }}
            </el-button>
          </el-form-item>
          <el-form-item label="旧内容" class="old-field" required :error="oldTextError">
            <el-input v-model="form.old_text" clearable placeholder="输入要匹配的原文" />
          </el-form-item>
          <el-form-item label="新内容" class="new-field">
            <el-input v-model="form.new_text" clearable :disabled="form.action_type === 'delete_message'"
              :placeholder="form.action_type === 'delete_message' ? '匹配后将删除整条消息' : '留空仅移除匹配文字'" />
          </el-form-item>

          <div class="actions scan-actions">
            <request-button type="primary" :loading="previewLoading" @click="handlePreview">扫描预览</request-button>
            <request-button @click="resetForm">重置</request-button>
          </div>
        </div>
      </el-form>
    </section>

    <el-dialog v-model="scopeVisible" title="扫描范围" width="min(520px, calc(100vw - 24px))" align-center append-to-body>
      <el-form class="scan-scope" label-position="top" @submit.prevent>
        <el-form-item label="消息类型">
          <el-select v-model="draft.message_type">
            <el-option label="全部" value="all" />
            <el-option label="文本" value="text" />
            <el-option label="媒体说明" value="caption" />
          </el-select>
        </el-form-item>
        <el-form-item label="任务来源">
          <el-select v-model="draft.source_type">
            <el-option label="全部" value="all" />
            <el-option label="克隆发送" value="clone" />
            <el-option label="监听发送" value="listener" />
          </el-select>
        </el-form-item>
        <el-form-item label="时间范围" class="range-field">
          <el-date-picker
            v-model="draft.date_range"
            type="datetimerange"
            start-placeholder="开始时间"
            end-placeholder="结束时间"
            value-format="YYYY-MM-DDTHH:mm:ss"
            popper-class="bulk-time-range"
            clearable
          />
        </el-form-item>
        <el-form-item label="最大扫描数量" class="limit-field">
          <el-input-number v-model="draft.limit" :min="1" :max="5000" :step="100" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="scopeVisible = false">取消</el-button>
        <el-button type="primary" :disabled="!draft.limit" @click="applyScope">应用范围</el-button>
      </template>
    </el-dialog>

    <section class="panel-card desk-panel" aria-label="预览结果">
      <div class="result-header">
        <h2>预览结果</h2>
        <div class="result-stats">
          <el-tag size="small" type="success">已选 {{ selectedItems.length }} / 可编辑 {{ editableItems.length }}</el-tag>
          <el-tag size="small" type="info">命中 {{ previewItems.length }}</el-tag>
          <el-tag v-if="unavailableCount" size="small" type="warning">缺少正文 {{ unavailableCount }}</el-tag>
        </div>
        <div class="actions execute-actions">
          <request-button :disabled="previewLoading || !selectedItems.length" :loading="executeLoading" @click="handleExecute(true)">
            模拟执行
          </request-button>
          <request-button
            :type="form.action_type === 'delete_message' ? 'danger' : 'primary'"
            :disabled="previewLoading || !selectedItems.length"
            :loading="executeLoading"
            @click="handleExecute(false)"
          >
            {{ form.action_type === "delete_message" ? "删除所选" : "替换所选" }} ({{ selectedItems.length }})
          </request-button>
        </div>
      </div>

      <el-alert
        v-if="unavailableCount"
        type="warning"
        show-icon
        :closable="false"
        class="hint"
        title="部分记录缺少原文，无法安全替换，已跳过。"
      />

      <div class="desk-tools">
        <TableSearch v-model="previewKeyword" label="搜索预览结果" placeholder="搜索频道 / 消息ID / 正文 / 类型 / 状态"
          :disabled="executeLoading" :count="filteredPreviewItems.length" :total="previewItems.length" />
      </div>
      <el-table
        ref="previewTable"
        :data="filteredPreviewItems"
        @selection-change="rows => selection = rows"
        v-loading="previewLoading"
        class="desk-table"
        max-height="492"
        :empty-text="previewEmptyText"
      >
        <el-table-column type="selection" :selectable="row => row.can_edit && !executeLoading" width="48" />
        <el-table-column prop="source_type" label="来源" width="76" :formatter="sourceLabel" />
        <el-table-column prop="channel_title" label="频道" min-width="120" show-overflow-tooltip />
        <el-table-column prop="target_message_id" label="消息ID" width="86" show-overflow-tooltip />
        <el-table-column prop="message_type" label="类型" width="96" :formatter="messageLabel" />
        <el-table-column label="操作" width="100">
          <template #default="{ row }">
            <el-tag size="small" :type="row.action_type === 'delete_message' ? 'danger' : 'info'">
              {{ row.action_label || (row.action_type === "delete_message" ? "删除整条" : "替换") }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="替换前" min-width="185" show-overflow-tooltip>
          <template #default="{ row }">
            <span class="text-cell">{{ row.original_text }}</span>
          </template>
        </el-table-column>
        <el-table-column label="替换后" min-width="185" show-overflow-tooltip>
          <template #default="{ row }">
            <span class="text-cell">
              {{ row.action_type === "delete_message" ? "将删除整条内容" : row.replaced_text }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="130">
          <template #default="{ row }">
            <el-tag size="small" :type="row.can_edit ? 'success' : 'warning'">
              {{ row.can_edit ? "可编辑" : "不可编辑" }}
            </el-tag>
            <div v-if="row.reason" class="reason">{{ row.reason }}</div>
          </template>
        </el-table-column>
      </el-table>
    </section>

    <section v-if="jobResult" class="panel-card desk-panel" aria-label="执行结果">
      <div class="result-header">
        <h2>{{ jobResult.dryRun ? "模拟执行结果" : "执行结果" }} #{{ jobResult.id }}</h2>
        <div class="result-stats">
          <el-tag size="small" type="success">成功 {{ jobResult.success_count }}</el-tag>
          <el-tag size="small" type="danger">失败 {{ jobResult.failed_count }}</el-tag>
          <el-tag size="small" type="warning">跳过 {{ jobResult.skipped_count }}</el-tag>
        </div>
      </div>
      <div class="desk-tools">
        <TableSearch v-model="resultKeyword" label="搜索批量执行结果" placeholder="搜索消息ID / 来源 / 类型 / 状态 / 错误"
          :count="filteredResultItems.length" :total="jobResult.items?.length || 0" />
      </div>
      <el-table :data="filteredResultItems" class="desk-table" max-height="492" :empty-text="resultKeyword.trim() ? '没有匹配的执行结果，请调整或清空搜索。' : '暂无执行结果'">
        <el-table-column prop="source_type" label="来源" width="76" :formatter="sourceLabel" />
        <el-table-column prop="target_message_id" label="消息ID" width="86" show-overflow-tooltip />
        <el-table-column prop="message_type" label="类型" width="96" :formatter="messageLabel" />
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag size="small" :type="resultTagType(row.status)">{{ searchLabel(row.status) || row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="error_message" label="错误原因" min-width="240" show-overflow-tooltip />
      </el-table>
    </section>
  </section>
</template>

<script setup>
import { computed, reactive, ref, watch } from "vue"
import { ElMessage, ElMessageBox } from "element-plus"
import { Filter } from "@element-plus/icons-vue"
import ChannelSelect from "./ChannelSelect.vue"
import { executeBulkReplace, previewBulkReplace } from "../api/bulkReplace"
import { searchLabel, searchRows } from "../utils/search"

const defaultForm = () => ({
  channel_ids: [],
  old_text: "",
  new_text: "",
  action_type: "replace",
  message_type: "all",
  source_type: "all",
  date_range: [],
  limit: 500,
})

const form = reactive(defaultForm())
const scopeVisible = ref(false)
const draft = reactive({})
const scopeSummary = computed(() => [
  form.message_type === "all" ? "全部消息" : messageLabel(form),
  form.source_type === "all" ? "" : sourceLabel(form),
  form.date_range?.length ? "指定时段" : "",
  "最多 " + form.limit + " 条",
].filter(Boolean).join(" · "))

function openScope() {
  const { message_type, source_type, date_range, limit } = form
  Object.assign(draft, { message_type, source_type, date_range: date_range?.slice() ?? [], limit })
  scopeVisible.value = true
}

function applyScope() {
  Object.assign(form, draft)
  scopeVisible.value = false
}

const showValidation = ref(false)
const channelError = computed(() => showValidation.value && !form.channel_ids.length ? "请选择至少一个频道" : "")
const oldTextError = computed(() => showValidation.value && !form.old_text.trim() ? "旧内容不能为空" : "")
const previewItems = ref([])
const scanned = ref(false)
const unavailableCount = ref(0)
const previewLoading = ref(false)
const executeLoading = ref(false)
const jobResult = ref(null)
const previewKeyword = ref("")
const resultKeyword = ref("")
const filteredPreviewItems = computed(() => searchRows(previewItems.value, previewKeyword.value, "bulk", row => [messageLabel(row), row.can_edit ? '可编辑' : '不可编辑']))
const filteredResultItems = computed(() => searchRows(jobResult.value?.items, resultKeyword.value, "bulk", row => [messageLabel(row)]))
const previewEmptyText = computed(() => {
  if (!scanned.value) return "请选择频道并输入旧内容，点击「扫描预览」查看匹配消息。"
  if (previewKeyword.value.trim()) return "没有匹配的预览记录，请调整或清空搜索。"
  return "未找到匹配消息，请调整旧内容或扫描范围。"
})

const previewTable = ref(null)
const selection = ref([])
const editableItems = computed(() => filteredPreviewItems.value.filter(item => item.can_edit))
const selectedItems = computed(() => {
  const checked = new Set(selection.value)
  return editableItems.value.filter(item => checked.has(item))
})
let revision = 0

function clearSelection() {
  selection.value = []
  previewTable.value?.clearSelection()
}

function invalidatePreview() {
  revision++
  scanned.value = false
  clearSelection()
  previewItems.value = []
  unavailableCount.value = 0
}

watch(form, invalidatePreview, { deep: true, flush: "sync" })
watch(previewKeyword, clearSelection, { flush: "sync" })

function resetForm() {
  showValidation.value = false
  Object.assign(form, defaultForm())
  previewKeyword.value = ""
  resultKeyword.value = ""
  jobResult.value = null
}

function validateForm() {
  showValidation.value = true
  const message = channelError.value || oldTextError.value
  if (message) ElMessage.error(message)
  return !message
}

async function handlePreview(clearJob = true) {
  if (!validateForm()) {
    return
  }

  invalidatePreview()
  const requestRevision = revision
  previewLoading.value = true
  if (clearJob) {
    jobResult.value = null
  }

  try {
    const res = await previewBulkReplace({
      ...form,
      old_text: form.old_text,
      new_text: form.new_text,
      action_type: form.action_type,
    })
    if (requestRevision !== revision) return
    scanned.value = true
    previewItems.value = res.data.items || []
    unavailableCount.value = res.data.unavailable_count || 0
    ElMessage.success(`扫描完成，命中 ${previewItems.value.length} 条`)
  } catch (e) {
    ElMessage.error(e?.response?.data?.detail || "扫描失败")
  } finally {
    previewLoading.value = false
  }
}

async function handleExecute(dryRun) {
  const items = selectedItems.value
  if (!items.length || executeLoading.value || !validateForm()) return
  const version = revision
  const deleting = form.action_type === "delete_message"
  const action = deleting ? "删除整条消息，无法撤销" :
    form.new_text ? "替换为「" + form.new_text + "」" : "仅移除匹配文字，保留消息"
  if (!dryRun) {
    try {
      await ElMessageBox.confirm(
        "涉及 " + new Set(items.map(item => item.channel_id)).size + " 个频道、" + items.length +
        " 条消息。匹配「" + form.old_text + "」：" + action + "。",
        deleting ? "确认删除所选消息" : "确认批量替换",
        { type: "warning", confirmButtonText: deleting ? "确认删除" : "确认替换", cancelButtonText: "取消" }
      )
    } catch {
      return
    }
  }
  if (version !== revision || items !== selectedItems.value) {
    ElMessage.warning("预览或勾选已变化，请重新确认")
    return
  }
  executeLoading.value = true

  try {
    const res = await executeBulkReplace({
      records: items.map((item) => ({
        preview_id: item.preview_id,
        source_type: item.source_type,
        record_id: item.record_id,
        channel_id: item.channel_id,
      })),
      old_text: form.old_text,
      new_text: form.new_text,
      action_type: form.action_type,
      channel_ids: form.channel_ids,
      message_type: form.message_type,
      source_type: form.source_type,
      dry_run: dryRun,
    })
    jobResult.value = { ...res.data, dryRun }
    if (jobResult.value.failed_count) {
      ElMessage.warning(`成功 ${jobResult.value.success_count} 项，失败 ${jobResult.value.failed_count} 项，请核对执行结果`)
    } else {
      ElMessage.success(dryRun ? "模拟执行完成，未修改频道" : deleting ? "批量删除完成" : "批量替换完成")
    }
    if (!dryRun) await handlePreview(false)
  } catch (e) {
    if (!dryRun) invalidatePreview()
    ElMessage.error(e?.response?.data?.detail || "执行结果未知，请重新扫描确认")
  } finally {
    executeLoading.value = false
  }
}

function sourceLabel(row) {
  return { listener: "监听", clone: "克隆" }[row.source_type] || "其他"
}

function messageLabel(row) {
  return { text: "文本", caption: "媒体说明" }[row.message_type] || "其他"
}

function resultTagType(status) {
  if (status === "success") return "success"
  if (status === "failed") return "danger"
  if (status === "skipped") return "warning"
  return "info"
}
</script>

<style scoped>
.panel-card { container-type: inline-size; }
.actions,
.result-header,
.result-stats {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.actions :deep(.el-button) { margin: 0; height: 36px; }
.result-header {
  padding: 14px 20px;
  border-bottom: 1px solid var(--el-border-color-lighter);
}
.result-header h2 { margin: 0; font-size: 16px; color: var(--el-text-color-primary); }
.result-header p { margin: 0; color: var(--el-text-color-regular); font-size: 13px; }
.execute-actions { margin-left: auto; }
.filter-form { padding: 16px 20px 20px; }
.form-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(140px, 0.65fr) minmax(220px, 0.85fr);
  gap: 18px 16px;
}
.form-grid > * { min-width: 0; margin: 0; }
.scope-field :deep(.el-form-item__content) { min-width: 0; }
.scope-field .el-button { width: 100%; height: 36px; justify-content: flex-start; padding-inline: 10px; }
.scope-field :deep(.el-button span) { overflow: hidden; text-overflow: ellipsis; display: block; }
.scan-scope { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); column-gap: 12px; }
.scan-scope .range-field { grid-column: 1 / -1; }
.scan-scope :deep(.el-input-number), .scan-scope :deep(.el-date-editor) { min-width: 0; width: 100%; }
.form-grid :deep(.el-input__wrapper), .form-grid :deep(.el-select__wrapper) { min-height: 36px; }
.scan-actions { align-self: end; justify-content: flex-end; }
.panel-card :deep(.table-search) { margin: 0; }
.text-cell { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.reason { margin-top: 4px; font-size: 12px; color: var(--el-text-color-regular); overflow-wrap: anywhere; white-space: normal; }
@container (max-width: 840px) {
  .form-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .form-grid .channel-field, .form-grid .scan-actions { grid-column: 1 / -1; }
}
@container (max-width: 580px) {
  .result-header, .filter-form { padding: 12px; }
  .form-grid { gap: 18px 10px; }
  .form-grid > :is(.old-field, .new-field) { grid-column: 1 / -1; }
  .actions { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); width: 100%; margin-left: 0; }
  .actions :deep(.el-button) { min-height: 40px; min-width: 0; padding-inline: 6px; }
  .result-stats { gap: 6px; }
}
@media (max-width: 680px) {
  :global(.bulk-time-range .el-date-range-picker) { max-width: calc(100vw - 24px); overflow-x: auto; }
}
</style>
