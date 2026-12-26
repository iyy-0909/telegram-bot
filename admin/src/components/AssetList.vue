<template>
  <section class="desk-panel asset-panel" :aria-label="label + '列表'">
    <div class="desk-tools" role="search" :aria-label="label + '筛选'">
      <div class="asset-filters">
        <TableSearch v-model="filters.keyword" :label="kind === 'bots' ? '搜索 Bot' : '搜索' + label" :placeholder="placeholder" />
        <el-select v-model="filters.status" clearable placeholder="状态" :aria-label="label + '状态'">
          <el-option label="正常" value="enabled" />
          <el-option label="已禁用" value="disabled" />
          <el-option v-if="kind === 'support'" label="异常" value="error" />
        </el-select>
        <BotSelect v-if="kind === 'bindings'" v-model="filters.detail" :bots="bots" :only-enabled="false"
          :aria-label="detail.label" :placeholder="detail.label" />
        <el-select v-else v-model="filters.detail" clearable :placeholder="detail.label" :aria-label="detail.label">
          <el-option v-for="(text, value) in detail.options" :key="value" :label="text" :value="value" />
        </el-select>
        <el-button link type="primary" :disabled="!active" aria-label="重置筛选" @click="reset">重置</el-button>
      </div>
    </div>
    <div v-if="$slots.summary" class="asset-summary"><slot name="summary" /></div>
    <div class="asset-results" :class="{ compact }" :aria-busy="loading">
      <el-skeleton v-if="loading && !rows.length" class="asset-loading" :rows="5" animated :aria-label="'正在加载' + label" />
      <div v-else-if="error" class="asset-error" role="alert">
        <el-alert type="error" :title="error" show-icon :closable="false" />
        <request-button :loading="loading" @click="retry">重新加载</request-button>
      </div>
      <el-empty v-else-if="!filtered.length" :image-size="68"
        :description="active && rows.length ? '没有匹配的' + label + '，请调整或重置筛选。' : emptyText" />
      <template v-else>
        <slot :visibleRows="pageRows" :compact="compact" :page="pager.page" />
        <ChannelPager class="desk-pager" :aria-label="label + '分页'" v-bind="pager" :loading="loading" />
      </template>
    </div>
  </section>
</template>

<script setup>
import { computed, onUnmounted, reactive, ref } from "vue"
import ChannelPager from "../../../frontend-shared/ChannelPager.vue"
import { useLocalPages } from "../../../frontend-shared/useLocalPages.mjs"
import { detailFilters, filterAssets } from "../utils/assetFilters.mjs"
import BotSelect from "./BotSelect.vue"

const props = defineProps({
  kind: { type: String, required: true },
  label: { type: String, required: true },
  placeholder: String,
  emptyText: String,
  rows: { type: Array, required: true },
  loading: Boolean,
  bots: Array,
  notifications: Map,
  error: String,
  retry: Function,
})
const filters = reactive({ keyword: "", status: "", detail: "" })
const detail = computed(() => detailFilters[props.kind])
const active = computed(() => Boolean(filters.keyword || filters.status || filters.detail))
const filtered = computed(() => filterAssets(props.kind, props.rows, filters, props))
const { pageRows, pager } = useLocalPages(filtered)
function reset() {
  Object.assign(filters, { keyword: "", status: "", detail: "" })
}

const media = window.matchMedia(props.kind === "accounts" ? "(max-width: 1320px)" : "(max-width: 1260px)")
const compact = ref(media.matches)
const updateLayout = () => { compact.value = media.matches }
media.addEventListener("change", updateLayout)
onUnmounted(() => media.removeEventListener("change", updateLayout))
</script>

