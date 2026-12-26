<template>
  <div class="receipt-notice">
    <span>本页有 {{ rows.length }} 条投递尚未确认，系统已阻止自动重发。</span>
    <request-button plain type="warning" @click="open">核对回执</request-button>
  </div>
  <el-dialog v-model="visible" title="核对投递结果" width="min(460px, calc(100vw - 28px))" append-to-body
    :show-close="!saving" :close-on-click-modal="false" :close-on-press-escape="!saving">
    <el-form v-if="selected" label-position="top" :disabled="saving" @submit.prevent>
      <el-form-item v-if="rows.length > 1" label="待核对记录">
        <el-select v-model="id" @change="reset">
          <el-option v-for="row in rows" :key="row.id" :value="row.id"
            :label="'任务 #' + row.task_id + ' · ' + row.target + ' · 源消息 ' + row.source_message_id" />
        </el-select>
      </el-form-item>
      <div class="receipt-details">
        <strong>任务 #{{ selected.task_id }} · {{ selected.task_name }}</strong>
        <div>源消息 {{ selected.source_channel }} / {{ selected.source_message_id }}</div>
        <div>目标频道 {{ selected.target }}</div>
        <div>发送时间 {{ selected.time }}</div>
      </div>
      <p>请先在目标频道核实这条消息。仍在发送或无法确认时，请取消并稍后再查。</p>
      <el-form-item label="核对结果">
        <el-radio-group v-model="delivered" @change="clearEvidence">
          <el-radio-button :value="true">已收到</el-radio-button>
          <el-radio-button :value="false">未收到</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item v-if="delivered === true" label="目标频道的帖子链接">
        <el-input v-model.trim="url" type="url" placeholder="https://t.me/example/123" />
      </el-form-item>
      <template v-if="delivered === false">
        <el-alert type="warning" :closable="false" show-icon
          title="手动恢复时会重试此目标。若实际已收到，可能重复投递。" />
        <el-checkbox v-model="verified">我已核实目标频道未收到</el-checkbox>
      </template>
      <p>保存只更新投递记录。任务保持当前状态，需单独启动或恢复。</p>
      <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
    </el-form>
    <template #footer>
      <request-button :disabled="saving" @click="visible = false">取消</request-button>
      <request-button :disabled="!canSave" :loading="saving" type="primary" @click="submit">保存核对结果</request-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, ref } from "vue"
import { ElMessage } from "element-plus"

const props = defineProps({ rows: { type: Array, required: true }, save: { type: Function, required: true } })
const emit = defineEmits(["resolved"])
const visible = ref(false)
const saving = ref(false)
const id = ref(null)
const delivered = ref(null)
const url = ref("")
const verified = ref(false)
const error = ref("")
const selected = computed(() => props.rows.find(row => row.id === id.value))
const canSave = computed(() => selected.value && !saving.value &&
  (delivered.value === true ? Boolean(url.value) : delivered.value === false && verified.value))

function clearEvidence() {
  error.value = ""
  url.value = ""
  verified.value = false
}
function reset() {
  delivered.value = null
  clearEvidence()
}
function open() {
  id.value = props.rows[0].id
  reset()
  visible.value = true
}
async function submit() {
  if (!canSave.value) return
  saving.value = true
  error.value = ""
  const row = selected.value
  try {
    const { data } = await props.save(row.task_id, row.id, {
      version: row.review_version, delivered: delivered.value, message_url: url.value,
    })
    if (data?.ok !== true || data.id !== row.id || data.status !== (delivered.value ? "success" : "failed")) {
      error.value = "未能确认保存结果，请重新查询执行记录。"
      return
    }
    visible.value = false
    ElMessage.success("核对结果已保存，任务未自动恢复")
    emit("resolved")
  } catch (e) {
    const detail = e.response?.data?.detail
    error.value = typeof detail === "string" ? detail : "未能确认保存结果，请重新查询执行记录。"
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.receipt-notice {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 16px;
  padding: 12px;
  margin: 12px 0;
  border-radius: var(--el-border-radius-base);
  background: var(--el-color-warning-light-9);
  color: var(--el-text-color-primary);
  font-size: 14px;
  line-height: 1.55;
}
.receipt-details {
  overflow-wrap: anywhere;
  padding: 12px;
  background: var(--el-fill-color-light);
  border-radius: var(--el-border-radius-base);
  line-height: 1.7;
}
p { margin: 12px 0; line-height: 1.55; }
</style>
