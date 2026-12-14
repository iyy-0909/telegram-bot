<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h2>批量替换</h2>
        <p>基于系统已保存的发送记录，批量编辑频道历史消息里的文本或媒体说明。</p>
      </div>
    </div>

    <el-card class="panel-card">
      <el-form :disabled="previewLoading || executeLoading" label-position="top" class="filter-form">
        <el-form-item label="选择频道">
          <ChannelSelect
            v-model="form.channel_ids"
            multiple
            value-key="id"
            placeholder="请选择一个或多个我的频道"
          />
        </el-form-item>

        <div class="form-grid">
          <el-form-item label="操作类型">
            <el-select v-model="form.action_type">
              <el-option label="替换内容" value="replace" />
              <el-option label="删除整条内容" value="delete_message" />
            </el-select>
          </el-form-item>

          <el-form-item label="旧内容">
            <el-input
              v-model="form.old_text"
              clearable
              placeholder="例如 123455"
            />
          </el-form-item>

          <el-form-item label="新内容">
            <el-input
              v-model="form.new_text"
              clearable
              :disabled="form.action_type === 'delete_message'"
              placeholder="例如 111111，留空仅移除匹配文字"
            />
          </el-form-item>

          <el-form-item label="消息类型">
            <el-select v-model="form.message_type">
              <el-option label="全部" value="all" />
              <el-option label="文本" value="text" />
              <el-option label="媒体 caption" value="caption" />
            </el-select>
          </el-form-item>

          <el-form-item label="任务来源">
            <el-select v-model="form.source_type">
              <el-option label="全部" value="all" />
              <el-option label="克隆发送" value="clone" />
              <el-option label="监听发送" value="listener" />
            </el-select>
          </el-form-item>

          <el-form-item label="时间范围">
            <el-date-picker
              v-model="form.date_range"
              type="datetimerange"
              start-placeholder="开始时间"
              end-placeholder="结束时间"
              value-format="YYYY-MM-DDTHH:mm:ss"
              clearable
            />
          </el-form-item>

          <el-form-item label="最大扫描数量">
            <el-input-number
              v-model="form.limit"
              :min="1"
              :max="5000"
              :step="100"
            />
          </el-form-item>
        </div>

        <div class="actions">
          <request-button
            type="primary"
            :loading="previewLoading"
            @click="handlePreview"
          >
            扫描预览
          </request-button>
          <request-button @click="resetForm">重置</request-button>
          <request-button
            :type="form.action_type === 'delete_message' ? 'danger' : 'success'"
            :disabled="!selectedItems.length"
            :loading="executeLoading"
            @click="handleExecute(false)"
          >
            {{ form.action_type === "delete_message" ? "删除所选" : "替换所选" }} ({{ selectedItems.length }})
          </request-button>
          <request-button
            :disabled="!selectedItems.length"
            :loading="executeLoading"
            @click="handleExecute(true)"
          >
            模拟执行
          </request-button>
        </div>
      </el-form>
    </el-card>

    <el-card class="panel-card">
      <template #header>
        <div class="result-header">
          <span>预览结果</span>
          <div class="result-stats">
            <el-tag type="success">已选 {{ selectedItems.length }} / 可编辑 {{ editableItems.length }}</el-tag>
            <el-tag type="info">命中 {{ previewItems.length }}</el-tag>
            <el-tag v-if="unavailableCount" type="warning">
              缺少正文 {{ unavailableCount }}
            </el-tag>
          </div>
        </div>
      </template>

      <el-alert
        v-if="unavailableCount"
        type="warning"
        show-icon
        :closable="false"
        class="hint"
        title="部分记录缺少原文，无法安全替换，已跳过。"
      />

      <TableSearch v-model="previewKeyword" label="搜索预览结果" placeholder="搜索频道 / 消息ID / 正文 / 类型 / 状态" :count="filteredPreviewItems.length" :total="previewItems.length" />
      <el-table
        ref="previewTable"
        :data="filteredPreviewItems"
        @selection-change="rows => selection = rows"
        v-loading="previewLoading"
        border
        stripe
        height="492"
        :empty-text="previewKeyword.trim() ? '没有匹配的预览记录，请调整或清空搜索。' : '暂无命中记录，请选择频道并输入旧内容后扫描。'"
      >
        <el-table-column type="selection" :selectable="row => row.can_edit && !executeLoading" width="48" />
        <el-table-column prop="source_type" label="来源" width="76" :formatter="sourceLabel" />
        <el-table-column prop="channel_title" label="频道" min-width="120" show-overflow-tooltip />
        <el-table-column prop="target_message_id" label="消息ID" width="86" show-overflow-tooltip />
        <el-table-column prop="message_type" label="类型" width="96" :formatter="messageLabel" />
        <el-table-column label="操作" width="100">
          <template #default="{ row }">
            <el-tag :type="row.action_type === 'delete_message' ? 'danger' : 'info'">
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
            <el-tag :type="row.can_edit ? 'success' : 'warning'">
              {{ row.can_edit ? "可编辑" : "不可编辑" }}
            </el-tag>
            <div v-if="row.reason" class="reason">{{ row.reason }}</div>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-card v-if="jobResult" class="panel-card">
      <template #header>
        <div class="result-header">
          <span>执行结果 #{{ jobResult.id }}</span>
          <div class="result-stats">
            <el-tag type="success">成功 {{ jobResult.success_count }}</el-tag>
            <el-tag type="danger">失败 {{ jobResult.failed_count }}</el-tag>
            <el-tag type="warning">跳过 {{ jobResult.skipped_count }}</el-tag>
          </div>
        </div>
      </template>

      <TableSearch v-model="resultKeyword" label="搜索批量执行结果" placeholder="搜索消息ID / 来源 / 类型 / 状态 / 错误" :count="filteredResultItems.length" :total="jobResult.items?.length || 0" />
      <el-table :data="filteredResultItems" border stripe height="492" :empty-text="resultKeyword.trim() ? '没有匹配的执行结果，请调整或清空搜索。' : '暂无执行结果'">
        <el-table-column prop="source_type" label="来源" width="76" :formatter="sourceLabel" />
        <el-table-column prop="target_message_id" label="消息ID" width="86" show-overflow-tooltip />
        <el-table-column prop="message_type" label="类型" width="96" :formatter="messageLabel" />
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag :type="resultTagType(row.status)">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="error_message" label="错误原因" min-width="240" show-overflow-tooltip />
      </el-table>
    </el-card>
  </div>