<style scoped>
.asset-filters {
  display: grid;
  grid-template-columns: minmax(0, 360px) 128px 144px auto;
  min-width: 0;
  align-items: center;
  gap: 10px;
  width: 100%;
  justify-content: start;
}
.asset-filters .table-search { margin-bottom: 0; }
.asset-filters :deep(.table-search .el-input) { width: 100%; flex: 1; }
.asset-filters .el-select { min-width: 0; width: 100%; }
.asset-filters .el-button { min-width: 40px; }
.asset-loading, .asset-error, .asset-summary { box-sizing: border-box; padding: 0 20px 12px; }
.asset-error { display: flex; align-items: center; gap: 10px; }
.asset-summary { font-size: 13px; color: var(--el-text-color-regular); }
.asset-results :deep(.desk-pager) { margin: 0; padding: 12px 16px; }
.asset-results :deep(.desk-pager > span) { margin-right: auto; }
.asset-results :deep(.record-actions .cell) {
  display: flex; align-items: center; justify-content: center; gap: 6px; padding-inline: 4px;
}
.asset-results :deep(.record-actions .el-button) {
  margin: 0; padding-inline: 4px; min-height: 32px; border-radius: var(--el-border-radius-base);
}
.asset-results :deep(.record-actions .el-button--primary) { color: var(--el-color-primary-dark-2); }
.asset-results :deep(.record-actions .el-button:hover) { background: var(--el-fill-color-light); }
.asset-results :deep(.record-meta) { color: var(--el-text-color-regular); font-size: 13px; }
.asset-results :deep(.record-line) { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.asset-results :deep(.copy-text) { padding: 0; border: 0; background: none; color: var(--el-text-color-regular); gap: 4px; font-size: 13px; }
.asset-results :deep(.copy-text:hover) { color: var(--el-color-primary-dark-2); text-decoration: underline; }

/* Like the channel list, keep each record and its actions together on narrow screens. */
.compact :deep(.el-table) { --el-table-row-hover-bg-color: transparent; }
.compact :deep(.el-table__body), .compact :deep(.el-scrollbar__view) { width: 100% !important; }
.compact :deep(colgroup) { display: none; }
.compact :deep(.el-table__body tbody) { display: block; }
.compact :deep(.el-table__row) {
  display: grid; grid-template-columns: minmax(0, 1fr) auto;
  align-items: center; gap: 6px 10px; padding: 12px;
  border-top: 1px solid var(--el-border-color-lighter);
}
.compact :deep(td.el-table__cell) { display: block; min-width: 0; border: 0; padding: 0; grid-column: 1 / -1; }
.compact :deep(td.el-table__cell:first-child) { grid-column: 1; }
.compact :deep(td.record-state) { grid-area: 1 / 2; text-align: right; }
.compact :deep(.cell) { padding: 0; white-space: normal; overflow-wrap: anywhere; }
.compact :deep(.record-actions .cell) { justify-content: flex-end; flex-wrap: wrap; }
.compact :deep(.record-actions .el-button), .compact :deep(.copy-text) { min-height: 40px; min-width: 40px; }
.compact :deep(.record-label) { color: var(--el-text-color-regular); font-size: 13px; margin-right: 8px; }
.compact :deep(.record-line), .compact :deep(.error-text), .compact :deep(.copy-text span) { white-space: normal; overflow-wrap: anywhere; }
@media (min-width: 720px) {
  .compact :deep(.el-table__row) { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) 240px; gap: 8px 16px; padding: 12px 16px; }
  .compact :deep(td.el-table__cell) { grid-column: auto; }
  .compact :deep(td.record-state) { grid-area: 1 / 2; text-align: left; }
  .compact :deep(td.record-actions) { grid-area: 1 / 3; }
  .compact :deep(td.record-wide) { grid-column: span 2; }
}
@media (max-width: 900px) {
  .asset-loading, .asset-error, .asset-summary { padding-inline: 12px; }
}
@media (max-width: 640px) {
  .asset-filters { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) auto; gap: 8px; }
  .asset-filters .table-search { grid-column: 1 / -1; }
  .asset-results :deep(.desk-pager) { padding-inline: 6px; }
  .asset-results :deep(.desk-pager > span) { margin-right: 0; }
}
</style>
