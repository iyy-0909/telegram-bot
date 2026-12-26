<template>
  <section v-loading="loading" class="review-list">
    <div class="filters desk-tools" role="search" aria-label="套餐申请筛选">
      <el-input v-model="keyword" :prefix-icon="Search" clearable placeholder="搜索用户名 / 账号 ID / 申请编号" aria-label="搜索套餐申请" />
      <el-select v-model="state" aria-label="申请状态">
        <el-option label="全部状态" value="all" />
        <el-option v-for="([label], key) in planStates" :key="key" :value="key" :label="label" />
      </el-select>
      <request-button link type="primary" :disabled="!hasFilters" @click="resetFilters">重置筛选</request-button>
    </div>
    <el-table :data="visibleRequests" class="desk-table" max-height="580" row-key="id"
      :empty-text="hasFilters ? '没有匹配的套餐申请，请调整或重置筛选。' : '暂无套餐申请。'">
      <el-table-column label="用户名" prop="username" min-width="190" show-overflow-tooltip>
        <template #default="{ row }">
          <div class="applicant">
            <span class="desk-identity" aria-hidden="true">{{ Array.from(row.username || "用户")[0].toUpperCase() }}</span>
            <div class="applicant-label">
              <strong :title="row.username">{{ row.username || "用户" }}</strong>
              <small>账号 #{{ row.user_id }}</small>
            </div>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="申请编号" width="90"><template #default="{row}">#{{ row.id }}</template></el-table-column>
      <el-table-column label="申请内容" min-width="140">
        <template #default="{row}">{{ label(row) }}</template>
      </el-table-column>
      <el-table-column label="申请时间" width="175">
        <template #default="{row}">{{ planTime(row.created_at) }}</template>
      </el-table-column>
      <el-table-column label="原到期时间" width="175">
        <template #default="{row}">{{ row.previous_expiry ? planTime(row.previous_expiry) : "永久有效" }}</template>
      </el-table-column>
      <el-table-column label="状态" width="100" align="center">
        <template #default="{ row }">
          <el-tag :type="planStates[row.status]?.[1] || 'info'" size="small">{{ planStates[row.status]?.[0] || "未知" }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="审核结果" min-width="185" show-overflow-tooltip>
        <template #default="{row}">{{ row.reason || planTime(row.granted_until) }}</template>
      </el-table-column>
      <el-table-column label="操作" width="100" align="center" fixed="right">
        <template #default="{row}">
          <request-button link type="primary" @click="open(row)">{{ row.status === "pending" ? "审核" : "详情" }}</request-button>
        </template>
      </el-table-column>
    </el-table>
    <div v-if="filtered.length" class="desk-pager">
      <span role="status">共 {{ filtered.length }} 条</span>
      <el-pagination v-model:current-page="page" layout="prev, pager, next" background :pager-count="5" :page-size="10" :total="filtered.length" :disabled="loading" />
    </div>

    <el-dialog v-model="visible" class="form-dialog" align-center :title="pending ? '审核套餐申请' : '申请详情'" width="min(480px, 94vw)"
      append-to-body destroy-on-close :close-on-click-modal="false" :show-close="!saving" :close-on-press-escape="!saving">
      <template v-if="selected">
        <el-descriptions :column="1" border label-width="108px" class="review-info">
          <el-descriptions-item label="账号">{{ selected.username }} · #{{ selected.user_id }}</el-descriptions-item>
          <el-descriptions-item label="申请内容">{{ label(selected) }} · #{{ selected.id }}</el-descriptions-item>
          <el-descriptions-item label="申请时间">{{ planTime(selected.created_at) }}</el-descriptions-item>
          <el-descriptions-item v-if="selected.reviewed_at" label="处理时间">{{ planTime(selected.reviewed_at) }}</el-descriptions-item>
          <el-descriptions-item v-if="selected.reviewer_id" label="审核人">管理员 #{{ selected.reviewer_id }}</el-descriptions-item>
          <el-descriptions-item v-if="selected.granted_until" label="开通至">{{ planTime(selected.granted_until) }}</el-descriptions-item>
          <el-descriptions-item v-if="selected.reason" label="拒绝原因">{{ selected.reason }}</el-descriptions-item>
        </el-descriptions>
        <el-form v-if="pending" label-position="top">
          <el-form-item label="审核决定" required>
            <el-radio-group v-model="decision" :disabled="saving">
              <el-radio-button value="approved">通过</el-radio-button>
              <el-radio-button value="rejected">拒绝</el-radio-button>
            </el-radio-group>
          </el-form-item>
          <el-alert v-if="decision === 'approved'" type="warning" :closable="false" show-icon
            :title="'预计开通至 ' + preview" :description="carry ? '从原付费到期日顺延，确认后立即生效。' : '从审核通过时起算，确认后立即生效。'" />
          <el-form-item v-if="decision === 'rejected'" label="拒绝原因" required :error="reasonError">
            <el-input v-model="reason" type="textarea" :rows="3" :disabled="saving" placeholder="填写用户可以看到的原因" maxlength="200" show-word-limit @input="reasonError = ''" />
          </el-form-item>
        </el-form>
        <el-alert v-if="error" type="error" :closable="false" :title="error" />
      </template>
      <template #footer>
        <request-button :disabled="saving" @click="visible = false">关闭</request-button>
        <request-button v-if="pending" :type="decision === 'rejected' ? 'danger' : 'primary'" :disabled="!decision" :loading="saving" @click="review">
          {{ decision === 'approved' ? '确认开通' : decision === 'rejected' ? '确认拒绝' : '提交审核' }}
        </request-button>
      </template>
    </el-dialog>
  </section>
</template>

<script setup>
import { useRequestEmit } from '../../../frontend-shared/requestActions.mjs'
import { computed, ref, watch } from "vue"
import { Search } from "@element-plus/icons-vue"
import { ElMessage } from "element-plus"
import { reviewPlanRequest } from "../api/userAccess"
import { planStates, planTime, extendedExpiry } from "../../../frontend-shared/planApi.mjs"

const props = defineProps({
  requestActions: { type: Object, default: () => ({}) },
  rows: { type: Array, required: true },
  loading: Boolean,
})
const rawEmit = defineEmits(["reviewed"])
const emit = useRequestEmit(rawEmit, props)
const keyword = ref("")
const state = ref("all")
const hasFilters = computed(() => !!keyword.value || state.value !== "all")
const page = ref(1)
const selected = ref(null)
const visible = ref(false)
const decision = ref("")
const reason = ref("")
const reasonError = ref("")
const error = ref("")
const saving = ref(false)
const pending = computed(() => selected.value?.status === "pending")
const carry = computed(() => selected.value.kind === "renew" && Date.parse(selected.value.previous_expiry) > Date.now())
const preview = computed(() => planTime(extendedExpiry(carry.value ? selected.value.previous_expiry : null, selected.value.days)))
const filtered = computed(() => {
  const term = keyword.value.trim().toLowerCase().replace(/^#/, "")
  return props.rows.filter(row => (state.value === "all" || row.status === state.value) &&
    (!term || (row.username || "").toLowerCase().includes(term) || [String(row.id), String(row.user_id)].includes(term)))
})
const visibleRequests = computed(() => filtered.value.slice((page.value - 1) * 10, page.value * 10))
watch([keyword, state], () => { page.value = 1 })
watch(filtered, rows => { page.value = Math.min(page.value, Math.ceil(rows.length / 10) || 1) })
function resetFilters() {
  keyword.value = ""
  state.value = "all"
}
function label(row) {
  return `${row.kind === "renew" ? "续期" : "开通"}付费版 ${row.days} 天`
}
function open(row) {
  selected.value = row
  reason.value = reasonError.value = decision.value = error.value = ""
  visible.value = true
}
async function review() {
  if (saving.value || !pending.value || !decision.value) return
  if (decision.value === "rejected" && !reason.value.trim()) {
    reasonError.value = "请填写拒绝原因"
    return
  }
  saving.value = true
  error.value = ""
  try {
    const { data } = await reviewPlanRequest(selected.value.id, decision.value, decision.value === "rejected" ? reason.value.trim() : "")
    ElMessage.success(data.item.status === "approved" ? "付费版已开通至 " + planTime(data.item.granted_until) : "已拒绝申请")
    visible.value = false
    await emit("reviewed", data.item)
  } catch (err) {
    const detail = err.response?.data?.detail
    error.value = typeof detail === "string" ? detail : "审核结果未确认，请刷新后核对"
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.review-list { min-width: 0; container-type: inline-size; }
.filters { display: grid; grid-template-columns: minmax(0, 360px) 140px max-content; justify-content: start; }
.filters > * { min-width: 0; }
.applicant { display: flex; align-items: center; gap: 10px; }
.applicant-label { min-width: 0; line-height: 1.5; }
.applicant-label strong { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--el-text-color-primary); }
.applicant-label small { color: var(--el-text-color-regular); }
.review-info { margin-bottom: 16px; overflow-wrap: anywhere; }
@container (max-width: 520px) {
  .filters { grid-template-columns: minmax(0, 1fr) max-content; }
  .filters .el-input { grid-column: 1 / -1; }
}
</style>
