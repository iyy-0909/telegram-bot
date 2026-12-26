<template>
  <el-dialog
    destroy-on-close
    :model-value="visible"
    @update:model-value="emit('update:visible', $event)"
    :title="isEdit ? '编辑多条克隆' : '新增多条克隆'"
    width="980px"
    class="task-dialog"
  >
    <el-form class="task-form" label-position="top">
      <TaskDeliveryFields
        :is-edit="isEdit"
        ref="delivery"
        kind="clone"
        v-model:name="localForm.name"
        v-model:account="localForm.account_id"
        v-model:bot="localForm.bot_id"
        v-model:targets="targetChannelValues"
        :sources="localForm.source_channel"
        :accounts="accounts"
        :bots="bots"
        :channel-options-enabled="channelOptionsEnabled"
        :initial-channels="initialChannels"
      >
        <el-input
          v-model="localForm.source_channel"
          placeholder="@channel / chat_id / t.me"
        />
      </TaskDeliveryFields>

      <section class="form-section dense">
        <div class="section-title">范围与发送节奏</div>

        <div class="form-grid two">
          <el-form-item label="开始内容链接" :error="rangeErrors.start_message_url">
            <el-input
              v-model="localForm.start_message_url"
              placeholder="为空则从第一条开始"
            />
          </el-form-item>

          <el-form-item label="结束内容链接" :error="rangeErrors.end_message_url">
            <el-input
              v-model="localForm.end_message_url"
              placeholder="留空不限制结束编号"
            />
          </el-form-item>
        </div>
        <div class="form-grid three">
          <el-form-item label="克隆数量上限（组）" :error="rangeErrors.clone_limit">
            <el-input-number v-model="localForm.clone_limit" :min="0" :precision="0" />
          </el-form-item>
          <el-form-item label="内容间隔分钟">
            <el-input-number v-model="localForm.single_delay" :min="1" :step="1" />
          </el-form-item>

          <el-form-item label="目标间隔秒">
            <el-input-number v-model="localForm.target_delay" :min="1" :step="1" />
          </el-form-item>
        </div>
        <div class="field-help">每轮最多发送指定组数，相册算一组。填 0 表示不限。</div>
        <div v-if="isEdit" class="field-help">运行中或已有历史记录的任务如需更换源频道，请另建任务。</div>
      </section>

      <el-alert
        v-if="!contentProcessingEnabled"
        type="info"
        show-icon
        :closable="false"
        title="免费版按原文直接克隆"
        description="内容过滤、替换、联系方式处理、二维码和聊天截图过滤、AI 改写和内容模板均不可配置。"
      />

      <CloneContentFields v-if="contentProcessingEnabled" :local-form="localForm"
        :templates="templates" :ai-prompts="aiPrompts" />

      <section class="form-section">
        <div class="section-title">任务开关</div>
        <div class="switch-grid">
          <div class="switch-row">
            <span>克隆完成后自动进入监听</span>
            <el-switch v-model="localForm.enable_listener" />
          </div>
          <div class="switch-row">
            <span>启用任务</span>
            <el-switch v-model="localForm.enabled" aria-label="启用任务" />
          </div>
        </div>
        <div v-if="!localForm.enabled" class="field-help">停用后仍可编辑。重新启用并保存后，可在列表中启动。</div>
      </section>
    </el-form>

    <template #footer>
      <request-button @click="emit('update:visible', false)">取消</request-button>
      <request-button @click="submit(false)">{{ isEdit ? "保存" : "仅保存" }}</request-button>
      <request-button v-if="!isEdit" type="primary" :disabled="!localForm.enabled" @click="submit(true)">保存并启动</request-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { providerId } from "../../../frontend-shared/aiProviders.mjs"
import { watermarkError } from "../../../frontend-shared/videoWatermark.mjs"
import { ElMessage } from "element-plus"
import { normalizePromptMode } from "../../../frontend-shared/aiContentTypes.mjs"
import { useRequestEmit } from '../../../frontend-shared/requestActions.mjs'

