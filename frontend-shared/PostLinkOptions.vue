<template>
  <div class="post-link-options">
    <div class="post-link-match">
      <span>源频道帖子</span>
      <el-icon><Right /></el-icon>
      <strong>对应的目标频道帖子</strong>
    </div>
    <div class="post-link-label">其他链接或找不到对应帖子时</div>
    <el-radio-group
      :model-value="modelValue"
      aria-label="未匹配链接的处理方式"
      @update:model-value="$emit('update:modelValue', $event)"
    >
      <el-radio value="keep">保留原链接</el-radio>
      <el-radio value="delete">删除链接及显示文字</el-radio>
    </el-radio-group>
  </div>
</template>

<script setup>
import { Right } from "@element-plus/icons-vue"

defineProps({ modelValue: { type: String, default: "keep" } })
defineEmits(["update:modelValue"])
</script>

<style scoped>
.post-link-options {
  width: 100%;
  line-height: 1.5;
  color: var(--el-text-color-regular);
}
.post-link-match {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 12px;
  border-radius: var(--el-border-radius-base);
  background: var(--el-fill-color-light);
}
.post-link-match strong { color: var(--el-text-color-primary); }
.post-link-label { margin: 16px 0 4px; }
.post-link-options :deep(.el-radio-group) { display: flex; gap: 0 24px; }
.post-link-options :deep(.el-radio) { margin: 0; min-height: 40px; }
@media (max-width: 520px) {
  .post-link-options :deep(.el-radio) { width: 100%; min-height: 44px; }
}
</style>
