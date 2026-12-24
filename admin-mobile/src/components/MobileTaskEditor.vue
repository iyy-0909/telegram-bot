<template>
  <div ref="root" class="task-editor">
    <div v-if="!review" class="editor-nav">
      <el-tabs :model-value="active" stretch @update:model-value="switchPage">
        <el-tab-pane v-for="page in pages" :key="page.key" :name="page.key">
          <template #label>
            <span :class="{ invalid: attempted && page.fields.some(field => errors[field.key]) }">
              {{ page.title }}<span v-if="attempted && page.fields.some(field => errors[field.key])" aria-label="有错误"> !</span>
            </span>
          </template>
        </el-tab-pane>
      </el-tabs>
    </div>
    <div v-if="review">
      <slot name="summary" :prompts="prompts" />
    </div>
    <el-form v-else :key="active" label-position="top" :disabled="saving" @submit.prevent>
      <template v-if="active === 'ai-rewrite'">
        <div class="switch-row">
          <strong>启用 AI 改写</strong>
          <el-switch v-model="form.ai_rewrite_enabled" aria-label="启用 AI 改写" />
        </div>
        <p class="hint">{{ form.ai_rewrite_enabled ? "先清洗原文，再改写并追加内容模板。" : "当前任务不调用 AI。开启后可选择提示词、改写比例和模型。" }}</p>
        <template v-if="form.ai_rewrite_enabled">
          <el-form-item label="改写提示词">
            <el-skeleton v-if="loading && !promptError" animated :rows="2" />
            <div v-else-if="promptError" class="prompt-error">
              <el-alert type="warning" :closable="false" :title="promptError" />
              <request-button text type="primary" @click="loadPrompts">重新加载提示词</request-button>
            </div>
            <AiPromptSelect :provider="form.ai_rewrite_provider" v-else v-model="form.ai_prompt_template_id" v-model:mode="form.ai_prompt_mode"
              v-model:legacy="form.ai_rewrite_prompt" :prompts="prompts" />
          </el-form-item>
          <el-form-item label="模型供应商">
            <el-select v-model="form.ai_rewrite_provider" aria-label="模型供应商">
              <el-option label="Grok（xAI）" value="grok" />
              <el-option label="DeepSeek" value="deepseek" />
            </el-select>
          </el-form-item>
          <el-form-item v-if="!usesAdaptiveGrok(form.ai_rewrite_provider, form.ai_prompt_mode)" label="改写比例">
            <AiRewriteRatioField v-model="form.ai_rewrite_ratio" :provider="form.ai_rewrite_provider" />
          </el-form-item>
          <el-form-item label="模型名称（可选）">
            <el-input v-model="form.ai_rewrite_model" clearable
              :placeholder="form.ai_rewrite_provider === 'deepseek' ? '默认 deepseek-v4-flash' : '默认 grok-4.3'" />
          </el-form-item>
          <el-form-item label="最大输出字数" :error="attempted ? errors.ai_rewrite_max_chars : ''">
            <el-input-number v-model="form.ai_rewrite_max_chars" :min="100" :max="4000" :precision="0" controls-position="right" />
          </el-form-item>
          <el-form-item label="调用失败时">
            <el-select v-model="form.ai_rewrite_failure_mode" aria-label="调用失败时">
              <el-option label="发送清洗后的原文" value="fallback" />
              <el-option label="跳过本条内容" value="skip" />
            </el-select>
          </el-form-item>
        </template>
      </template>
      <template v-else>
        <template v-for="field in current.fields" :key="field.key">
          <VideoWatermark v-if="field.input === 'watermark'" v-model="form.video_watermark"
            :source-form="type === 'clone' ? form : null"
            :class="{ 'is-error': attempted && errors.video_watermark }" />
          <div v-else-if="field.input === 'switch'" class="switch-row">
            <span>{{ field.label }}</span><slot :field="field" />
          </div>
          <el-form-item v-else :label="field.label" :required="isRequired(field.key)"
            :error="attempted || (field.key === 'target_channels' && targetCount) ? errors[field.key] : ''">
            <ReplaceRulesEditor v-if="field.key === 'replace_words'" v-model="form.replace_words" compact />
            <slot v-else :field="field" />
            <div v-if="field.key === 'target_channels'" class="field-note">
              {{ targetCount ? '已选 ' + targetCount + ' 个目标频道' : '可粘贴多个频道，每行一个' }}
              <request-button v-if="canPickChannels" text type="primary" @click="openChannels">从我的频道选择</request-button>
              <div v-if="!form.id" class="binding-note">
                请先在「{{ canPickChannels ? '我的频道' : '更多 → 目标频道绑定' }}」为每个目标频道绑定 Bot
              </div>
            </div>
            <small v-if="field.key === 'single_delay' && originalSeconds != null && originalSeconds % 60 !== 0 && initial.single_delay === form.single_delay" class="hint">
              原间隔为 {{ originalSeconds }} 秒，未调整时保留原值。
            </small>
          </el-form-item>
          <p v-if="field.help" class="hint">{{ field.help }}</p>
        </template>
        <p v-if="active === 'basic' && !canProcess" class="hint">免费版按原文发送，内容处理与 AI 改写需付费版。</p>
      </template>
    </el-form>
    <footer class="editor-footer">
      <el-alert v-if="saveError" type="error" :title="saveError" :closable="false" />
      <div class="form-actions">
        <request-button :disabled="saving" @click="review ? showReview(false) : cancel()">{{ review ? "上一步" : "取消" }}</request-button>
        <request-button type="primary" :loading="saving" :disabled="!!form.id && !dirty" @click="submit">
          {{ form.id ? "保存" : review ? "创建" : "下一步" }}
        </request-button>
      </div>
    </footer>
    <el-drawer v-model="picker" title="选择目标频道" direction="btt" append-to-body size="74%" class="task-channel-picker">
      <el-input v-model="query" clearable class="channel-search" placeholder="搜索频道名、用户名或 ID" aria-label="搜索目标频道" />
      <el-skeleton v-if="channelLoading && !channelError" :rows="5" animated />
      <div v-else-if="channelError">
        <el-alert type="error" :title="channelError" :closable="false" />
        <request-button text type="primary" @click="loadChannels">重新加载</request-button>
      </div>
      <el-checkbox-group v-else-if="options.length" v-model="selected">
        <el-checkbox v-for="item in options" :key="item.value" :value="item.value" :disabled="item.disabled">
          {{ item.title }}
        </el-checkbox>
      </el-checkbox-group>
      <el-empty v-else :image-size="56" :description="query ? '没有匹配的频道' : '暂无频道，可返回手动输入'" />
      <template #footer>
        <request-button @click="picker = false">取消</request-button>
        <request-button type="primary" :disabled="channelLoading || !!channelError" @click="applyChannels">确定（{{ selected.length }}）</request-button>
      </template>
    </el-drawer>
  </div>