import { computed, reactive, ref, watch } from "vue"
import TaskDeliveryFields from "./TaskDeliveryFields.vue"
import { cloneRangeErrors, taskChannels, uniqueChannels, normalizeChannelInput } from "../../../frontend-shared/taskSetup.mjs"
import CloneContentFields from "../../../frontend-shared/CloneContentFields.vue"
import { normalizeJsonArrayString } from "../../../frontend-shared/cloneKeywords.mjs"

const props = defineProps({
  requestActions: { type: Object, default: () => ({}) },
  visible: Boolean,
  form: Object,
  isEdit: Boolean,
  bots: {
    type: Array,
    default: () => [],
  },
  accounts: {
    type: Array,
    default: () => [],
  },
  templates: {
    type: Array,
    default: () => [],
  },
  aiPrompts: {
    type: Array,
    default: () => [],
  },
  contentProcessingEnabled: {
    type: Boolean,
    default: true,
  },
  initialChannels: Function,
  channelOptionsEnabled: {
    type: Boolean,
    default: true,
  },
})

const rawEmit = defineEmits(["update:visible", "submit"])
const emit = useRequestEmit(rawEmit, props)

const delivery = ref(null)
const localForm = reactive({
  id: null,
  name: "",
  source_channel: "",
  start_message_url: "",
  end_message_url: "",
  clone_limit: 100,
  target_channels: "[]",
  account_id: null,
  bot_id: null,
  single_delay: 3,
  target_delay: 2,
  blocked_keywords: "[]",
  replace_words: "{}",
  footer: "",
  enabled: true,
  enable_listener: false,
  filter_qr_code: true,
  filter_chat_screenshot: false,
  video_watermark: null,
  filter_dates_holidays: false,
  use_random_head: false,
  use_random_body: false,
  use_random_footer: false,
  footer_leading_blank_line: true,
  selected_head_template_group_id: null,
  selected_body_template_group_id: null,
  selected_footer_template_group_id: null,
  selected_link_template_group_id: null,
  selected_contact_template_group_id: null,
  selected_head_template_id: null,
  selected_body_template_id: null,
  selected_footer_template_id: null,
  selected_filter_template_group_id: null,
  status: "idle",
  last_message_id: 0,
  remove_contact_lines: true,
  ai_rewrite_enabled: false,
  ai_rewrite_provider: "grok",
  ai_rewrite_model: "",
  ai_rewrite_prompt: "",
  ai_prompt_template_id: null,
  ai_prompt_mode: "auto",
  ai_rewrite_max_chars: 800,
  ai_rewrite_ratio: 70,
  ai_rewrite_failure_mode: "fallback",
})

const rangeErrors = computed(() => cloneRangeErrors(localForm))
const targetChannelValues = computed({
  get() {
    return taskChannels(localForm.target_channels)
  },
  set(value) {
    localForm.target_channels = JSON.stringify(uniqueChannels(value))
  },
})

watch(
  () => props.form,
  (val) => {
    if (!val) return
    Object.assign(localForm, {
      ...val,
      source_channel: val.source_channel || "",
      target_channels: JSON.stringify(taskChannels(val.target_channels)),
      blocked_keywords: normalizeJsonArrayString(val.blocked_keywords || "[]"),
      use_random_head: val.use_random_head ?? false,
      use_random_body: val.use_random_body ?? false,
      use_random_footer: val.use_random_footer ?? false,
      footer_leading_blank_line: val.footer_leading_blank_line ?? true,
      selected_head_template_group_id: normalizeTemplateId(val.selected_head_template_group_id),
      selected_body_template_group_id: normalizeTemplateId(val.selected_body_template_group_id),
      selected_footer_template_group_id: normalizeTemplateId(val.selected_footer_template_group_id),
      selected_link_template_group_id: normalizeTemplateId(val.selected_link_template_group_id),
      selected_contact_template_group_id: normalizeTemplateId(val.selected_contact_template_group_id),
      selected_head_template_id: normalizeTemplateId(val.selected_head_template_id),
      selected_body_template_id: normalizeTemplateId(val.selected_body_template_id),
      selected_footer_template_id: normalizeTemplateId(val.selected_footer_template_id),
      selected_filter_template_group_id: normalizeTemplateId(val.selected_filter_template_group_id),
      filter_qr_code: val.filter_qr_code ?? true,
      filter_chat_screenshot: val.filter_chat_screenshot ?? false,
      video_watermark: val.video_watermark ?? null,
      filter_dates_holidays: val.filter_dates_holidays ?? false,
      ai_rewrite_enabled: val.ai_rewrite_enabled ?? false,
      ai_rewrite_provider: providerId(val.ai_rewrite_provider),
      ai_rewrite_model: val.ai_rewrite_model || "",
      ai_rewrite_prompt: val.ai_rewrite_prompt || "",
      ai_prompt_template_id: normalizeTemplateId(val.ai_prompt_template_id),
      ai_prompt_mode: normalizePromptMode(val.ai_prompt_mode),
      ai_rewrite_max_chars: toBoundedNumber(val.ai_rewrite_max_chars, 800, 100, 4000),
      ai_rewrite_ratio: toBoundedNumber(val.ai_rewrite_ratio, 70, 0, 100),
      ai_rewrite_failure_mode: val.ai_rewrite_failure_mode === "skip" ? "skip" : "fallback",
    })
  },
  { immediate: true, deep: true },
)

