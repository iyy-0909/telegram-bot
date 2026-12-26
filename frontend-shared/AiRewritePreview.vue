<template>
  <el-card shadow="never" class="preview-card">
    <template #header><strong>文案试写</strong></template>
    <p class="help">
      试写使用所选供应商的默认模型，可能产生费用。结果不符合要求时自动重试一次，内容不会发送到频道。
    </p>
    <el-form label-position="top" :disabled="loading" @submit.prevent="runPreview">
      <el-form-item label="源文案" :error="inputError">
        <el-input v-model="text" type="textarea" :rows="5" maxlength="16000" show-word-limit placeholder="粘贴需要改写的源正文" />
      </el-form-item>
      <div class="preview-options">
        <el-form-item label="模型供应商">
          <el-select v-model="provider" aria-label="试写模型供应商">
            <el-option v-for="row in profiles" :key="row.id" :value="row.id" :label="row.name" />
          </el-select>
        </el-form-item>
        <el-form-item label="最大输出字数"><el-input-number v-model="maxChars" :min="100" :max="4000" /></el-form-item>
      </div>
      <el-alert v-if="selected.unavailable || !selected.configured" type="warning" :closable="false" class="preview-warning"
        :title="selected.unavailable ? '请先刷新供应商列表。' : '请在模型供应商中保存密钥后试写。'" />
      <el-form-item label="改写方式">
        <el-select v-model="promptMode" aria-label="试写改写方式">
          <el-option :label="promptLabel(selected)" value="auto" />
          <el-option label="匹配分类模板，手动设定比例" value="routed" />
        </el-select>
        <div v-if="!selected.unavailable" class="preview-hint">
          {{ selected.model }} · {{ useRatio ? "按分类模板和比例改写" : "按供应商提示词改写整篇正文" }}
          {{ selected.rewrite_prompt ? "（已应用专属要求）" : "" }}
        </div>
      </el-form-item>
      <el-form-item v-if="useRatio" label="改写比例">
        <AiRewriteRatioField v-model="rewriteRatio" :provider="provider" />
      </el-form-item>
      <request-button type="primary" :loading="loading" :disabled="!selected.configured" native-type="submit">{{ loading ? "正在分析并改写…" : "分析并试写" }}</request-button>
    </el-form>
    <div ref="feedback" class="feedback-anchor" />
    <el-alert v-if="error" class="feedback" type="error" :title="error" :closable="false" show-icon />
    <div v-if="result" class="preview-result" aria-live="polite">
      <el-alert v-if="result.analysis_fallback" title="分析未完成，已按“混合或未知”分类试写。" :description="result.analysis_error || '无法确定分类，已使用兜底提示词；通用保护规则仍生效。'" type="warning" :closable="false" show-icon />
      <el-alert v-if="!error && result.status === 'preserved'" title="本次按规则保留原文" :description="result.rewrite_reason" type="info" :closable="false" show-icon />
      <el-alert v-else-if="!error && result.status === 'rewritten' && result.text" title="改写完成，可检查下方结果。" :description="result.rewrite_retried ? '已自动调整后重新试写一次。' : ''" type="success" :closable="false" show-icon />
      <el-alert v-if="result.history_saved === false" title="本次对比未保存，请在离开前复制所需内容。" type="warning" :closable="false" show-icon />
      <AiRewriteComparison v-if="result.original_text != null" :record="result" />
      <el-collapse>
        <el-collapse-item v-if="result.text && !error" :title="result.status === 'preserved' ? '原文预览' : '试写效果（Telegram 排版）'" name="formatted">
          <section class="formatted-result">
            <TelegramTextPreview :text="result.text" />
          </section>
        </el-collapse-item>
        <el-collapse-item v-if="result.matches?.length" title="查看各段使用的提示词" name="matches">
          <div v-for="(match, index) in result.matches" :key="match.segment_id" class="match-row">
            <span class="segment-label">第 {{ index + 1 }} 段</span>
            <el-tag type="info">{{ contentTypeLabel(match.content_type) }}</el-tag>
            <span>{{ match.action === 'preserve' ? '原样保留' : match.name + (match.builtin ? '（内置）' : '') }}</span>
          </div>
        </el-collapse-item>
        <el-collapse-item v-if="result.analysis" title="查看分析结果与改写范围" name="analysis"><pre>{{ JSON.stringify(result.analysis, null, 2) }}</pre></el-collapse-item>
        <el-collapse-item v-if="!result.calls?.length && result.rewrite_prompt" title="查看本次使用的完整提示词" name="prompt"><pre>{{ result.rewrite_prompt }}</pre></el-collapse-item>
      </el-collapse>
    </div>
  </el-card>
</template>

<script setup>
import { computed, defineComponent, h, nextTick, onBeforeUnmount, ref, watch } from "vue"
import { contentTypeLabel } from "./aiContentTypes.mjs"
import { autoUsesProvider, promptLabel, providerProfiles, selectedProfile } from "./aiProviders.mjs"
import { previewRequestError } from "./aiPromptApi.mjs"
import AiRewriteComparison from "./AiRewriteComparison.vue"
import AiRewriteRatioField from "./AiRewriteRatioField.vue"
import { createTelegramTextPreview } from "./telegramPreview.mjs"

