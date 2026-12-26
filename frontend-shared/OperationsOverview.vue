<template>
  <section class="overview" aria-label="运营概览" :aria-busy="loading">
    <header class="heading">
      <h2 v-if="!mobile">运营工作台</h2>
      <el-tag v-else-if="dashboard?.status === 'running'" type="success" size="small">服务在线</el-tag>
      <span class="timestamp" role="status">
        {{ loading ? "正在更新…" : dashboard ? "更新于 " + updated : "" }}
      </span>
      <request-button v-if="!mobile" :icon="Refresh" :loading="loading" @click="refresh()">刷新</request-button>
    </header>
    <DistributionHealth v-if="health" :load="health" :refreshing="loading" />
    <el-alert v-if="error" type="error" :closable="false" show-icon :title="error">
      <span v-if="dashboard">保留上次更新的统计。</span>
      <request-button link type="primary" :disabled="loading" @click="reload()">重试</request-button>
    </el-alert>
    <el-skeleton v-if="!dashboard && !error" :rows="5" animated />
    <template v-if="dashboard">
      <div v-if="cards.length" class="metrics">
        <request-button v-for="card in cards" :key="card.key" native class="metric"
          :aria-label="'查看' + card.name" @click="open(card.key)">
          <span class="metric-heading">
            <el-icon><component :is="card.icon" /></el-icon>
            {{ card.label }}
            <el-icon class="arrow"><ArrowRight /></el-icon>
          </span>
          <span class="metric-value">
            <b>{{ number(card.value) }}</b>
            <span>/ {{ number(card.total) }}</span>
            <el-tag v-if="card.warning" size="small" type="warning">{{ card.warning }}</el-tag>
          </span>
        </request-button>
      </div>
      <div v-if="sources.length" class="report">
        <div class="report-head">
          <h3>近 7 天成功分发</h3>
          <span v-if="sources.length === 1">{{ sources[0].name }}</span>
          <el-radio-group v-else v-model="filter" aria-label="统计范围">
            <el-radio-button value="all">全部</el-radio-button>
            <el-radio-button v-for="source in sources" :key="source.key" :value="source.key">
              {{ source.name }}
            </el-radio-button>
          </el-radio-group>
        </div>
        <div v-if="selected && hasResults" class="analysis">
          <div class="chart-area">
            <div class="chart" role="group" aria-label="选择日期查看执行结果">
              <button v-for="day in days" :key="day.date" class="column" type="button"
                :aria-pressed="day.date === selected.date"
                :aria-label="day.date + ' 成功分发 ' + number(day.success) + ' 次'"
                :title="day.date + ' · 成功 ' + number(day.success) + ' 次'"
                @click="chosen = day.date">
                <span class="plot">
                  <span class="count">{{ compact(day.success) }}</span>
                  <span class="bar" :style="{ height: day.success / peak * 78 + '%' }"></span>
                </span>
                <span class="date">{{ day.date === today ? "今天" : shortDate(day.date) }}</span>
              </button>
            </div>
            <div class="caption">北京时间 · 选择日期查看当日结果</div>
          </div>
          <div class="breakdown" aria-live="polite">
            <div class="day-title">
              <strong>{{ selected.date === today ? "今日" : shortDate(selected.date) }}执行结果</strong>
              <request-button v-if="selected.date !== today" link type="primary" @click="chosen = ''">回到今天</request-button>
            </div>
            <div class="outcomes">
              <div v-for="item in outcomes" :key="item.key" class="outcome" :class="item.key">
                <span><i></i>{{ item.name }}</span>
                <b>{{ number(selected[item.key]) }}</b>
              </div>
            </div>
          </div>
        </div>
        <el-empty v-else-if="!selected" :image-size="54" description="分发统计暂不可用，请刷新重试。" />
        <el-empty v-else :image-size="54" description="近 7 天暂无执行结果，任务产生记录后会在这里显示。" />
      </div>
      <p v-else class="notice">当前账号未开通监听或克隆任务权限，无法查看分发统计。</p>
    </template>
  </section>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from "vue"
import DistributionHealth from "./DistributionHealth.vue"
import { ArrowRight, Connection, CopyDocument, Refresh, User } from "@element-plus/icons-vue"

const props = defineProps({
  dashboard: Object,
  health: Function,
  loading: Boolean,
  mobile: Boolean,
  error: String,
  open: { type: Function, required: true },
  refresh: { type: Function, required: true },
  reload: { type: Function, required: true },
})
const kinds = [
  { key: "listener", name: "监听", icon: Connection },
  { key: "clone", name: "克隆", icon: CopyDocument },
]
const outcomes = [
  { key: "success", name: "成功" },
  { key: "skipped", name: "跳过" },
  { key: "failed", name: "异常" },
]
const filter = ref("all")
const chosen = ref("")
const number = value => value.toLocaleString("zh-CN")
const compact = value => value < 10000 ? number(value) : (value / 10000).toFixed(1) + "万"
const shortDate = date => date.slice(5).replace("-", "/")
const updated = computed(() => props.dashboard.checked_at.slice(11, 19))
const today = computed(() => props.dashboard?.checked_at?.slice(0, 10))
const sources = computed(() => kinds.filter(kind => props.dashboard?.[kind.key]))
const cards = computed(() => {
  const items = sources.value.map(({ key, name, icon }) => {
    const { running, total, abnormal } = props.dashboard[key]
    return { key, icon, name: name + "任务", label: name + "运行中", value: running, total,
      warning: abnormal ? abnormal + " 异常" : "" }
  })
  const accounts = props.dashboard?.accounts
  if (accounts) {
    const offline = accounts.enabled - accounts.online
    items.push({ key: "accounts", icon: User, name: "账号管理", label: "账号在线",
      value: accounts.online, total: accounts.enabled, warning: offline ? offline + " 离线" : "" })
  }
  return items
})
watch(sources, value => {
  if (!value.some(source => source.key === filter.value)) filter.value = "all"
})
const days = computed(() => {
  const totals = new Map()
  for (const { key } of sources.value) {
    if (filter.value !== "all" && filter.value !== key) continue
    const rows = props.dashboard[key].days
    if (!Array.isArray(rows) || rows.length !== 7) return []
    for (const row of rows) {
      const day = totals.get(row.date) || { date: row.date, success: 0, skipped: 0, failed: 0 }
      for (const item of outcomes) day[item.key] += row[item.key]
      totals.set(row.date, day)
    }
  }
  return [...totals.values()]
})
const peak = computed(() => Math.max(1, ...days.value.map(day => day.success)))
const selected = computed(() => days.value.find(day => day.date === chosen.value) || days.value.at(-1))
const hasResults = computed(() => days.value.some(d => d.success || d.failed || d.skipped))

