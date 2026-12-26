<template>
  <el-card class="settings-card desk-panel" shadow="never">
    <template #header>
      <div class="card-header">
        <div>
          <div class="card-title">发送设置</div>
          <div class="card-subtitle">控制所有任务共享的 Bot API 发送节奏</div>
        </div>

        <request-button type="primary" :loading="saving" @click="submit">
          保存设置
        </request-button>
      </div>
    </template>

    <el-form label-position="top" class="settings-form">
      <el-form-item label="全局发送间隔（秒）">
        <el-input-number v-model="localForm.global_send_delay" :min="0" :step="1" />
      </el-form-item>

      <el-form-item label="发送异常重试次数">
        <el-input-number v-model="localForm.send_retry_count" :min="0" :step="1" />
      </el-form-item>

      <el-form-item label="重试等待（秒）">
        <el-input-number v-model="localForm.send_retry_delay" :min="0" :step="1" />
      </el-form-item>
    </el-form>
  </el-card>
</template>

<script setup>
import { useRequestEmit } from '../../../frontend-shared/requestActions.mjs'

import { reactive, watch } from "vue"

const props = defineProps({
  requestActions: { type: Object, default: () => ({}) },
  settings: {
    type: Object,
    required: true,
  },
  saving: {
    type: Boolean,
    default: false,
  },
})

const rawEmit = defineEmits(["submit"])
const emit = useRequestEmit(rawEmit, props)

const localForm = reactive({
  global_send_delay: 3,
  send_retry_count: 2,
  send_retry_delay: 5,
})

function toNonNegativeNumber(value, fallback) {
  const numberValue = Number(value)

  if (!Number.isFinite(numberValue) || numberValue < 0) {
    return fallback
  }

  return Math.floor(numberValue)
}

watch(
  () => props.settings,
  (value) => {
    localForm.global_send_delay = toNonNegativeNumber(value.global_send_delay, 3)
    localForm.send_retry_count = toNonNegativeNumber(value.send_retry_count, 2)
    localForm.send_retry_delay = toNonNegativeNumber(value.send_retry_delay, 5)
  },
  {
    immediate: true,
    deep: true,
  },
)

function submit() {
  return emit("submit", {
    global_send_delay: toNonNegativeNumber(localForm.global_send_delay, 3),
    send_retry_count: toNonNegativeNumber(localForm.send_retry_count, 2),
    send_retry_delay: toNonNegativeNumber(localForm.send_retry_delay, 5),
  })
}
</script>

<style scoped>
.card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.card-header .el-button { min-height: var(--desk-height); }
.card-title { font-size: 16px; font-weight: 600; }
.card-subtitle { margin-top: 4px; color: var(--desk-muted); font-size: 13px; line-height: 1.5; }
.settings-form {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--desk-gutter);
}
.settings-form :deep(.el-form-item) { min-width: 0; margin-bottom: 0; }
.settings-form :deep(.el-input-number) { width: 100%; }
@media (max-width: 640px) {
  .settings-form { grid-template-columns: minmax(0, 1fr); }
  .settings-form :deep(.el-form-item) { display: flex; align-items: center; }
  .settings-form :deep(.el-form-item__label) { width: 48%; margin-bottom: 0; }
}
</style>
