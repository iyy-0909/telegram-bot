<template>
  <section class="ops" aria-label="运营待办" :aria-busy="busy">
    <header>
      <div class="ops-title">
        <strong>运营待办</strong>
        <span v-if="report">{{ updated }} 更新</span>
        <request-button :icon="Refresh" :loading="busy" circle size="small"
          aria-label="刷新待办" title="刷新待办" @click="refresh" />
      </div>
      <div class="ops-actions" v-if="report">
        <request-button v-if="can('alerts')" link type="warning" @click="open({kind:'alerts'})">
          <el-icon><Bell /></el-icon>待确认告警 {{ report.pending_alerts }}
        </request-button>
        <request-button v-if="canCreateTask" type="primary" :icon="Plus" @click="open({kind:'create'})">新增任务</request-button>
      </div>
    </header>
    <el-alert v-if="failure" :title="failure" :closable="false" type="error" show-icon>
      <request-button link type="primary" :loading="busy" @click="refresh">重试</request-button>
    </el-alert>
    <el-skeleton v-if="busy && !report" :rows="3" animated />
    <template v-if="report">
      <p v-if="!hasScope" class="ops-empty">当前账号未开通任务或资产管理权限。</p>
      <template v-else>
        <div class="ops-tools">
          <el-radio-group v-model="scope" aria-label="待办范围">
            <el-radio-button value="current">当前待办 {{ groups.current.length }}</el-radio-button>
            <el-radio-button value="other">未运行任务 {{ groups.other.length }}</el-radio-button>
            <el-radio-button v-if="groups.verified.length" value="verified">本次通过 {{ groups.verified.length }}</el-radio-button>
          </el-radio-group>
          <TableSearch v-model="keyword" label="搜索运营待办" placeholder="搜索任务、频道、账号或原因" />
        </div>
        <ul v-if="visible.length">
          <li v-for="item in visible" :key="key(item)">
            <div class="ops-subject">
              <el-tag :type="checks[key(item)]?.type || item.level" effect="light" size="small">{{ labels[item.kind] }} #{{ item.id }}</el-tag>
              <strong>{{ item.name }}</strong>
            </div>
            <div class="ops-reason" aria-live="polite">
              <span v-if="item.target">{{ item.target }}</span>
              {{ checks[key(item)]?.message || item.detail }}
            </div>
            <div class="ops-actions">
              <request-button v-if="item.can_check || item.bot_id" size="small" plain type="primary"
                :disabled="busy || !!checking" :loading="checking === key(item)" @click="check(item)">
                {{ scope === "verified" ? "重新核验" : item.bot_id ? "核验权限" : "检测频道" }}
              </request-button>
              <request-button size="small" @click="open(item)">
                {{ item.kind === 'channel' ? '查看频道' : item.kind === 'account' ? '重新登录' : '查看任务' }}
              </request-button>
            </div>
          </li>
        </ul>
        <p v-else class="ops-empty">{{ keyword.trim() ? "未找到匹配项，请调整搜索条件" : scope === "current" ? "当前没有待处理的运行或配置问题" : "未运行任务暂无待核对的配置" }}</p>
        <ElPagination v-if="filtered.length > pageSize" v-model:current-page="page"
          :page-size="pageSize" :total="filtered.length" layout="prev, pager, next" :pager-count="5" />
      </template>
    </template>
  </section>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from "vue"
import { Bell, Plus, Refresh } from "@element-plus/icons-vue"
import { ElMessage } from "element-plus"
import { searchRows } from "./search.mjs"
import { lazyView } from "./lazyView.mjs"

// Pagination brings in the full select menu. Most inboxes fit on one page.
const ElPagination = lazyView(() => import("element-plus/es/components/pagination/index.mjs"))

const props = defineProps({
  api: { type: Object, required: true },
  open: { type: Function, required: true },
  revision: Number,
  canCreateTask: Boolean,
})
const labels = { listener: "监听", clone: "多条克隆", channel: "频道", account: "账号" }
const report = ref(null)
const busy = ref(false)
const failure = ref("")
const checks = ref({})
const checking = ref("")
const pageSize = 5
const page = ref(1)
const keyword = ref("")
const scope = ref("current")
const can = feature => report.value?.features.includes(feature)
const hasScope = computed(() => ["accounts", "channels", "listener_tasks", "clone_tasks"].some(can))
const updated = computed(() => new Date(report.value.checked_at).toLocaleTimeString("zh-CN", { hour12: false }))
const key = row => [row.kind, row.id, row.target, row.bot_id].join(":")
const groups = computed(() => {
  const result = { current: [], other: [], verified: [] }
  for (const row of report.value?.items || []) {
    const verified = checks.value[key(row)]?.type === "success"
    result[verified ? "verified" : row.archived ? "other" : "current"].push(row)
  }
  return result
})
watch(() => groups.value.verified.length, count => {
  if (!count && scope.value === "verified") scope.value = "current"
})
const filtered = computed(() => searchRows(
  groups.value[scope.value],
  keyword.value, ["name", "target", "id", "detail"], row => [labels[row.kind], checks.value[key(row)]?.message],
))
const visible = computed(() => filtered.value.slice((page.value - 1) * pageSize, page.value * pageSize))
watch([keyword, scope], () => { page.value = 1 })
watch(() => report.value && filtered.value.length, n => {
  page.value = Math.min(page.value, Math.max(1, Math.ceil(n / pageSize)))
})

