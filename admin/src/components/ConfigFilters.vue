<template>
  <div class="config-filters desk-tools" role="search" :aria-label="label">
    <TableSearch v-model="keyword" :label="label" :placeholder="placeholder" />
    <el-select v-if="categories.length" v-model="category" clearable aria-label="筛选适用类型" placeholder="全部类型">
      <el-option v-for="name in categories" :key="name" :label="name" :value="name" />
    </el-select>
    <el-select v-model="status" clearable aria-label="筛选启用状态" placeholder="全部状态">
      <el-option label="已启用" value="enabled" />
      <el-option label="已停用" value="disabled" />
    </el-select>
    <el-button v-if="active" link type="primary" @click="reset">重置筛选</el-button>
    <span role="status">{{ active ? count + ' / ' + total : '共 ' + total }} 条</span>
  </div>
</template>

<script setup>
import { computed } from "vue"

defineProps({
  label: { type: String, required: true },
  placeholder: { type: String, required: true },
  count: { type: Number, required: true },
  total: { type: Number, required: true },
  categories: { type: Array, default: () => [] },
})
const keyword = defineModel({ type: String, required: true })
const status = defineModel("status", { type: String, required: true })
const category = defineModel("category", { type: String, default: "" })
const active = computed(() => !!(keyword.value || status.value || category.value))

function reset() {
  keyword.value = ""
  status.value = ""
  category.value = ""
}
</script>

<style scoped>
.config-filters .table-search { flex: 1; max-width: 360px; }
.config-filters .el-select { width: 144px; }
.config-filters > span { font-size: 13px; color: var(--desk-muted); white-space: nowrap; margin-left: auto; }
@media (max-width: 1030px) {
  .config-filters.desk-tools { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)) auto; }
  .config-filters .table-search { grid-column: 1 / 3; max-width: none; }
  .config-filters :deep(.table-search .el-input) { flex-basis: 100%; }
  .config-filters .el-select { width: 100%; }
  .config-filters > span { grid-area: 1 / 3; }
  .config-filters .el-button { padding: 0; grid-column: 3; font-size: 13px; }
}
</style>