</template>

<script setup>
import { usesAdaptiveGrok } from "../../../frontend-shared/aiContentTypes.mjs"
import { computed, nextTick, onMounted, ref, watch } from "vue"
import { ElMessage } from "element-plus"
import AiRewriteRatioField from "../../../frontend-shared/AiRewriteRatioField.vue"
import AiPromptSelect from "../../../frontend-shared/AiPromptSelect.vue"
import VideoWatermark from "../../../frontend-shared/VideoWatermark.vue"
import ReplaceRulesEditor from "../../../frontend-shared/ReplaceRulesEditor.vue"
import { taskChannels } from "../../../frontend-shared/taskSetup.mjs"
import { targetChannelOptions, validateTaskFields } from "../utils/taskEdit.mjs"
import { getAiPrompts, getChannelOptions } from "../api"
import { getErrorMessage, isCanceledRequest } from "../api/client"

const props = defineProps({
  preloaded: Object,
  form: Object, initial: Object, type: String, sections: Array, hasDefault: Boolean, canPickChannels: Boolean,
  saving: Boolean, dirty: Boolean, saveError: String, originalSeconds: Number, save: Function, cancel: Function,
})
const active = ref("basic")
const review = ref(false)
const attempted = ref(false)
const root = ref(null)
const prompts = ref([])
const promptError = ref("")
const loading = ref(false)
const canProcess = computed(() => props.sections.some(section => section.key === "ai-rewrite"))
const targetCount = computed(() => taskChannels(props.form.target_channels).length)
const errors = computed(() => validateTaskFields(props.type, props.form, props.hasDefault, canProcess.value))
const pages = computed(() => {
  const fields = props.sections.flatMap(section => section.fields)
  const basic = ["name", "source_channel", "target_channels", "account_id", "bot_id", "enabled"]
  return [
    { key: "basic", title: "基础", fields: fields.filter(field => basic.includes(field.key)) },
    ...props.sections.filter(section => ["range", "content", "ai-rewrite", "advanced"].includes(section.key))
      .map(section => ({
        key: section.key,
        title: { range: "范围", content: "内容", advanced: "高级" }[section.key] || section.title,
        fields: section.key === "range"
          ? fields.filter(field => section.fields.includes(field) || ["single_delay", "target_delay", "enable_listener"].includes(field.key))
          : section.fields.filter(field => !basic.includes(field.key)),
      })),
  ]
})
const current = computed(() => pages.value.find(page => page.key === active.value) || pages.value[0])
const isRequired = key => ["source_channel", "target_channels"].includes(key)
  || (key === "account_id" && (props.type === "listener" || !props.hasDefault))

// Keep the last control above the sticky footer when a save error expands it.
watch(() => props.saveError, (error) => {
  const body = root.value?.closest(".el-drawer__body")
  if (!error || !body || body.scrollHeight - body.clientHeight - body.scrollTop > 2) return
  nextTick(() => body.scrollTo(0, body.scrollHeight))
})