let active = true
let version = 0
async function refresh() {
  const current = ++version
  busy.value = true
  try {
    const { data } = await props.api.getOperations()
    if (!active || current !== version) return
    const currentKeys = new Set(data.items.map(key))
    for (const id of Object.keys(checks.value)) {
      if (!currentKeys.has(id)) delete checks.value[id]
    }
    report.value = data
    failure.value = ""
  } catch (error) {
    if (!active || current !== version || error.code === "ERR_CANCELED") return
    if ([401, 403].includes(error.response?.status)) report.value = null
    failure.value = report.value ? "更新失败，仍显示上次的待办" : "待办加载失败"
  } finally {
    if (current === version) busy.value = false
  }
}

async function check(item) {
  if (checking.value) return
  const id = key(item)
  checking.value = id
  try {
    const { data } = item.bot_id ? await props.api.checkTaskDelivery(item) : await props.api.checkMyChannel(item.id)
    if (!active) return
    if (item.bot_id) {
      const type = data.ok === true ? "success" : data.ok === false ? "danger" : "warning"
      checks.value[id] = { type, message: "Bot #" + item.bot_id + " · " + data.message + " · " + new Date().toLocaleTimeString("zh-CN") }
      if (data.ok === true && keyword.value.trim() && !filtered.value.length) scope.value = "verified"
      ElMessage({ type: data.ok ? "success" : "warning", message: data.message })
    } else {
      delete checks.value[id]
      const cannotPost = data.item?.channel_type === "channel" && !data.item.can_post_messages
      if (!data.ok || cannotPost) ElMessage.warning(data.ok ? "Bot 无发帖权限" : data.message || "检测失败")
      else ElMessage.success("频道检测通过")
      await refresh()
    }
  } catch (error) {
    if (!active || error.code === "ERR_CANCELED") return
    const detail = error.response?.data?.detail
    checks.value[id] = { type: "danger", message: typeof detail === "string" ? detail : "检测失败，请重试" }
    ElMessage.error(checks.value[id].message)
  } finally {
    checking.value = ""
  }
}

watch(() => props.revision, () => refresh())
let refreshTimer
onMounted(() => {
  refresh()
  refreshTimer = window.setInterval(() => {
    if (!document.hidden && !busy.value && !checking.value && !failure.value) refresh()
  }, 60000)
})
onUnmounted(() => {
  active = false
  window.clearInterval(refreshTimer)
})
</script>

<style scoped>
.ops {
  min-width: 0;
  color: var(--el-text-color-primary);
  background: var(--el-bg-color);
  border: 1px solid var(--el-border-color-light);
  border-radius: 6px;
  padding: 16px 20px;
  font-size: 14px;
}
header, .ops-tools, .ops-title, .ops-subject, .ops-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
header, .ops-tools { justify-content: space-between; gap: 12px; }
.ops-title strong { font-size: 16px; }
.ops-title span, .ops-empty { color: var(--el-text-color-secondary); font-size: 13px; }
.ops-actions { gap: 8px; justify-content: flex-end; }
.ops-actions :deep(.el-button) { margin: 0; }
.ops-tools, .el-alert, .el-skeleton { margin-top: 14px; }
.ops-tools :deep(.table-search) { width: 300px; max-width: 100%; margin: 0; }
ul { margin: 12px 0 0; padding: 0; list-style: none; }
li {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(0, 3fr) auto;
  gap: 12px;
  align-items: center;
  padding: 10px 0;
  border-top: 1px solid var(--el-border-color-lighter);
  overflow-wrap: anywhere;
}
.ops-subject strong { font-weight: 500; }
.ops-reason { color: var(--el-text-color-regular); line-height: 1.5; }
.ops-reason span { margin-right: 6px; }
.ops-empty { margin: 24px 0 12px; text-align: center; }
.el-pagination { justify-content: flex-end; }
@media (max-width: 1000px) {
  .ops { padding: 14px; }
  li { grid-template-columns: minmax(0, 1fr) auto; gap: 6px; }
  li .ops-actions { grid-area: 1 / 2 / 3 / 3; }
  .ops-actions :deep(.el-button) { min-height: 34px; }
}
@media (max-width: 660px) {
  .ops { padding: 12px; }
  .ops-title { width: 100%; }
  .ops-title :deep(.el-button) { margin-left: auto; width: 34px; height: 34px; }
  .ops-tools :deep(.table-search), .ops-tools :deep(.el-radio-group) { width: 100%; }
  .ops-tools :deep(.el-radio-button) { flex: 1; min-width: 0; }
  .ops-tools :deep(.el-radio-button__inner) { width: 100%; padding: 9px 3px; font-size: 13px; white-space: normal; }
  header .ops-actions { width: 100%; justify-content: space-between; }
  header .ops-actions :deep(.el-button) { padding: 8px; }
  li .ops-actions { flex-direction: column; align-items: flex-end; }
  .ops-reason { font-size: 13px; }
}
</style>
