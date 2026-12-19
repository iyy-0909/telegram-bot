<template>
  <div class="account-actions">
    <request-button link type="primary" @click="action('edit', row)">编辑</request-button>
    <request-button link type="primary" :loading="phrasesLoading" @click="$emit('phrases', row)">常用语</request-button>
    <request-button link type="primary" @click="action('relogin', row)">重新登录</request-button>
    <request-button link type="primary" @click="action('toggle', { ...row, enabled: !row.enabled })">
      {{ row.enabled ? "禁用" : "启用" }}
    </request-button>
    <request-button link type="danger" @click="action('delete', row.id)">删除</request-button>
  </div>
</template>

<script setup>
defineEmits(["phrases"])
defineProps({ phrasesLoading: Boolean, row: { type: Object, required: true }, action: { type: Function, required: true } })
</script>

<style scoped>
.account-actions { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 6px; }
.account-actions .el-button { margin: 0; }
@media (max-width: 1350px) {
  .account-actions .el-button { min-height: 40px; }
}
</style>
