<template>
  <div class="ai-prompt-select">
    <el-select :model-value="mode" :disabled="disabled" aria-label="提示词模式" class="full-width" @update:model-value="emit('update:mode', $event)">
      <el-option :label="promptLabel(profile)" value="auto" />
      <el-option label="匹配分类模板，手动设定比例" value="routed" />
      <el-option label="固定提示词" value="fixed" />
    </el-select>
    <div v-if="mode === 'auto' && autoUsesProvider(profile)" class="field-help">
      按{{ profile.name }}的{{ profile.rewrite_prompt ? "专属" : "默认" }}提示词改写整篇正文，自动判断力度。
      可在「模型供应商」中编辑该 AI 的写作要求。
    </div>
    <div v-else-if="mode !== 'fixed'" class="field-help">
      <span v-if="mode === 'auto'">未填写 DeepSeek 专属改写提示词，按分类模板和比例处理。</span>
      <span v-else>使用分类模板和改写比例，同时应用该供应商的专属要求。</span>
      同类型采用最近保存且启用的提示词，未配置时使用内置规则。通常需要两次 AI 调用。
      <div v-for="category in aiContentTypes" :key="category.value" class="routing-line">
        <span>{{ category.label }}</span><span>{{ matchedName(category.value) }}</span>
      </div>
    </div>
    <el-select
      v-else
      v-model="selectValue"
      class="full-width"
      placeholder="系统默认提示词"
      aria-label="选择改写提示词"
      :disabled="disabled"
    >
      <el-option v-if="legacy" label="沿用此任务的自定义提示词" :value="-1" />
      <el-option :label="systemDefaultLabel" :value="0" />
      <el-option v-if="missing" :label="`原提示词 #${selectValue} 不可用`" :value="selectValue" disabled />
      <el-option
        v-for="prompt in prompts"
        :key="prompt.id"
        :label="promptOptionLabel(prompt)"
        :value="prompt.id"
        :disabled="!prompt.enabled && Number(prompt.id) !== Number(selectValue)"
      />
    </el-select>

    <div v-if="mode === 'fixed' && selectValue === -1" class="field-help">
      <details><summary>查看原自定义提示词</summary>{{ legacy }}</details>
      选择其他提示词并保存后，将替换原自定义内容。
    </div>
    <div v-else-if="mode === 'fixed' && (missing || selected?.enabled === false)" class="field-help">
      此提示词不可用，改写将使用{{ legacy ? "原自定义提示词" : "系统默认提示词" }}。可重新选择。
    </div>
    <div v-else-if="mode === 'fixed'" class="field-help">
      按所选模板和供应商的专属要求改写。选择“系统默认提示词”会跟随提示词库的默认项。
    </div>
  </div>
</template>

<script setup>
import { computed } from "vue"
import { aiContentTypes } from "./aiContentTypes.mjs"
import { autoUsesProvider, promptLabel } from "./aiProviders.mjs"

const props = defineProps({
  profile: { type: Object, required: true },
  mode: { type: String, default: "auto" },
  legacy: { type: String, default: "" },
  modelValue: {
    type: [Number, String],
    default: null,
  },
  prompts: {
    type: Array,
    default: () => [],
  },
  disabled: {
    type: Boolean,
    default: false,
  },
})

const emit = defineEmits(["update:modelValue", "update:mode", "update:legacy"])

function matchedName(category) {
  const candidates = props.prompts.filter((prompt) => prompt.enabled && prompt.content_type === category)
  candidates.sort((a, b) => String(b.updated_at).localeCompare(String(a.updated_at)) || b.id - a.id)
  return candidates[0]?.name || "内置规则"
}

const defaultPrompt = computed(() => props.prompts.find((prompt) => prompt.is_default))

const systemDefaultLabel = computed(() => {
  const name = defaultPrompt.value?.name
  return name && name !== "系统默认提示词"
    ? `系统默认提示词（${name}）`
    : "系统默认提示词"
})

const selectValue = computed({
  get() {
    const id = Number(props.modelValue)
    return Number.isInteger(id) && id > 0 ? id : props.legacy ? -1 : 0
  },
  set(value) {
    const id = Number(value)
    if (id !== -1 && props.legacy) emit("update:legacy", "")
    emit("update:modelValue", Number.isInteger(id) && id > 0 ? id : null)
  },
})

const selected = computed(() => props.prompts.find(item => Number(item.id) === selectValue.value))
const missing = computed(() => selectValue.value > 0 && !selected.value)

function promptOptionLabel(prompt) {
  const suffixes = []
  if (prompt.is_default) suffixes.push("默认")
  if (!prompt.enabled) suffixes.push("已停用")
  return suffixes.length ? `${prompt.name}（${suffixes.join("、")}）` : prompt.name
}
</script>

<style scoped>
.ai-prompt-select,
.full-width {
  width: 100%;
  min-width: 0;
}

details { overflow-wrap: anywhere; white-space: pre-wrap; }
summary { cursor: pointer; color: var(--el-color-primary); }
.routing-line span:first-child { flex-shrink: 0; }

.full-width + .full-width { margin-top: 8px; }
.routing-line { display: flex; justify-content: space-between; gap: 12px; padding-top: 4px; }
.routing-line span:last-child { overflow-wrap: anywhere; text-align: right; }

.field-help {
  margin-top: 6px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 1.6;
}
</style>
