<template>
  <request-button native-type="button" plain type="primary" @click="show">改写对比</request-button>
  <el-dialog v-model="open" title="改写对比" class="rewrite-history-dialog"
    width="min(1060px, calc(100vw - 24px))" align-center append-to-body destroy-on-close @close="reset">
    <section class="history-panel" aria-label="改写记录" :aria-busy="loading">
      <div class="history-toolbar">
        <request-button v-if="selected" @click="back">返回列表</request-button>
        <template v-else>
          <span>试写与任务记录 · 北京时间</span>
          <request-button :loading="loading" @click="load(1)">刷新</request-button>
        </template>
      </div>
      <div ref="body" class="history-body">
        <div v-if="error" class="history-error" role="alert">
          <el-alert :title="error" type="error" :closable="false" show-icon />
          <request-button @click="load(page, selected)">重试</request-button>
        </div>
        <div v-else-if="loading" role="status">
          <p>{{ selected ? "正在加载全文…" : "正在加载记录…" }}</p>
          <el-skeleton :rows="5" animated />
        </div>
        <AiRewriteComparison v-else-if="detail" :record="detail" />
        <el-empty v-else-if="!rows.length" description="暂无改写记录。试写文案或运行已开启 AI 改写的任务后，可在此查看。" />
        <ul v-else-if="narrow" class="history-cards">
          <li v-for="row in rows" :key="row.id">
            <div class="history-line">
              <strong>{{ rewriteSource(row) }}</strong>
              <el-tag :type="rewriteStatus(row.status).type">{{ rewriteStatus(row.status).label }}</el-tag>
            </div>
            <p>{{ row.excerpt || "未记录原文" }}</p>
            <span>{{ rewriteProvider(row.provider) }} · {{ row.model || "模型未记录" }}</span>
            <div class="history-line">
              <span>{{ rewriteTime(row.created_at) }}</span>
              <request-button text type="primary" @click="load(page, row.id)">查看对比</request-button>
            </div>
          </li>
        </ul>
        <el-table v-else :data="rows" row-key="id" max-height="min(55vh, 550px)">
          <el-table-column label="任务 / 来源" min-width="148" show-overflow-tooltip>
            <template #default="{ row }">{{ rewriteSource(row) }}</template>
          </el-table-column>
          <el-table-column label="原文" prop="excerpt" min-width="160" show-overflow-tooltip />
          <el-table-column label="模型" min-width="140" show-overflow-tooltip>
            <template #default="{ row }">{{ row.model || "未记录" }}</template>
          </el-table-column>
          <el-table-column label="状态" width="100">
            <template #default="{ row }">
              <el-tag :type="rewriteStatus(row.status).type">{{ rewriteStatus(row.status).label }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="改写时间" width="180">
            <template #default="{ row }">{{ rewriteTime(row.created_at) }}</template>
          </el-table-column>
          <el-table-column label="操作" width="104" align="right">
            <template #default="{ row }">
              <request-button link type="primary" @click="load(page, row.id)">查看对比</request-button>
            </template>
          </el-table-column>
        </el-table>
      </div>
      <el-pagination v-if="!selected && !loading && !error && total > pageSize"
        :layout="narrow ? 'prev, slot, next' : 'total, prev, pager, next'"
        :current-page="page" :page-size="pageSize" :total="total" @current-change="load">
        <span>{{ page }} / {{ Math.ceil(total / pageSize) }}</span>
      </el-pagination>
    </section>
  </el-dialog>
</template>

<script setup>
import { nextTick, onBeforeUnmount, ref, shallowRef } from "vue"
import AiRewriteComparison from "./AiRewriteComparison.vue"
import { historyError, rewriteProvider, rewriteSource, rewriteStatus, rewriteTime } from "./aiRewriteComparison.mjs"

const props = defineProps({ api: { type: Object, required: true } })
const open = ref(false)
const loading = ref(false)
const error = ref("")
const rows = shallowRef([])
const total = ref(0)
const page = ref(1)
const pageSize = 10
const selected = ref(null)
const detail = shallowRef(null)
const body = ref(null)
const media = window.matchMedia("(max-width: 920px)")
const narrow = ref(media.matches)
const updateWidth = () => { narrow.value = media.matches }
let pending
let listTop = 0

function show() {
  open.value = true
  updateWidth()
  media.addEventListener("change", updateWidth)
  return load(1)
}

function back() {
  pending?.abort()
  pending = null
  detail.value = null
  selected.value = null
  error.value = ""
  loading.value = false
  nextTick(() => { if (body.value) body.value.scrollTop = listTop })
}

function reset() {
  media.removeEventListener("change", updateWidth)
  listTop = 0
  back()
  rows.value = []
  total.value = 0
  page.value = 1
}

onBeforeUnmount(reset)

async function load(targetPage, id = null) {
  if (loading.value || !open.value) return
  const request = new AbortController()
  pending = request
  if (id && !selected.value) listTop = body.value?.scrollTop || 0
  if (body.value) body.value.scrollTop = 0
  loading.value = true
  page.value = targetPage
  selected.value = id
  error.value = ""
  try {
    const { data } = id
      ? await props.api.getRewriteHistory(id, request.signal)
      : await props.api.listRewriteHistory(targetPage, pageSize, request.signal)
    if (pending !== request) return
    if (id) {
      if (data?.id !== id || typeof data.original_text !== "string" || !Array.isArray(data.calls)) throw new Error()
      detail.value = data
    } else {
      if (!Array.isArray(data?.items) || !Number.isInteger(data.total)) throw new Error()
      rows.value = data.items
      total.value = data.total
    }
  } catch (err) {
    if (pending !== request) return
    if (err?.response?.status === 401 || err?.response?.status === 403 || err?.isSessionCanceled) {
      rows.value = []
      total.value = 0
      selected.value = null
      page.value = 1
    }
    error.value = historyError(err)
  } finally {
    if (pending === request) {
      pending = null
      loading.value = false
    }
  }
}
</script>

<style>
.el-dialog.rewrite-history-dialog { display: flex; flex-direction: column; max-height: calc(100dvh - 32px); }
.rewrite-history-dialog .el-dialog__body { min-height: 0; display: flex; max-height: none; overflow: hidden; }
</style>
<style scoped>
.history-panel { display: flex; flex-direction: column; width: 100%; min-width: 0; }
.history-body { min-height: 0; overflow: auto; overscroll-behavior: contain; }
.history-toolbar, .history-line { display: flex; justify-content: space-between; gap: 8px; flex-wrap: wrap; align-items: center; }
.history-toolbar { margin-bottom: 12px; }
.history-error { display: grid; justify-items: start; gap: 12px; }
.history-cards { list-style: none; margin: 0; padding: 0; }
.history-cards li { border-top: 1px solid var(--el-border-color); padding: 14px 0 6px; overflow-wrap: anywhere; }
.history-cards p { margin: 8px 0; line-height: 1.5; color: var(--el-text-color-primary); }
.history-line strong { flex: 1; min-width: 0; color: var(--el-text-color-primary); }
.history-line .el-button { padding-inline: 4px; }
.history-panel .el-pagination { justify-content: flex-end; margin-top: 12px; }
@media (max-width: 920px) {
  .history-panel .el-button { min-height: 40px; }
  .history-panel .el-pagination { justify-content: space-between; --el-pagination-button-height: 40px; --el-pagination-button-width: 40px; }
}
</style>
