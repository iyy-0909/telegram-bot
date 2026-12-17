<template>
  <div class="rewrite-ratio-field">
    <div class="rewrite-ratio-field__top">
      <div>
        <div class="rewrite-ratio-field__value">{{ ratioValue }}% · {{ level.label }}</div>
        <div class="rewrite-ratio-field__summary">{{ level.summary }}</div>
      </div>
      <el-input-number
        v-model="ratioValue"
        :min="0"
        :max="100"
        :step="isDeepSeek ? 5 : 1"
        controls-position="right"
        aria-label="AI 改写比例"
      />
    </div>

    <el-slider
      v-model="ratioValue"
      :min="0"
      :max="100"
      :step="isDeepSeek ? 5 : 1"
      :format-tooltip="formatTooltip"
      :format-value-text="formatTooltip"
      aria-label="AI 改写比例滑块"
    />

    <div v-if="isDeepSeek" class="rewrite-ratio-field__scale" aria-hidden="true">
      <span>0% 仅排版</span>
      <span>50% 适度整理</span>
      <span>100% 加强排版</span>
    </div>
    <div v-else class="rewrite-ratio-field__scale rewrite-ratio-field__ticks" aria-hidden="true">
      <span v-for="point in [0, 20, 40, 60, 80, 100]" :key="point">{{ point }}%</span>
    </div>
    <div v-if="isDeepSeek" class="rewrite-ratio-field__help">
      0% 只调整版式、表情和加粗。比例越高，整篇布局调整越明显，可少量润色措辞。大致内容、价格、地址、联系方式和链接保持不变，不按比例替换原文字数。
    </div>
    <div v-else class="rewrite-ratio-field__help">
      比例表示改写强度，不按字数替换。所有档位都保留敏感原词、价格、地址、时间、联系方式、链接和适用条件。
    </div>
  </div>
</template>

<script setup>
import { computed } from "vue"
import { rewriteRatioInfo } from "./aiRewriteRatio.mjs"

const props = defineProps({
  provider: { type: String, required: true },
  modelValue: {
    type: Number,
    default: 70,
  },
})

const emit = defineEmits(["update:modelValue"])

const ratioValue = computed({
  get() {
    return clampRatio(props.modelValue)
  },
  set(value) {
    emit("update:modelValue", clampRatio(value))
  },
})

const isDeepSeek = computed(() => props.provider === "deepseek")
const level = computed(() => rewriteRatioInfo(props.provider, ratioValue.value))

function clampRatio(value) {
  const numberValue = Number(value)
  if (!Number.isFinite(numberValue)) return 70
  return Math.max(0, Math.min(100, Math.round(numberValue)))
}

function formatTooltip(value) {
  return `${value}% · ${rewriteRatioInfo(props.provider, value).label}`
}
</script>

<style scoped>
.rewrite-ratio-field {
  width: 100%;
  min-width: 0;
}

.rewrite-ratio-field__top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}

.rewrite-ratio-field__value {
  color: var(--el-text-color-primary);
  font-weight: 600;
  line-height: 1.5;
}

.rewrite-ratio-field__summary,
.rewrite-ratio-field__help,
.rewrite-ratio-field__scale {
  color: var(--el-text-color-regular);
  font-size: var(--el-font-size-small);
  line-height: 1.5;
}

.rewrite-ratio-field__top :deep(.el-input-number) {
  flex: 0 0 120px;
  width: 120px;
}

.rewrite-ratio-field :deep(.el-slider) {
  width: auto;
  margin: 8px calc(var(--el-component-size-large) / 2) 0;
}

.rewrite-ratio-field__scale {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  margin-top: -4px;
}

.rewrite-ratio-field__ticks {
  gap: 0;
}

.rewrite-ratio-field__ticks span {
  width: var(--el-component-size-large);
  text-align: center;
}

.rewrite-ratio-field__help {
  margin-top: 8px;
}

@media (max-width: 600px) {
  .rewrite-ratio-field__top {
    align-items: flex-start;
    flex-direction: column;
    gap: 8px;
  }

  .rewrite-ratio-field__top :deep(.el-input-number) {
    flex: 0 0 auto;
    width: 100%;
  }
}
</style>
