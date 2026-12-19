<template>
  <el-dialog
    :model-value="visible"
    @update:model-value="emit('update:visible', $event)"
    :title="isEdit ? '编辑克隆任务' : '新增克隆任务'"
    width="980px"
    class="task-dialog"
  >
    <el-form class="task-form" label-position="top">
      <TaskDeliveryFields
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
      >
        <el-input
          v-model="localForm.source_channel"
          placeholder="@channel / chat_id / t.me"
        />
      </TaskDeliveryFields>

      <section class="form-section dense">
        <div class="section-title">范围与发送节奏</div>

        <div class="form-grid four">
          <el-form-item label="开始内容链接">
            <el-input
              v-model="localForm.start_message_url"
              placeholder="为空则从第一条开始"
            />
          </el-form-item>

          <el-form-item label="结束内容链接">
            <el-input
              v-model="localForm.end_message_url"
              placeholder="为空则克隆到当前最新"
            />
          </el-form-item>
          <el-form-item label="内容间隔分钟">
            <el-input-number v-model="localForm.single_delay" :min="1" :step="1" />
          </el-form-item>

          <el-form-item label="目标间隔秒">
            <el-input-number v-model="localForm.target_delay" :min="1" :step="1" />
          </el-form-item>
        </div>
      </section>

      <el-alert
        v-if="!contentProcessingEnabled"
        type="info"
        show-icon
        :closable="false"
        title="免费版按原文直接克隆"
        description="内容过滤、替换、联系方式处理、二维码过滤、AI 改写和内容模板均不可配置。"
      />

      <section v-if="contentProcessingEnabled" class="form-section">
        <div class="section-title">内容处理</div>

        <div class="form-grid two">
          <el-form-item label="通用过滤规则">
            <el-select
              v-model="localForm.selected_filter_template_group_id"
              clearable
              filterable
              placeholder="选择过滤规则"
            >
              <el-option
                v-for="group in enabledTemplateGroupsByType('filter')"
                :key="group.id"
                :label="templateLabel(group)"
                :value="group.id"
              />
            </el-select>
          </el-form-item>

          <el-form-item label="链接配置">
            <el-select
              v-model="localForm.selected_link_template_group_id"
              clearable
              filterable
              placeholder="不选则保持当前链接处理逻辑"
            >
              <el-option
                v-for="group in enabledTemplateGroupsByType('link')"
                :key="group.id"
                :label="templateLabel(group)"
                :value="group.id"
              />
            </el-select>
          </el-form-item>
          <el-form-item label="联系方式配置">
            <el-select
              v-model="localForm.selected_contact_template_group_id"
              clearable
              filterable
              placeholder="不选则使用默认联系方式删除配置"
            >
              <el-option
                v-for="group in enabledTemplateGroupsByType('contact')"
                :key="group.id"
                :label="templateLabel(group)"
                :value="group.id"
              />
            </el-select>
          </el-form-item>

          <el-form-item label="任务补充过滤词">
            <el-select
              v-model="blockedKeywordList"
              multiple
              filterable
              allow-create
              default-first-option
              placeholder="输入关键词后回车"
            >
              <el-option
                v-for="keyword in blockedKeywordList"
                :key="keyword"
                :label="keyword"
                :value="keyword"
              />
            </el-select>
          </el-form-item>
        </div>

        <el-form-item label="替换词">
          <ReplaceRulesEditor v-model="localForm.replace_words" />
        </el-form-item>

        <div class="switch-grid">
          <div class="switch-row">
            <span>删除旧联系方式</span>
            <el-switch v-model="localForm.remove_contact_lines" />
          </div>
          <div class="switch-row">
            <span>仅移除二维码图片</span>
            <el-switch v-model="localForm.filter_qr_code" aria-label="仅移除二维码图片" />
          </div>
          <div class="switch-row">
            <span>跳过含日期或节日的内容</span>
            <el-switch v-model="localForm.filter_dates_holidays" aria-label="跳过含日期或节日的内容" />
          </div>
        </div>
        <div v-if="localForm.filter_dates_holidays" class="field-help">
          仅历史克隆：正文或图注含 12.1、12月15日、春节等，跳过整条消息或整组相册。“今天”“今晚”不触发。
        </div>
      </section>

      <section v-if="contentProcessingEnabled" class="form-section">
        <div class="section-title">AI 改写</div>
        <div class="switch-row">
          <span>启用 AI 改写</span>
          <el-switch v-model="localForm.ai_rewrite_enabled" />
        </div>
        <template v-if="localForm.ai_rewrite_enabled">
          <div class="field-help">先执行现有过滤和联系方式清理，再调用所选模型；未配置密钥或调用失败时按下方策略处理。</div>
          <div class="form-grid two ai-grid">
            <el-form-item label="模型供应商"><el-select v-model="localForm.ai_rewrite_provider"><el-option label="Grok（xAI）" value="grok" /><el-option label="DeepSeek" value="deepseek" /></el-select></el-form-item>
            <el-form-item label="模型名称（可选）"><el-input v-model="localForm.ai_rewrite_model" :placeholder="localForm.ai_rewrite_provider === 'deepseek' ? '默认 deepseek-v4-flash' : '默认 grok-4.6'" /></el-form-item>
            <el-form-item label="最大输出字数"><el-input-number v-model="localForm.ai_rewrite_max_chars" :min="100" :max="4000" /></el-form-item>
            <el-form-item label="调用失败时"><el-select v-model="localForm.ai_rewrite_failure_mode"><el-option label="发送清洗后的原文" value="fallback" /><el-option label="跳过本条内容" value="skip" /></el-select></el-form-item>
          </div>
          <el-form-item v-if="!usesAdaptiveGrok(localForm.ai_rewrite_provider, localForm.ai_prompt_mode)" label="改写比例">
            <AiRewriteRatioField v-model="localForm.ai_rewrite_ratio" :provider="localForm.ai_rewrite_provider" />
          </el-form-item>
          <el-form-item label="改写提示词">
            <AiPromptSelect :provider="localForm.ai_rewrite_provider" v-model="localForm.ai_prompt_template_id" v-model:mode="localForm.ai_prompt_mode" v-model:legacy="localForm.ai_rewrite_prompt" :prompts="aiPrompts" />
          </el-form-item>
        </template>
      </section>

      <section v-if="contentProcessingEnabled" class="form-section">
        <TemplateRulePanel
          :values="localForm"
          :templates="templates"
          :request-actions="{ 'update': updateTemplateField }"
        />
      </section>

      <section class="form-section">
        <div class="section-title">任务开关</div>
        <div class="switch-grid">
          <div class="switch-row">
            <span>克隆完成后自动进入监听</span>
            <el-switch v-model="localForm.enable_listener" />
          </div>
          <div class="switch-row">
            <span>启用任务</span>
            <el-switch v-model="localForm.enabled" />
          </div>
        </div>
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
import { normalizePromptMode, usesAdaptiveGrok } from "../../../frontend-shared/aiContentTypes.mjs"
import { useRequestEmit } from '../../../frontend-shared/requestActions.mjs'

