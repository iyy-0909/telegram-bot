<template>
  <div v-if="row" class="notification" :class="{ compact }">
    <div class="notification-line">
      <el-tag :type="row.active ? 'success' : 'info'" size="small">
        {{ row.configured ? row.channel + ' · ' : '' }}{{ row.state }}
      </el-tag>
      <div class="notification-actions">
        <request-button link type="primary" :disabled="panel.busy" :aria-label="'配置消息通知 · ' + row.account_name"
          @click="panel.edit(row)">配置</request-button>
        <request-button link type="primary" :loading="panel.testing === row.account_id"
          :disabled="panel.busy || !row.canTest" :aria-label="'测试推送 · ' + row.account_name"
          @click="panel.test(row)">测试</request-button>
      </div>
    </div>
    <div v-if="row.configured || row.last_test_at" class="notification-meta" :title="details">
      <span class="destination">{{ destination }}</span>
      <span v-if="!compact && row.last_test_at" :class="{ failure: failed }">{{ failed ? '测试失败' : '测试成功' }}</span>
      <span v-else>{{ row.templateLabel }}</span>
    </div>
    <div v-if="compact && row.configured" class="notification-meta" :class="{ failure: failed }">最近测试 · {{ row.testLabel }}</div>
    <div v-if="compact && failed" class="failure">{{ row.last_test_message }}</div>
  </div>
  <span v-else>{{ !panel || panel.loading ? "加载中…" : "暂不可用" }}</span>
</template>

<script setup>
import { computed } from "vue"

const props = defineProps({
  row: Object,
  panel: Object,
  compact: Boolean,
})
const failed = computed(() => props.row.last_test_status === "error")
const destination = computed(() => props.row.destination +
  (props.row.provider === "bark" && props.row.bark_encrypted ? " · 已加密" : ""))
const details = computed(() => [
  destination.value, props.row.templateLabel, "最近测试：" + props.row.testLabel, props.row.last_test_message,
].filter(Boolean).join("\n"))
</script>

<style scoped>
.notification-line, .notification-meta, .notification-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.notification-actions .el-button { margin: 0; }
.notification-meta { color: var(--text-muted); font-size: 12px; }
.destination { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.notification-meta > :last-child { flex-shrink: 0; }
.failure { color: var(--el-color-danger); overflow-wrap: anywhere; }
.compact .notification-actions .el-button { min-height: 40px; padding-inline: 8px; }
.compact .destination { white-space: normal; overflow-wrap: anywhere; }
</style>