const TelegramTextPreview = createTelegramTextPreview({ defineComponent, h })
const props = defineProps({
  preview: { type: Function, required: true },
  revealResult: Boolean,
  settings: { type: Object, required: true },
})

const text = ref("")
const provider = ref("")
const profiles = computed(() => providerProfiles(props.settings))
const selected = computed(() => selectedProfile(profiles.value, provider.value))
const maxChars = ref(800)
const rewriteRatio = ref(70)
const promptMode = ref("auto")
const useRatio = computed(() => promptMode.value !== "auto" || !autoUsesProvider(selected.value))
const loading = ref(false)
const inputError = ref("")
const error = ref("")
const result = ref(null)
const feedback = ref(null)
let active = true
let inputVersion = 0
onBeforeUnmount(() => { active = false })

watch(
  [() => props.settings.default_provider, profiles],
  ([id, rows], [previous]) => {
    if (id === previous && rows.some(row => row.id === provider.value)) return
    provider.value = rows.some(row => row.id === id) ? id : rows[0]?.id || ""
  },
  { immediate: true },
)

watch(provider, () => { promptMode.value = "auto" })
watch([text, selected, promptMode, maxChars, rewriteRatio], () => {
  inputVersion += 1
  result.value = null
  error.value = ""
  inputError.value = ""
}, { flush: "sync" })

async function runPreview() {
  if (loading.value || !selected.value.configured) return
  inputError.value = text.value.trim() ? "" : "请输入需要试写的源文案"
  if (inputError.value) return
  loading.value = true
  error.value = ""
  result.value = null
  const requestVersion = inputVersion
  const startedAt = performance.now()
  try {
    const response = await props.preview({
      text: text.value,
      provider: provider.value,
      max_chars: maxChars.value || 800,
      prompt_mode: promptMode.value,
      ...(useRatio.value ? { rewrite_ratio: rewriteRatio.value } : {}),
    })
    if (!active || requestVersion !== inputVersion) return
    if (typeof response.data?.text !== "string" ||
        (!response.data.text.trim() && !response.data.error && response.data.status !== "skipped")) {
      error.value = previewRequestError({ response }, performance.now() - startedAt)
      return
    }
    const data = response.data
    result.value = {
      original_text: text.value, rewritten_text: data.error ? "" : data.text,
      provider: selected.value.name, mode: promptMode.value,
      status: data.error ? "failed" : data.rewrite_status === "preserved" ? "preserved" : "rewritten",
      ...data, source_kind: "preview",
    }
    error.value = response.data.error || ""
  } catch (err) {
    if (!active || requestVersion !== inputVersion) return
    error.value = previewRequestError(err, performance.now() - startedAt)
  } finally {
    if (active) loading.value = false
    if (active && props.revealResult && requestVersion === inputVersion) {
      await nextTick()
      // Leave the operator's place alone if they switched sections during a long request.
      const el = feedback.value
      const rect = el?.getBoundingClientRect()
      if (rect?.width && rect.top > window.innerHeight * 0.6 && rect.top <= window.innerHeight) {
        el.scrollIntoView({ block: "start" })
      }
    }
  }
}
</script>

<style scoped>
.preview-card { min-width: 0; }
.help { margin: 0 0 16px; color: var(--el-text-color-secondary); line-height: 1.6; }
.preview-options { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }
.preview-options :deep(.el-select), .preview-options :deep(.el-input-number) { width: 100%; }
.preview-warning { margin-bottom: 16px; }
.preview-hint { margin-top: 4px; color: var(--el-text-color-secondary); font-size: 12px; line-height: 1.6; overflow-wrap: anywhere; }
.feedback, .preview-result { margin-top: 16px; }
.feedback-anchor { scroll-margin-top: var(--mobile-header-height, 65px); }
.preview-result > .el-alert + .el-alert { margin-top: 12px; }
.formatted-result { margin: 16px 0; min-width: 0; }
.preview-result > .rewrite-comparison { margin-top: 16px; }
.formatted-result :deep(.telegram-text-preview) { padding: 16px; border: 1px solid var(--el-border-color); border-radius: var(--el-border-radius-base); background: var(--el-fill-color-blank); color: var(--el-text-color-primary); white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.75; max-height: 640px; overflow-y: auto; }
.formatted-result :deep(.telegram-text-preview:focus-visible) { outline: 2px solid var(--el-color-primary); outline-offset: 2px; }
.formatted-result :deep(strong) { font-weight: 700; }
.formatted-result :deep(blockquote) { margin: 8px 0; padding-left: 12px; border-left: 3px solid var(--el-border-color); color: var(--el-text-color-regular); }
.formatted-result :deep(code) { font-family: var(--mono); background: var(--el-fill-color-light); }
.formatted-result :deep(pre) { white-space: pre-wrap; overflow-wrap: anywhere; margin: 8px 0; }
.match-row { display: flex; align-items: center; gap: 8px; margin: 12px 0; overflow-wrap: anywhere; }
.segment-label { color: var(--el-text-color-secondary); flex-shrink: 0; }
.match-row .el-tag { flex-shrink: 0; }
pre { white-space: pre-wrap; overflow-wrap: anywhere; max-height: 360px; overflow-y: auto; margin: 0; }
@media (max-width: 600px) { .preview-options { grid-template-columns: 1fr; gap: 0; } .match-row { flex-wrap: wrap; } }
</style>
