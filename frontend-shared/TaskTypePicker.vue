<template>
  <component :is="mobile ? ElDrawer : ElDialog" v-model="visible"
    title="选择任务类型" class="task-type-picker" append-to-body destroy-on-close
    v-bind="mobile ? { direction: 'btt', size: 'auto' } : { alignCenter: true, width: 'min(470px, calc(100vw - 24px))' }"
    :show-close="!pending" :close-on-click-modal="!pending" :close-on-press-escape="!pending">
    <p v-if="channel" class="destination">目标频道 · {{ channel.title || channel.username || channel.chat_id }}</p>
    <div class="choices">
      <request-button v-for="tab in tabs" :key="tab.key" native class="task-choice"
        :disabled="!!pending" @click="choose(tab.key)">
        <el-icon class="icon"><component :is="icons[tab.desktop]" /></el-icon>
        <span><strong>{{ tab.label }}</strong><small>{{ tab.hint }}</small></span>
        <el-icon><ArrowRight /></el-icon>
      </request-button>
    </div>
  </component>
</template>

<script setup>
import { ref } from "vue"
import { ElDialog, ElDrawer } from "element-plus"
import { ArrowRight, Clock, CopyDocument, Document, Headset } from "@element-plus/icons-vue"

const props = defineProps({
  tabs: { type: Array, required: true },
  create: { type: Function, required: true },
  mobile: Boolean,
})
const icons = { "single-clone": Document, clone: CopyDocument, rules: Headset, "scheduled-tasks": Clock }
const visible = ref(false)
const pending = ref("")
const channel = ref(null)

function open(target = null) {
  if (pending.value || !props.tabs.length) return
  channel.value = target
  visible.value = true
}
async function choose(key) {
  if (pending.value || !props.tabs.some(tab => tab.key === key)) return
  pending.value = key
  try {
    await props.create(key, channel.value)
    visible.value = false
  } finally {
    pending.value = ""
  }
}
defineExpose({ open })
</script>

<style scoped>
:global(.task-type-picker.el-drawer) { max-height: 92dvh; }
:global(.task-type-picker .el-drawer__header) { margin-bottom: 0; }
.destination { margin: 0 0 12px; color: var(--el-text-color-regular); overflow-wrap: anywhere; }
.choices { display: grid; gap: 10px; }
.task-choice {
  display: flex; align-items: center; gap: 14px; width: 100%; padding: 14px;
  font: inherit; text-align: left; line-height: 1.5; color: var(--el-text-color-regular);
  background: var(--el-bg-color); border: 1px solid var(--el-border-color-light);
  border-radius: 8px; cursor: pointer;
}
.task-choice:enabled:is(:hover, :focus-visible) { border-color: var(--el-color-primary); background: var(--el-color-primary-light-9); }
.task-choice:disabled { cursor: wait; opacity: .7; }
.icon { font-size: 20px; padding: 9px; border-radius: 8px; background: var(--el-color-primary-light-9); color: var(--el-color-primary); box-sizing: content-box; }
.task-choice[aria-busy="true"] .icon { display: none; }
.task-choice > span:not(.request-button-spinner) { flex: 1; min-width: 0; }
strong, small { display: block; }
strong { font-size: 15px; color: var(--el-text-color-primary); }
small { margin-top: 2px; font-size: 13px; }
</style>