import { computed, reactive, ref, watch } from "vue"
import TaskDeliveryFields from "./TaskDeliveryFields.vue"
import { taskChannels, uniqueChannels, normalizeChannelInput } from "../../../frontend-shared/taskSetup.mjs"
import AiPromptSelect from "../../../frontend-shared/AiPromptSelect.vue"
import AiRewriteRatioField from "../../../frontend-shared/AiRewriteRatioField.vue"
import ReplaceRulesEditor from "../../../frontend-shared/ReplaceRulesEditor.vue"
import TemplateRulePanel from "./TemplateRulePanel.vue"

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

const targetChannelValues = computed({
  get() {
    return taskChannels(localForm.target_channels)
  },
  set(value) {
    localForm.target_channels = JSON.stringify(uniqueChannels(value))
  },
})

const blockedKeywordList = computed({
  get() {
    return parseJsonArray(localForm.blocked_keywords)
  },
  set(value) {
    localForm.blocked_keywords = JSON.stringify(uniqueStrings(value), null, 0)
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
      filter_dates_holidays: val.filter_dates_holidays ?? false,
      ai_rewrite_enabled: val.ai_rewrite_enabled ?? false,
      ai_rewrite_provider: val.ai_rewrite_provider === "deepseek" ? "deepseek" : "grok",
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
  if (!delivery.value?.validate()) return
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
    ai_rewrite_enabled: Boolean(localForm.ai_rewrite_enabled),
    ai_rewrite_provider: localForm.ai_rewrite_provider === "deepseek" ? "deepseek" : "grok",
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

function enabledTemplateGroupsByType(type) {
  return props.templates.filter(
    (template) => template.type === type && template.enabled && !template.parent_id,
  )
}

function templateLabel(template) {
  return template.name || `模板 ${template.id}`
}

function parseJsonArray(value) {
  try {
    const parsed = JSON.parse(value || "[]")
    return Array.isArray(parsed) ? uniqueStrings(parsed) : []
  } catch {
    return uniqueStrings(String(value || "").split(/[\n,，\s]+/))
  }
}

function normalizeJsonArrayString(value) {
  return JSON.stringify(parseJsonArray(value), null, 0)
}

function uniqueStrings(items) {
  const seen = new Set()
  const result = []

  for (const item of items || []) {
    const text = String(item || "").trim()
    if (!text || seen.has(text)) continue
    seen.add(text)
    result.push(text)
  }

  return result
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

function updateTemplateField({ key, value }) {
  if (Object.prototype.hasOwnProperty.call(localForm, key)) {
    localForm[key] = value
  }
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

.form-grid.four {
  grid-template-columns: repeat(4, minmax(0, 1fr));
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
  .form-grid.four {
    grid-template-columns: 1fr;
  }
}
</style>

