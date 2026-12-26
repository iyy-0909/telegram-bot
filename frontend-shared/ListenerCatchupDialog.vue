<template>
  <el-dialog
    :model-value="state.visible" title="一键补齐" width="min(520px, calc(100vw - 24px))"
    :close-on-click-modal="false" :close-on-press-escape="!state.submitting"
    :show-close="!state.submitting" destroy-on-close align-center
    :before-close="close"
  >
    <div class="catchup-body">
      <strong>任务：{{ plan.task_name || '当前监听任务' }}</strong>
      <p v-if="progress" role="status">{{ progress }}</p>
      <template v-if="plan.catchup_count">
        <p>本页可补齐 {{ plan.catchup_count }} 条 · 已选 {{ state.form.limit || 0 }} 条</p>
        <el-table :data="selected" max-height="162" size="small" border>
          <el-table-column label="源消息" prop="source_message_id" width="86" />
          <el-table-column label="待补目标">
            <template #default="{ row }">
              <div v-for="target in row.targets" :key="target">
                {{ target }}
                <el-tag v-if="row.failed_targets?.includes(target)" size="small" type="warning">失败重试</el-tag>
              </div>
            </template>
          </el-table-column>
        </el-table>
        <el-form ref="formRef" :model="state.form" label-position="top" :disabled="checking || state.submitting">
          <el-form-item label="补齐条数" prop="limit" :rules="[{ required: true, type: 'integer', min: 1, max: plan.catchup_count, message: '请输入可补齐范围内的整数', trigger: 'change' }]">
            <el-input-number v-model="state.form.limit" :min="1" :max="plan.catchup_count" :precision="0" controls-position="right" aria-label="补齐条数" />
          </el-form-item>
          <el-form-item label="内容间隔（秒）" prop="interval_seconds" :rules="[{ required: true, type: 'integer', min: 1, max: 86400, message: '请输入 1 至 86400 秒的整数', trigger: 'change' }]">
            <el-input-number v-model="state.form.interval_seconds" :min="1" :max="86400" :precision="0" controls-position="right" aria-label="内容间隔（秒）" />
          </el-form-item>
        </el-form>
        <el-alert type="info" :closable="false" show-icon title="首条直接进入队列。每条发送完成后，等待设定间隔再处理下一条。相册按一条内容计算，全局发送限流仍生效。" />
      </template>
      <p v-else>{{ plan.has_more ? '本页没有需要补齐的内容，请继续检查。' : '已检查至末页，本页没有需要补齐的内容。' }}</p>
    </div>
    <el-alert v-if="state.error" class="catchup-error" type="error" :closable="false" show-icon :title="state.error" />
    <template #footer>
      <div class="catchup-actions">
        <request-button :disabled="state.submitting" @click="reset">{{ plan.has_more || plan.catchup_count ? "取消" : "关闭" }}</request-button>
        <request-button v-if="plan.has_more" :type="plan.catchup_count ? 'default' : 'primary'"
          :loading="checking" :disabled="state.submitting || !plan.next_cursor" @click="next">继续检查</request-button>
        <request-button v-if="plan.catchup_count" type="primary" :loading="state.submitting"
          :disabled="checking" @click="submit(validate)">加入队列</request-button>
      </div>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, onScopeDispose, reactive, ref } from "vue"
import { ElMessage, ElMessageBox } from "element-plus"
import { createCatchup, scanProgress, selectedCatchupItems } from "./listenerCatchup.mjs"

const props = defineProps({ check: { type: Function, required: true }, enqueue: { type: Function, required: true } })
const formRef = ref(null)
const state = reactive({})
const { open, next, submit, reset } = createCatchup(state, {
  check: props.check,
  enqueue: props.enqueue,
  notify: (type, message) => ElMessage({ type, message }),
  confirmNext: count => ElMessageBox.confirm(
    "本页有 " + count + " 条待补内容。继续检查会跳过本页，所选内容不会加入队列。确定继续吗？",
    "跳过本页待补内容", { type: "warning", confirmButtonText: "跳过并继续", cancelButtonText: "留在本页" },
  ).then(() => true, () => false),
})
const plan = computed(() => state.plan)
const checking = computed(() => state.checkingId !== null)
const progress = computed(() => scanProgress(state.plan))
const selected = computed(() => selectedCatchupItems(state.plan, state.form.limit))
const validate = () => formRef.value?.validate().catch(() => false)
function close(done) {
  if (state.submitting) return
  reset()
  done()
}

onScopeDispose(reset)
defineExpose({
  open, reset,
  checkingId: computed(() => state.checkingId),
  busy: computed(() => state.visible || checking.value),
})
</script>

<style scoped>
.catchup-body {
  max-height: 62vh;
  overflow-y: auto;
  overflow-wrap: anywhere;
}
.catchup-body :deep(.el-input-number) { width: 100%; }
.catchup-error { margin-top: 12px; overflow-wrap: anywhere; }
.catchup-actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 8px; }
.catchup-actions :deep(.el-button) { margin-left: 0; }
</style>