function switchPage(key) {
  active.value = key
  nextTick(() => root.value?.closest(".el-drawer__body")?.scrollTo(0, 0))
}
function showReview(value) {
  review.value = value
  switchPage(active.value)
}
function submit() {
  if (props.saving) return
  attempted.value = true
  const invalid = pages.value.find(page => page.fields.some(field => errors.value[field.key]))
  if (invalid) {
    review.value = false
    switchPage(invalid.key)
    nextTick(() => {
      const field = root.value?.querySelector(".is-error")
      field?.scrollIntoView({ block: "center" })
      field?.querySelector("input, textarea")?.focus({ preventScroll: true })
    })
    ElMessage.warning(Object.values(errors.value)[0])
    return
  }
  if (!props.form.id && !review.value) return showReview(true)
  return props.save()
}
async function loadPrompts(initial = false) {
  if (loading.value) return
  loading.value = true
  try {
    prompts.value = (initial === true && props.preloaded?.prompts ? await props.preloaded.prompts() : (await getAiPrompts()).data) || []
    promptError.value = ""
  } catch (error) {
    if (!isCanceledRequest(error)) promptError.value = getErrorMessage(error, "提示词加载失败，已保留原选择")
  } finally {
    loading.value = false
  }
}
onMounted(() => { if (canProcess.value) loadPrompts(true) })

const picker = ref(false)
function closePicker() {
  if (!picker.value) return false
  picker.value = false
  return true
}
defineExpose({ closePicker })
const selected = ref([])
const query = ref("")
const channels = ref([])
const channelError = ref("")
const channelLoading = ref(false)
const availableChannels = computed(() => targetChannelOptions(channels.value, props.form.target_channels))
const options = computed(() => {
  const search = query.value.trim().toLowerCase()
  return availableChannels.value.filter(item => item.title.toLowerCase().includes(search) || item.id?.includes(search))
})
let firstOpen = true
async function loadChannels() {
  if (channelLoading.value) return
  channelLoading.value = true
  try {
    const usePreload = firstOpen && props.preloaded?.channels && performance.now() - props.preloaded.loadedAt < 30000
    firstOpen = false
    const data = usePreload ? await props.preloaded.channels() : (await getChannelOptions()).data
    channels.value = Array.isArray(data) ? data : data?.items || []
    channelError.value = ""
  } catch (error) {
    if (!isCanceledRequest(error)) channelError.value = getErrorMessage(error, "频道加载失败")
  } finally {
    channelLoading.value = false
  }
}
function openChannels() {
  query.value = ""
  selected.value = taskChannels(props.form.target_channels)
  picker.value = true
  return loadChannels()
}
function applyChannels() {
  if (JSON.stringify(selected.value) !== JSON.stringify(taskChannels(props.form.target_channels))) {
    props.form.target_channels = selected.value.join("\n")
  }
  picker.value = false
}
</script>

<style scoped>
.task-editor { min-height: 100%; display: flex; flex-direction: column; gap: 12px; }
.editor-nav, .editor-footer { position: sticky; z-index: 5; background: var(--el-bg-color); }
.editor-nav { top: -12px; }
.editor-nav :deep(.el-tabs__header) { margin: 0; }
.editor-nav :deep(.el-tabs__item) { height: 44px; padding: 0 6px; }
.editor-nav :deep(.el-tabs__content) { display: none; }
.invalid { color: var(--el-color-danger); }
.editor-footer { bottom: -18px; margin-top: auto; border-top: 1px solid var(--border); padding: 10px 0 max(12px,env(safe-area-inset-bottom)); }
.editor-footer .form-actions { margin-top: 0; }
.editor-footer :deep(.el-button) { min-height: 44px; }
.editor-footer .el-alert { margin-bottom: 8px; max-height: 96px; overflow: auto; overflow-wrap: anywhere; }
.switch-row, .field-note { display: flex; justify-content: space-between; gap: 8px; align-items: center; width: 100%; min-height: 44px; }
.switch-row { border-bottom: 1px solid var(--border); }
.switch-row + .el-form-item { margin-top: 12px; }
.hint, .field-note { color: var(--muted); font-size: 12px; line-height: 1.6; }
.hint { margin: 8px 0 16px; }
.field-note { min-height: 24px; flex-wrap: wrap; margin-top: 4px; row-gap: 2px; }
.binding-note { width: 100%; }
.field-note :deep(.el-button) { padding: 0 4px; min-height: 40px; font-size: 13px; }
.task-editor :deep(.el-form-item__error) { position: static; width: 100%; line-height: 1.4; }
.task-editor :deep(.el-form-item__content) { min-width: 0; }
.task-editor :deep(.el-input-number) { width: 100%; }
.task-editor :deep(.el-input__wrapper), .task-editor :deep(.el-select__wrapper) { min-height: 40px; }
.channel-search { position: sticky; top: -8px; z-index: 1; padding-block: 4px; background: var(--el-bg-color); }
.task-channel-picker .el-checkbox-group { display: grid; grid-template-columns: minmax(0,1fr); }
.task-channel-picker .el-checkbox { margin: 0; min-height: 44px; height: auto; padding: 6px 0; }
.task-channel-picker :deep(.el-checkbox__label) { white-space: normal; overflow-wrap: anywhere; }
</style>