let timer
onMounted(() => {
  timer = window.setInterval(() => {
    if (!document.hidden && !props.loading && !props.error) props.reload()
  }, 60000)
})
onUnmounted(() => window.clearInterval(timer))
</script>

<style scoped>
.overview {
  container-type: inline-size;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 14px;
  color: var(--el-text-color-primary);
  font-variant-numeric: tabular-nums;
}
.heading, .report-head, .day-title, .metric-heading, .metric-value, .outcome, .outcome span {
  display: flex; align-items: center; gap: 8px;
}
h2, h3 { margin: 0; font-weight: 600; line-height: 1.4; }
h2 { font-size: 20px; }
h3 { font-size: 16px; }
.timestamp, .caption, .date, .metric-heading, .outcome span, .metric-value > span:first-of-type, .notice {
  color: var(--el-text-color-regular);
}
.timestamp { font-size: 13px; margin-left: auto; }
.metrics { display: grid; grid-auto-flow: column; grid-auto-columns: minmax(0, 1fr); gap: 14px; }
.metric, .report, .notice {
  border: 1px solid var(--el-border-color-light); background: var(--el-bg-color);
  border-radius: 8px; padding: 16px 20px;
}
.metric, .column { cursor: pointer; font: inherit; color: inherit; }
.metric { text-align: left; }
.metric:hover { border-color: var(--el-color-primary); }
.metric-heading { font-size: 14px; }
.metric-heading > .el-icon:first-child { color: var(--el-color-primary); font-size: 18px; }
.arrow { margin-left: auto; }
.metric-value { flex-wrap: wrap; margin-top: 6px; align-items: baseline; }
.metric-value b { font-size: 26px; font-weight: 600; }
.metric-value .el-tag { margin-left: auto; }
.report-head, .day-title, .outcome { justify-content: space-between; }
.report-head { flex-wrap: wrap; }
.analysis { display: grid; grid-template-columns: minmax(0, 2fr) minmax(215px, 1fr); gap: 24px; margin-top: 18px; }
.chart { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 4px; }
.column { border: 0; padding: 0; background: transparent; border-radius: 6px; font-size: 13px; }
.column:hover { background: var(--el-fill-color-light); }
.column:focus-visible, .metric:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: 2px; }
.plot { height: 136px; display: flex; flex-direction: column; align-items: center; justify-content: flex-end; gap: 4px; border-bottom: 1px solid var(--el-border-color); }
.bar { width: 54%; max-width: 48px; background: var(--el-color-primary-light-5); border-radius: 4px 4px 0 0; }
.date { display: block; padding: 6px 0; }
.column[aria-pressed="true"] { font-weight: 700; background: var(--el-color-primary-light-9); }
.column[aria-pressed="true"] .bar { background: var(--el-color-primary); }
.caption { margin-top: 8px; font-size: 12px; }
.breakdown { border-left: 1px solid var(--el-border-color-light); padding-left: 24px; }
.day-title { min-height: 26px; font-size: 15px; }
.outcome { font-size: 14px; margin-top: 10px; }
.outcome b { font-size: 18px; font-weight: 600; }
.outcome i { height: 8px; width: 8px; border-radius: 50%; background: var(--el-color-success); }
.skipped i { background: var(--el-color-warning); }
.failed i { background: var(--el-color-danger); }
.notice { margin: 0; }
@container (max-width: 700px) {
  .analysis { grid-template-columns: minmax(0, 1fr); gap: 12px; margin-top: 12px; }
  .breakdown { border: 0; border-top: 1px solid var(--el-border-color-light); padding: 10px 0 0; }
  .outcomes { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .outcome { flex-direction: column; gap: 2px; }
  .metrics { gap: 6px; }
  .metric, .report { padding: 12px; }
  .metric-heading { font-size: 13px; gap: 2px; }
  .metric-heading > .el-icon:first-child { display: none; }
  .metric-value { gap: 4px; }
  .metric-value b { font-size: 20px; }
  .metric-value .el-tag { margin-left: 0; }
  .report-head :deep(.el-radio-button__inner) { padding: 10px 12px; }
  .plot { height: 105px; }
  .day-title .el-button { min-height: 36px; }
}
@container (max-width: 450px) {
  .heading h2 { font-size: 16px; }
  .metric { display: flex; flex-direction: column; align-items: stretch; padding: 10px 7px; }
  .metric-heading { font-size: 13px; }
  .metric-value { display: grid; grid-template-columns: auto 1fr; font-size: 12px; }
  .metric-value .el-tag { grid-column: 1 / -1; justify-self: start; }
  .column { font-size: 12px; }
  .chart { gap: 0; }
  .report-head h3 { font-size: 15px; }
  .report-head :deep(.el-radio-button__inner) { padding: 12px 10px; font-size: 13px; }
}
</style>
