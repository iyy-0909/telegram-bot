<template>
  <nav v-if="total" class="channel-pager" aria-label="频道分页">
    <span role="status">共 {{ total }} 条</span>
    <el-select :model-value="pageSize" :disabled="loading" aria-label="每页条数" @change="size => change(1, size)">
      <el-option v-for="size in [10, 20, 50]" :key="size" :value="size" :label="size + ' 条/页'" />
    </el-select>
    <el-pagination :current-page="page" :page-size="pageSize" :total="total" :pager-count="5"
      :disabled="loading" layout="prev, pager, next" background @update:current-page="next => change(next, pageSize)" />
  </nav>
</template>
<script setup>
defineProps({ total: Number, page: Number, pageSize: Number, loading: Boolean, change: Function })
</script>
<style scoped>
.channel-pager {
  display: flex; align-items: center; justify-content: flex-end; flex-wrap: wrap;
  gap: 10px; margin: 12px 0; color: var(--el-text-color-regular); font-size: var(--el-font-size-base);
}
.channel-pager .el-select { width: 108px; }
.channel-pager :deep(.el-pagination) { flex-wrap: wrap; justify-content: center; row-gap: 4px; }
.channel-pager :deep(.el-pagination.is-background .el-pager li),
.channel-pager :deep(.el-pagination.is-background button) { margin: 0 2px; }
@media (max-width: 600px) {
  .channel-pager { justify-content: center; }
  .channel-pager :deep(.el-pagination) { width: 100%; --el-pagination-button-height: 36px; }
}
</style>