function submit(startAfterSave) {
  if (startAfterSave && !localForm.enabled) return ElMessage.warning("请先启用任务")
  if (!delivery.value?.validate()) return
  const rangeError = Object.values(rangeErrors.value)[0]
  if (rangeError) return ElMessage.warning(rangeError)
  const issue = props.contentProcessingEnabled && watermarkError(localForm.video_watermark)
  if (issue) return ElMessage.warning(issue)
  const payload = {
    ...localForm,
    source_channel: normalizeChannelInput(localForm.source_channel),
    target_channels: JSON.stringify(taskChannels(localForm.target_channels)),
    start_message_url: (localForm.start_message_url || "").trim(),
    end_message_url: (localForm.end_message_url || "").trim(),
    account_id: normalizeTemplateId(localForm.account_id),
    bot_id: normalizeBotId(localForm.bot_id),
    single_delay: toPositiveNumber(localForm.single_delay, 3),
    target_delay: toPositiveNumber(localForm.target_delay, 2),
    blocked_keywords: normalizeJsonArrayString(localForm.blocked_keywords),
    footer: "",
    filter_qr_code: localForm.filter_qr_code,
    filter_chat_screenshot: localForm.filter_chat_screenshot,
    video_watermark: localForm.video_watermark,
    ai_rewrite_enabled: Boolean(localForm.ai_rewrite_enabled),
    ai_rewrite_provider: providerId(localForm.ai_rewrite_provider),
    ai_rewrite_model: (localForm.ai_rewrite_model || "").trim(),
    ai_rewrite_prompt: localForm.ai_rewrite_prompt || "",
    ai_prompt_template_id: normalizeTemplateId(localForm.ai_prompt_template_id),
    ai_prompt_mode: normalizePromptMode(localForm.ai_prompt_mode),
    ai_rewrite_max_chars: toBoundedNumber(localForm.ai_rewrite_max_chars, 800, 100, 4000),
    ai_rewrite_ratio: toBoundedNumber(localForm.ai_rewrite_ratio, 70, 0, 100),
    ai_rewrite_failure_mode: localForm.ai_rewrite_failure_mode === "skip" ? "skip" : "fallback",
    selected_filter_template_group_id: normalizeTemplateId(localForm.selected_filter_template_group_id),
    selected_link_template_group_id: normalizeTemplateId(localForm.selected_link_template_group_id),
    selected_contact_template_group_id: normalizeTemplateId(localForm.selected_contact_template_group_id),
    selected_head_template_group_id: localForm.use_random_head
      ? normalizeTemplateId(localForm.selected_head_template_group_id)
      : null,
    selected_body_template_group_id: localForm.use_random_body
      ? normalizeTemplateId(localForm.selected_body_template_group_id)
      : null,
    selected_footer_template_group_id: localForm.use_random_footer
      ? normalizeTemplateId(localForm.selected_footer_template_group_id)
      : null,
    selected_head_template_id: localForm.use_random_head
      ? normalizeTemplateId(localForm.selected_head_template_id)
      : null,
    selected_body_template_id: localForm.use_random_body
      ? normalizeTemplateId(localForm.selected_body_template_id)
      : null,
    selected_footer_template_id: localForm.use_random_footer
      ? normalizeTemplateId(localForm.selected_footer_template_id)
      : null,
  }

  if (!props.contentProcessingEnabled) {
    Object.assign(payload, {
      blocked_keywords: "[]",
      replace_words: "{}",
      footer: "",
      remove_contact_lines: false,
      filter_qr_code: false,
      filter_chat_screenshot: false,
      video_watermark: null,
      filter_dates_holidays: false,
      ai_rewrite_enabled: false,
      ai_rewrite_model: "",
      ai_rewrite_prompt: "",
      ai_prompt_template_id: null,
      ai_prompt_mode: "fixed",
      ai_rewrite_ratio: 0,
      use_random_head: false,
      use_random_body: false,
      use_random_footer: false,
      footer_leading_blank_line: false,
      selected_filter_template_group_id: null,
      selected_link_template_group_id: null,
      selected_contact_template_group_id: null,
      selected_head_template_group_id: null,
      selected_body_template_group_id: null,
      selected_footer_template_group_id: null,
      selected_head_template_id: null,
      selected_body_template_id: null,
      selected_footer_template_id: null,
    })
  }
  return emit("submit", { ...payload, startAfterSave })
}

