<template>
  <el-dropdown trigger="click" placement="bottom-end" :persistent="false" :disabled="busy" @command="run">
    <el-button link class="asset-more" :loading="busy" :aria-label="'更多操作 · ' + label" title="更多操作">
      <el-icon v-if="!busy"><MoreFilled /></el-icon>
    </el-button>
    <template #dropdown>
      <el-dropdown-menu class="asset-menu">
        <el-dropdown-item command="toggle" :icon="enabled ? VideoPause : VideoPlay">
          {{ enabled ? '停用' : '启用' }}{{ subject }}
        </el-dropdown-item>
        <el-dropdown-item command="remove" :icon="Delete" class="danger" divided>删除{{ removeSubject || subject }}</el-dropdown-item>
      </el-dropdown-menu>
    </template>
  </el-dropdown>
</template>

<script setup>
import { ref } from "vue"
import { ElMessage, ElMessageBox } from "element-plus"
import { Delete, MoreFilled, VideoPause, VideoPlay } from "@element-plus/icons-vue"

const props = defineProps({
  label: String,
  subject: String,
  removeSubject: String,
  enabled: Boolean,
  disableNotice: String,
  toggle: { type: Function, required: true },
  remove: { type: Function, required: true },
})
const busy = ref(false)

async function run(action) {
  if (busy.value) return
  busy.value = true
  try {
    if (action === "remove") {
      await props.remove()
    } else if (action === "toggle") {
      // Account changes use the parent's impact dialog instead.
      if (props.enabled && props.disableNotice) {
        await ElMessageBox.confirm(props.disableNotice, "确认停用", {
          type: "warning", confirmButtonText: "停用", cancelButtonText: "取消",
        })
      }
      await props.toggle()
    }
  } catch (error) {
    if (error === "cancel" || error === "close" || error?.code === "ERR_CANCELED") return
    const detail = error?.response?.data?.detail
    ElMessage.error(typeof detail === "string" ? detail : error?.message || "操作失败，请重试")
  } finally {
    busy.value = false
  }
}
</script>

<style scoped>
.asset-more { min-width: 32px; font-size: 16px; }
.asset-menu :deep(.el-dropdown-menu__item) { min-height: 38px; }
.asset-menu :deep(.danger) { color: var(--el-color-danger-dark-2); }
@media (max-width: 900px) {
  .asset-menu :deep(.el-dropdown-menu__item) { min-height: 44px; }
}
</style>
