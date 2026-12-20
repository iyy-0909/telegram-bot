<template>
  <el-input v-if="raw" :model-value="modelValue" type="textarea" :rows="5"
    aria-label="替换规则原文" @update:model-value="emit('update:modelValue', $event)" />
  <div v-else class="replace-rules-editor" :class="{ compact }">
    <div
      v-for="(rule, index) in rules"
      :key="rule.id"
      class="rule-row"
    >
      <el-switch
        v-model="rule.enabled"
        :aria-label="'启用第 ' + (index + 1) + ' 条规则'"
        @change="syncValue"
      />

      <el-select
        v-model="rule.type"
        aria-label="处理方式"
        class="rule-type"
        @change="syncValue"
      >
        <el-option label="替换文本" value="replace" />
        <el-option label="删除整行" value="delete_line" />
      </el-select>

      <el-input
        v-model="rule.match"
        class="rule-match"
        placeholder="命中文本"
        @input="syncValue"
      />

      <el-input
        v-if="rule.type === 'replace'"
        v-model="rule.value"
        class="rule-value"
        placeholder="替换为"
        @input="syncValue"
      />
      <div
        v-else-if="!compact"
        class="rule-value"
      />

      <el-button
        class="remove-rule"
        type="danger"
        text
        @click="removeRule(index)"
      >
        删除
      </el-button>
    </div>

    <el-button
      type="primary"
      plain
      @click="addRule"
    >
      添加规则
    </el-button>
  </div>
</template>

<script setup>
import { ref, watch } from "vue"

const props = defineProps({
  compact: Boolean,
  modelValue: {
    type: String,
    default: "{}",
  },
})

const emit = defineEmits([
  "update:modelValue",
])

const rules = ref([])
const raw = ref(false)
const lastEmitted = ref("")

function createRule(data = {}) {
  return {
    id: `${Date.now()}-${Math.random()}`,
    type: data.type === "delete_line" ? "delete_line" : "replace",
    match: String(data.match ?? ""),
    value: String(data.value ?? ""),
    enabled: data.enabled !== false,
  }
}

function parseRules(value) {
  const parsed = JSON.parse(value.trim() || "{}")
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) throw new Error("替换规则格式无效")

  if (Array.isArray(parsed.rules)) {
    return parsed.rules.map(createRule)
  }

  const items = []

  if (parsed.replace || parsed.delete_lines) {
    Object.entries(parsed.replace || {}).forEach(([match, replacement]) => {
      items.push(createRule({
        type: "replace",
        match,
        value: replacement,
      }))
    })

    ;(parsed.delete_lines || []).forEach((match) => {
      items.push(createRule({
        type: "delete_line",
        match,
      }))
    })

    return items
  }

  Object.entries(parsed || {}).forEach(([match, replacement]) => {
    items.push(createRule({
      type: "replace",
      match,
      value: replacement,
    }))
  })

  return items
}

function serializeRules() {
  return JSON.stringify(
    {
      version: 2,
      // A mobile tab switch unmounts this editor. Keep the entire draft until validation.
      rules: rules.value
        .filter((rule) => props.compact || rule.match.trim())
        .map((rule) => ({
          type: rule.type,
          match: props.compact ? rule.match : rule.match.trim(),
          value: rule.type === "replace" ? rule.value : "",
          enabled: rule.enabled !== false,
        })),
    },
    null,
    2,
  )
}

function syncValue() {
  const value = serializeRules()
  lastEmitted.value = value
  emit("update:modelValue", value)
}

function addRule() {
  rules.value.push(createRule())
  syncValue()
}

function removeRule(index) {
  rules.value.splice(index, 1)
  syncValue()
}

watch(
  () => props.modelValue,
  (value) => {
    if (raw.value || value === lastEmitted.value) return
    try {
      rules.value = parseRules(value || "{}")
    } catch {
      rules.value = []
      raw.value = props.compact
    }
  },
  {
    immediate: true,
  },
)
</script>

<style scoped>
.replace-rules-editor {
  display: flex;
  flex-direction: column;
  gap: 8px;
  width: 100%;
}

.rule-row {
  align-items: center;
  display: grid;
  gap: 8px;
  grid-template-columns: 48px 112px minmax(150px, 1fr) minmax(140px, 1fr) 56px;
}

.rule-type,
.rule-match,
.rule-value {
  width: 100%;
}

.compact .rule-row {
  grid-template-columns: 44px minmax(0, 1fr) 56px;
  padding: 8px 0 12px;
  border-bottom: 1px solid var(--el-border-color-lighter);
}
.compact .rule-match, .compact .rule-value { grid-column: 1 / -1; }
.compact .remove-rule { grid-column: 3; grid-row: 1; }
.compact .el-button { min-height: 44px; }
@media (max-width: 720px) {
  .rule-row { grid-template-columns: 44px minmax(0, 1fr) 56px; }
  .rule-match, .rule-value { grid-column: 1 / -1; }
  .remove-rule { grid-column: 3; grid-row: 1; }
}
</style>