function normalizeTemplateId(value) {
  if (value === null || value === undefined || value === "") {
    return null
  }

  const numberValue = Number(value)
  return Number.isInteger(numberValue) && numberValue > 0 ? numberValue : null
}

function normalizeBotId(value) {
  return normalizeTemplateId(value)
}

function toPositiveNumber(value, fallback) {
  const numberValue = Number(value)

  if (!Number.isFinite(numberValue) || numberValue < 1) {
    return fallback
  }

  return Math.floor(numberValue)
}

function toBoundedNumber(value, fallback, min, max) {
  const numberValue = Number(value)
  if (!Number.isFinite(numberValue)) return fallback
  return Math.max(min, Math.min(max, Math.floor(numberValue)))
}

</script>

<style scoped>
.task-form {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.field-help {
  margin-top: 6px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 1.45;
}

.form-section {
  padding: 12px;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  background: #ffffff;
}

.form-section.dense {
  padding-bottom: 4px;
}

.section-title {
  margin-bottom: 10px;
  font-size: 14px;
  font-weight: 600;
  color: #303133;
}

.form-grid {
  display: grid;
  gap: 10px 12px;
}

.form-grid.two {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.form-grid.three {
  grid-template-columns: repeat(3, minmax(0, 1fr));
  margin-top: 12px;
}

.task-form :deep(.el-form-item__error) {
  position: static;
  line-height: 1.4;
}

.task-form :deep(.el-form-item) {
  margin-bottom: 12px;
}

.task-form :deep(.form-section > .el-form-item:last-child),
.task-form :deep(.form-grid .el-form-item) {
  margin-bottom: 0;
}

.switch-grid {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.switch-row {
  width: fit-content;
  max-width: 100%;
  display: flex;
  align-items: center;
  justify-content: flex-start;
  gap: 10px;
  min-height: 38px;
  padding: 8px 10px;
  border: 1px solid #ebeef5;
  border-radius: 6px;
  background: #f9fafb;
  color: #303133;
}

.ai-grid { margin-top: 10px; }

:global(.task-dialog) {
  max-width: calc(100vw - 32px);
}

:global(.task-dialog .el-dialog__body) {
  max-height: min(70vh, 720px);
  overflow: auto;
}

@media (max-width: 900px) {
  :global(.task-dialog) {
    width: calc(100vw - 24px) !important;
    margin: 12px auto !important;
  }

  :global(.task-dialog .el-dialog__header),
  :global(.task-dialog .el-dialog__body),
  :global(.task-dialog .el-dialog__footer) {
    padding-left: 14px;
    padding-right: 14px;
  }

  .form-grid.two,
  .form-grid.three {
    grid-template-columns: 1fr;
  }
}
</style>

