<template>
  <request-button native-type="button" :disabled="disabled" :loading="loading && !visible"
    :type="next || unresolved.length ? 'warning' : 'default'" @click="show">
    发送回执{{ next ? ' · 有待核对' : unresolved.length ? ' · ' + unresolved.length + ' 待核对' : '' }}
  </request-button>
  <el-dialog v-model="visible" title="发送回执" class="form-dialog douyin-dialog"
    width="min(520px, calc(100vw - 24px))" align-center append-to-body :close-on-click-modal="false">
    <section aria-label="最近的抖音直发" :aria-busy="loading">
      <p class="hint">近 7 天的待核对记录和最近 10 条已处理记录，按北京时间显示。</p>
      <el-alert v-if="error" type="error" :title="error" show-icon :closable="false" />
      <el-skeleton v-else-if="loading && !rows.length" animated :rows="3" />
      <el-empty v-else-if="!rows.length" description="近 7 天没有直发记录，发送后可在这里查询" :image-size="72" />
      <template v-else>
        <el-alert v-if="unresolved.length" title="上次发送尚未确认，请先查询回执并核对频道，避免重复发送。"
          type="warning" show-icon :closable="false" />
        <div class="receipts" aria-live="polite">
          <article v-for="row in rows" :key="row.request_id">
            <div class="line">
              <strong>{{ row.target_summary }}</strong>
              <el-tag :type="label(row).type">{{ label(row).text }}</el-tag>
            </div>
            <div class="hint">{{ rewriteTime(row.created_at) }}<span v-if="row.message_id"> · 消息编号 {{ row.message_id }}</span></div>
            <div class="hint">确认编号 <code>{{ row.request_id }}</code></div>
            <div v-if="row.checkedAt" class="hint">上次查询 {{ rewriteTime(row.checkedAt) }}</div>
            <div v-if="pendingResult(row.status)" class="line actions">
              <request-button type="primary" link :loading="checking === row.request_id"
                :disabled="loading || !!checking" @click="check(row)">查询回执</request-button>
              <request-button v-if="row.status === 'unknown' && !reviewed.has(row.request_id)"
                link :disabled="loading || !!checking" @click="acknowledge(row)">已核对频道</request-button>
            </div>
          </article>
          <request-button v-if="next" :loading="loading" :disabled="!!checking" @click="more">
            查看更早的待核对记录
          </request-button>
        </div>
      </template>
    </section>
    <template #footer>
      <request-button :loading="loading" :disabled="!!checking" @click="load()">刷新回执</request-button>
      <request-button type="primary" @click="visible = false">关闭</request-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue"
import { ElMessageBox } from "element-plus"
import { rewriteTime } from "./aiRewriteComparison.mjs"
import { readableError } from "./douyinCopy.mjs"
import { pendingResult, readReceipts } from "./douyinReceipts.mjs"

const props = defineProps({ api: { type: Object, required: true }, disabled: Boolean })
const visible = ref(false)
const loading = ref(false)
const error = ref("")
const checking = ref("")
const next = ref("")
const rows = ref([])
const reviewed = ref(new Set())
const unresolved = computed(() => rows.value.filter(row =>
  pendingResult(row.status) && !reviewed.value.has(row.request_id)))
let tracker
let version = 0

function label(row) {
  if (row.status === "sent") return { type: "success", text: "已发送" }
  if (row.status === "rejected") return { type: "danger", text: "发送被拒绝" }
  if (row.status === "sending") return { type: "primary", text: "发送中" }
  if (reviewed.value.has(row.request_id)) return { type: "info", text: "已人工核对" }
  return { type: "warning", text: "结果待核对" }
}

async function load() {
  if (loading.value || checking.value) return false
  const current = ++version
  loading.value = true
  error.value = ""
  try {
    const result = await readReceipts(props.api)
    if (current !== version) return false
    if (tracker?.scope !== result.tracker.scope) reviewed.value.clear()
    tracker = result.tracker
    rows.value = result.items
    next.value = result.next
    if (result.recovered) {
      if (!pendingResult(result.items[0].status)) tracker.clear(result.recovered)
      visible.value = true
    }
    return true
  } catch (err) {
    const message = await readableError(err)
    if (current === version) {
      rows.value = []
      next.value = ""
      tracker = null
      error.value = message
    }
    return false
  } finally {
    if (current === version) loading.value = false
  }
}

async function show() {
  if (visible.value || loading.value || checking.value) return
  rows.value = []
  next.value = ""
  visible.value = true
  await load()
}

async function more() {
  if (loading.value || checking.value || !next.value) return
  const current = ++version
  loading.value = true
  try {
    const { data } = await props.api.douyinReceipts(next.value)
    if (current !== version) return
    if (data.request_scope !== tracker.scope) throw new Error("发送身份已变化，请刷新回执")
    const present = new Set(rows.value.map(row => row.request_id))
    rows.value.push(...data.items.filter(row => !present.has(row.request_id)))
    next.value = data.next_cursor || ""
  } catch (err) {
    const message = await readableError(err)
    if (current === version) error.value = message
  } finally {
    if (current === version) loading.value = false
  }
}

async function check(row) {
  if (checking.value || loading.value) return
  const current = version
  checking.value = row.request_id
  try {
    const { data } = await props.api.douyinReceipt(row.request_id)
    if (current !== version) return
    Object.assign(row, data, { checkedAt: new Date().toISOString() })
    if (!pendingResult(row.status)) tracker.clear(row.request_id)
  } catch (err) {
    const message = await readableError(err)
    if (current === version) error.value = message
  } finally {
    if (current === version) checking.value = ""
  }
}

async function acknowledge(row) {
  const current = version
  try {
    await ElMessageBox.confirm("请确认已到目标频道核对原帖。本次编辑可继续准备新发送，原回执仍会保留。", "已核对频道？", {
      type: "warning", confirmButtonText: "已核对", cancelButtonText: "返回查询",
    })
  } catch { return }
  if (current !== version || row.status !== "unknown") return
  reviewed.value.add(row.request_id)
  tracker.clear(row.request_id)
}

async function canStart() {
  if (visible.value || loading.value || checking.value) return false
  const current = version + 1
  const loaded = await load()
  if (current !== version) return false
  if (!loaded || unresolved.value.length) visible.value = true
  return loaded && !visible.value
}

// Late replies for a closed list must never overwrite the next lookup.
watch(visible, value => {
  if (value) return
  version++
  checking.value = ""
  loading.value = false
}, { flush: "sync" })
onMounted(load)
onBeforeUnmount(() => { version++ })
defineExpose({
  canStart, busy: computed(() => loading.value || !!checking.value),
  scope: () => tracker?.scope, begin: () => tracker.begin(), clear: id => tracker?.clear(id),
})
</script>

<style scoped>
.receipts { max-height: 47dvh; overflow-y: auto; }
article { padding: 12px 0; border-bottom: 1px solid var(--el-border-color-lighter); overflow-wrap: anywhere; }
.line { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.actions { justify-content: flex-start; }
.actions .el-button { margin: 0; min-height: 36px; }
.hint { color: var(--el-text-color-regular); font-size: var(--el-font-size-small); line-height: 1.7; margin: 4px 0; }
code { user-select: all; }
</style>
