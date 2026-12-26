<template>
  <div v-if="loading || error || report" class="distribution-health" aria-live="polite" :aria-busy="loading">
    <div v-if="error" class="unavailable">
      {{ error }}
      <request-button link type="primary" :loading="loading" @click="check">重新检查</request-button>
    </div>
    <span v-else-if="!report">正在检查分发状态…</span>
    <template v-else>
      <details>
        <summary>
          <el-tag size="small" :type="report.status === 'ok' ? 'success' : 'warning'">{{ report.title }}</el-tag>
          <span v-if="report.brief">{{ report.brief }}</span>
          <span v-if="loading" class="action">正在更新…</span>
          <template v-else>
            <span class="action expand">查看详情</span>
            <span class="action collapse">收起详情</span>
          </template>
        </summary>
        <dl>
          <template v-for="[name, value] in report.details" :key="name">
            <dt>{{ name }}</dt><dd>{{ value }}</dd>
          </template>
        </dl>
      </details>
      <ul v-if="report.issues.length">
        <li v-for="(issue, index) in report.issues" :key="index">{{ issue }}</li>
      </ul>
    </template>
  </div>
</template>

<script setup>
import { onBeforeUnmount, ref, watch } from "vue"
import { healthSummary } from "./distributionHealth.mjs"

const props = defineProps({ load: { type: Function, required: true }, refreshing: Boolean })
const report = ref(null)
const error = ref("")
const loading = ref(false)
const controller = new AbortController()

async function check() {
  if (loading.value || controller.signal.aborted) return
  loading.value = true
  error.value = ""
  try {
    const { data } = await props.load(controller.signal)
    if (!controller.signal.aborted) report.value = healthSummary(data)
  } catch (reason) {
    if (controller.signal.aborted) return
    report.value = null
    error.value = reason?.response?.status === 403 ? "当前账号无权查看分发状态" : "分发状态暂不可用"
  } finally {
    loading.value = false
  }
}

watch(() => props.refreshing, (busy, previous) => {
  if (busy || previous === undefined) check()
}, { immediate: true })
onBeforeUnmount(() => controller.abort())
</script>

<style scoped>
.distribution-health { min-width: 0; color: var(--el-text-color-regular); font-size: var(--el-font-size-small); overflow-wrap: anywhere; }
summary { cursor: pointer; line-height: 2; }
summary span + span, .unavailable .el-button { margin-left: 8px; }
summary .action { color: var(--el-color-primary); white-space: nowrap; }
details[open] .expand, details:not([open]) .collapse { display: none; }
dl { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 8px 12px; margin: 8px 0 12px; line-height: 1.6; }
dd { margin: 0; color: var(--el-text-color-primary); }
ul { margin: 6px 0 0; padding-left: 18px; color: var(--el-text-color-primary); line-height: 1.6; }
li::marker { color: var(--el-color-warning); }
@media (pointer: coarse), (max-width: 768px) {
  summary { box-sizing: border-box; min-height: 44px; line-height: 24px; padding-block: 10px; }
}
</style>