</template>

<script setup>
import { computed, reactive, ref, watch } from "vue"
import { ElMessage, ElMessageBox } from "element-plus"
import ChannelSelect from "./ChannelSelect.vue"
import { executeBulkReplace, previewBulkReplace } from "../api/bulkReplace"
import { searchRows } from "../utils/search"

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
const previewItems = ref([])
const unavailableCount = ref(0)
const previewLoading = ref(false)
const executeLoading = ref(false)
const jobResult = ref(null)
const previewKeyword = ref("")
const resultKeyword = ref("")
const filteredPreviewItems = computed(() => searchRows(previewItems.value, previewKeyword.value, "bulk", row => [row.can_edit ? '可编辑' : '不可编辑']))
const filteredResultItems = computed(() => searchRows(jobResult.value?.items, resultKeyword.value, "bulk"))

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
  clearSelection()
  previewItems.value = []
  unavailableCount.value = 0
}

watch(form, invalidatePreview, { deep: true, flush: "sync" })
watch(previewKeyword, clearSelection, { flush: "sync" })

function resetForm() {
  Object.assign(form, defaultForm())
  previewItems.value = []
  unavailableCount.value = 0
  jobResult.value = null
}

function validateForm() {
  if (!form.channel_ids.length) {
    ElMessage.error("请选择至少一个频道")
    return false
  }

  if (!form.old_text.trim()) {
    ElMessage.error("旧内容不能为空")
    return false
  }

  return true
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
    jobResult.value = res.data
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
.page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.page-header h2 {
  margin: 0 0 6px;
  font-size: 22px;
  color: #111827;
}

.page-header p {
  margin: 0;
  color: #6b7280;
}

.panel-card {
  border-radius: 8px;
}

.filter-form {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.form-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(220px, 1fr));
  gap: 12px 16px;
}

.actions,
.result-header,
.result-stats {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.result-header {
  justify-content: space-between;
}

.hint {
  margin-bottom: 12px;
}

.text-cell {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.reason {
  margin-top: 4px;
  font-size: 12px;
  color: #9ca3af;
}

@media (max-width: 900px) {
  .form-grid {
    grid-template-columns: 1fr;
  }

  .result-header,
  .actions {
    align-items: stretch;
    flex-direction: column;
  }

  .result-header > *,
  .actions > * {
    width: 100%;
  }
}
</style>
