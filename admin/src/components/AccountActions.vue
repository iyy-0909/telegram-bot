<template>
  <request-button link type="primary" @click="action('edit', row)">编辑</request-button>
  <request-button link type="primary" :loading="phrasesLoading" @click="$emit('phrases', row)">常用语</request-button>
  <request-button link type="primary" @click="action('relogin', row)">重新登录</request-button>
  <AssetMore :label="row.name || '账号 #' + row.id" subject="账号" :enabled="row.enabled"
    :toggle="() => action('toggle', { ...row, enabled: !row.enabled })"
    :remove="() => action('delete', row.id)" />
</template>

<script setup>
import AssetMore from "./AssetMore.vue"

defineEmits(["phrases"])
defineProps({ phrasesLoading: Boolean, row: { type: Object, required: true }, action: { type: Function, required: true } })
</script>
