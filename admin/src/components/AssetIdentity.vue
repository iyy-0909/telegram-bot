<template>
  <div class="asset-identity">
    <span class="desk-identity" :style="channelAvatarStyle(row)" aria-hidden="true">{{ initial }}</span>
    <div class="asset-caption">
      <div class="asset-name">
        <strong class="record-line" :title="name">{{ name }}</strong>
        <span class="record-meta">#{{ row.id }}</span>
      </div>
      <CopyText v-if="username" :value="username" />
      <span v-else class="record-meta">{{ fallback }}</span>
    </div>
  </div>
</template>

<script setup>
import { computed } from "vue"
import { channelAvatarStyle } from "../../../frontend-shared/channelCard.mjs"
import CopyText from "./CopyText.vue"

const props = defineProps({
  row: { type: Object, required: true },
  username: String,
  fallback: { type: String, default: "无用户名" },
})
const name = computed(() => props.row.name || props.username || "未命名")
const initial = computed(() => Array.from(name.value.trim().replace(/^@/, ""))[0]?.toUpperCase() || "·")
</script>

<style scoped>
.asset-identity, .asset-name { display: flex; align-items: center; gap: 10px; }
.asset-name { gap: 6px; }
.asset-caption, .asset-name strong { min-width: 0; }
.asset-caption { flex: 1; }
.asset-name strong { color: var(--el-text-color-primary); font-weight: 600; }
.asset-name span { flex: none; }
.asset-caption :deep(.copy-text) { display: flex; }
</style>
