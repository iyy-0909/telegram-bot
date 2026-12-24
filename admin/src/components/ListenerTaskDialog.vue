<template>
  <el-dialog
    destroy-on-close
    :model-value="visible"
    @update:model-value="emit('update:visible', $event)"
    :title="isEdit ? '编辑监听任务' : '新增监听任务'"
    width="980px"
    class="task-dialog"
  >
    <el-form class="task-form" label-position="top">
      <TaskDeliveryFields
        :is-edit="isEdit"
        ref="delivery"
        kind="listener"
        v-model:name="localForm.name"
        v-model:account="localForm.account_id"
        v-model:bot="localForm.bot_id"
        v-model:targets="targetChannels"
        :sources="sourceChannels"
        :accounts="accounts"
        :bots="bots"
        :channel-options-enabled="channelOptionsEnabled"
        :initial-channels="initialChannels"
      >
        <template v-if="!isEdit && contentProcessingEnabled" #copy>
          <el-form-item label="复制规则">
            <el-select
              v-model="copyTaskId"
              clearable
              filterable
              placeholder="选择已有任务作为模板"
              @change="applyCopyTask"
            >
              <el-option
                v-for="task in copyableTasks"
                :key="task.id"
                :label="copyTaskLabel(task)"
                :value="task.id"
              />
            </el-select>
          </el-form-item>
        </template>
        <template #sourceLabel>
          <div class="field-label">
            <span>源频道</span>
            <el-tooltip content="添加源频道" placement="top">
              <request-button class="add-channel-button" type="primary" circle @click="addSourceChannel">
                <el-icon><Plus /></el-icon>
              </request-button>
            </el-tooltip>
          </div>
        </template>
        <div class="channel-list">
          <div
            v-for="(_, index) in sourceChannels"
            :key="`source-${index}`"
            class="channel-row"
          >
            <el-input
              v-model="sourceChannels[index]"
              placeholder="@channel / chat_id / t.me"
              clearable
            />
            <request-button :disabled="sourceChannels.length <= 1" @click="removeSourceChannel(index)">
              删除
            </request-button>
          </div>
        </div>
      </TaskDeliveryFields>

      <el-alert
        v-if="!contentProcessingEnabled"
        type="info"
        show-icon
        :closable="false"
        title="免费版按原文直接克隆"
        description="内容过滤、替换、联系方式处理、二维码和聊天截图过滤、AI 改写和内容模板均不可配置。"
      />

      <section v-if="contentProcessingEnabled" class="form-section">
        <div class="section-title">内容处理</div>

        <div class="form-grid two">
          <el-form-item label="通用过滤词">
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

          <el-form-item label="只监听内容">
            <el-select
              v-model="requiredKeywordList"
              multiple
              filterable
              allow-create
              default-first-option
              placeholder="输入源消息必须包含的内容后回车"
            >
              <el-option
                v-for="keyword in requiredKeywordList"
                :key="keyword"
                :label="keyword"
                :value="keyword"
              />
            </el-select>
            <div class="field-tip">留空表示全部监听；填写后，源消息包含任意一条才会发送。</div>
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
            <span>仅移除聊天记录图片</span>
            <el-switch v-model="localForm.filter_chat_screenshot" aria-label="仅移除聊天记录图片" />
          </div>
        </div>
        <div v-if="localForm.filter_chat_screenshot" class="field-tip">本地识别聊天截图，保留文案和其他媒体。裁剪、打码或气泡较少时可能漏判。</div>
        <VideoWatermark v-model="localForm.video_watermark" />
      </section>

      <section v-if="contentProcessingEnabled" class="form-section">
        <div class="section-title">AI 改写</div>
        <div class="switch-row"><span>启用 AI 改写</span><el-switch v-model="localForm.ai_rewrite_enabled" /></div>
        <template v-if="localForm.ai_rewrite_enabled">
          <div class="field-help">先完成本地清洗再调用所选模型；密钥未配置或请求失败时可回退原文。</div>
          <div class="form-grid two ai-grid">
            <el-form-item label="模型供应商"><el-select v-model="localForm.ai_rewrite_provider"><el-option label="Grok（xAI）" value="grok" /><el-option label="DeepSeek" value="deepseek" /></el-select></el-form-item>
            <el-form-item label="模型名称（可选）"><el-input v-model="localForm.ai_rewrite_model" :placeholder="localForm.ai_rewrite_provider === 'deepseek' ? '默认 deepseek-v4-flash' : '默认 grok-4.3'" /></el-form-item>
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
        <div class="switch-row">
          <span>启用任务</span>
          <el-switch v-model="localForm.enabled" />
        </div>
      </section>
    </el-form>

    <template #footer>
      <request-button @click="emit('update:visible', false)">取消</request-button>
      <request-button type="primary" @click="submit">{{ isEdit ? "保存" : localForm.enabled ? "保存并监听" : "保存为停用" }}</request-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { watermarkError } from "../../../frontend-shared/videoWatermark.mjs"
import VideoWatermark from "../../../frontend-shared/VideoWatermark.vue"
import { normalizePromptMode, usesAdaptiveGrok } from "../../../frontend-shared/aiContentTypes.mjs"
import { useRequestEmit } from '../../../frontend-shared/requestActions.mjs'

import { computed, reactive, ref, watch } from "vue"
import { ElMessage } from "element-plus"
import { Plus } from "@element-plus/icons-vue"
import TaskDeliveryFields from "./TaskDeliveryFields.vue"
import { taskChannels, uniqueChannels } from "../../../frontend-shared/taskSetup.mjs"
import AiPromptSelect from "../../../frontend-shared/AiPromptSelect.vue"
import AiRewriteRatioField from "../../../frontend-shared/AiRewriteRatioField.vue"
import ReplaceRulesEditor from "../../../frontend-shared/ReplaceRulesEditor.vue"
import TemplateRulePanel from "../../../frontend-shared/TemplateRulePanel.vue"

const props = defineProps({
  requestActions: { type: Object, default: () => ({}) },
  visible: Boolean,
  form: Object,
  isEdit: Boolean,
  existingTasks: {
    type: Array,
    default: () => [],
  },
  accounts: {
    type: Array,
    default: () => [],
  },
  bots: {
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
  target_channels: "[]",
  account_id: null,
  bot_id: null,
  enabled: true,
  status: "running",
  blocked_keywords: "[]",
  listen_required_keywords: "[]",
  replace_words: "{}",
  footer: "",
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
  filter_qr_code: true,
  filter_chat_screenshot: false,
  video_watermark: null,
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
  album_wait_seconds: 3,
})

const sourceChannels = ref([""])
const targetChannels = ref([])
const copyTaskId = ref(null)
const copyableTasks = computed(() => props.existingTasks.filter((task) => task?.id))
const blockedKeywordList = computed({
  get() {
    return parseJsonArray(localForm.blocked_keywords)
  },
  set(value) {
    localForm.blocked_keywords = JSON.stringify(uniqueStrings(value), null, 0)
  },
})

const requiredKeywordList = computed({
  get() {
    return parseJsonArray(localForm.listen_required_keywords)
  },
  set(value) {
    localForm.listen_required_keywords = JSON.stringify(uniqueStrings(value), null, 0)
  },
})

watch(
  () => props.form,
  (val) => {
    if (!val) return
    Object.assign(localForm, {
      ...val,
      target_channels: JSON.stringify(taskChannels(val.target_channels)),
      blocked_keywords: normalizeJsonArrayString(val.blocked_keywords || "[]"),
      listen_required_keywords: normalizeJsonArrayString(val.listen_required_keywords || "[]"),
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
    sourceChannels.value = taskChannels(val.source_channels || val.source_channel)
    if (!sourceChannels.value.length) sourceChannels.value.push("")
    targetChannels.value = taskChannels(val.target_channels)
    copyTaskId.value = null
  },
  { immediate: true, deep: true },
)

function applyCopyTask(taskId) {
  const task = props.existingTasks.find((item) => Number(item.id) === Number(taskId))
  if (!task) return

  Object.assign(localForm, {
    blocked_keywords: normalizeJsonArrayString(task.blocked_keywords || "[]"),
    listen_required_keywords: normalizeJsonArrayString(task.listen_required_keywords || "[]"),
    replace_words: task.replace_words || "{}",
    footer: "",
    remove_contact_lines: task.remove_contact_lines ?? true,
    filter_qr_code: task.filter_qr_code ?? true,
    filter_chat_screenshot: task.filter_chat_screenshot ?? false,
    video_watermark: task.video_watermark ?? null,
    use_random_head: task.use_random_head ?? false,
    use_random_body: task.use_random_body ?? false,
    use_random_footer: task.use_random_footer ?? false,
    footer_leading_blank_line: task.footer_leading_blank_line ?? true,
    selected_head_template_group_id: normalizeTemplateId(task.selected_head_template_group_id),
    selected_body_template_group_id: normalizeTemplateId(task.selected_body_template_group_id),
    selected_footer_template_group_id: normalizeTemplateId(task.selected_footer_template_group_id),
    selected_link_template_group_id: normalizeTemplateId(task.selected_link_template_group_id),
    selected_contact_template_group_id: normalizeTemplateId(task.selected_contact_template_group_id),
    selected_head_template_id: normalizeTemplateId(task.selected_head_template_id),
    selected_body_template_id: normalizeTemplateId(task.selected_body_template_id),
    selected_footer_template_id: normalizeTemplateId(task.selected_footer_template_id),
    selected_filter_template_group_id: normalizeTemplateId(task.selected_filter_template_group_id),
    album_wait_seconds: toPositiveNumber(task.album_wait_seconds, 3),
    ai_rewrite_enabled: task.ai_rewrite_enabled ?? false,
    ai_rewrite_provider: task.ai_rewrite_provider === "deepseek" ? "deepseek" : "grok",
    ai_rewrite_model: task.ai_rewrite_model || "",
    ai_rewrite_prompt: task.ai_rewrite_prompt || "",
    ai_prompt_template_id: normalizeTemplateId(task.ai_prompt_template_id),
    ai_prompt_mode: normalizePromptMode(task.ai_prompt_mode),
    ai_rewrite_max_chars: toBoundedNumber(task.ai_rewrite_max_chars, 800, 100, 4000),
    ai_rewrite_ratio: toBoundedNumber(task.ai_rewrite_ratio, 70, 0, 100),
    ai_rewrite_failure_mode: task.ai_rewrite_failure_mode === "skip" ? "skip" : "fallback",
  })

  ElMessage.success("已复制内容规则，频道和分发配置保持不变")
}

function copyTaskLabel(task) {
  const source = task.source_channel || "-"
  const targets = taskChannels(task.target_channels).join(", ") || "-"
  return `#${task.id} ${task.name || "未命名"} | ${source} -> ${targets}`
}

function addSourceChannel() {
  sourceChannels.value.push("")
}

function removeSourceChannel(index) {
  sourceChannels.value.splice(index, 1)
  if (!sourceChannels.value.length) {
    sourceChannels.value.push("")
  }
}

function submit() {
  if (!delivery.value?.validate()) return
  const issue = props.contentProcessingEnabled && watermarkError(localForm.video_watermark)
  if (issue) return ElMessage.warning(issue)
  const sources = uniqueChannels(sourceChannels.value)
  const targets = uniqueChannels(targetChannels.value)

  const payload = {
    ...localForm,
    name: (localForm.name || "").trim(),
    source_channel: sources[0] || "",
    source_channels: sources,
    target_channels: JSON.stringify(targets),
    account_id: normalizeTemplateId(localForm.account_id),
    bot_id: normalizeBotId(localForm.bot_id),
    album_wait_seconds: toPositiveNumber(localForm.album_wait_seconds, 3),
    blocked_keywords: normalizeJsonArrayString(localForm.blocked_keywords),
    listen_required_keywords: normalizeJsonArrayString(localForm.listen_required_keywords),
    footer: "",
    selected_filter_template_group_id: normalizeTemplateId(localForm.selected_filter_template_group_id),
    selected_link_template_group_id: normalizeTemplateId(localForm.selected_link_template_group_id),
    selected_contact_template_group_id: normalizeTemplateId(localForm.selected_contact_template_group_id),
    filter_qr_code: localForm.filter_qr_code,
    filter_chat_screenshot: localForm.filter_chat_screenshot,
    video_watermark: localForm.video_watermark,
    ai_rewrite_enabled: Boolean(localForm.ai_rewrite_enabled),
    ai_rewrite_provider: localForm.ai_rewrite_provider === "deepseek" ? "deepseek" : "grok",
    ai_rewrite_model: (localForm.ai_rewrite_model || "").trim(),
    ai_rewrite_prompt: localForm.ai_rewrite_prompt || "",
    ai_prompt_template_id: normalizeTemplateId(localForm.ai_prompt_template_id),
    ai_prompt_mode: normalizePromptMode(localForm.ai_prompt_mode),
    ai_rewrite_max_chars: toBoundedNumber(localForm.ai_rewrite_max_chars, 800, 100, 4000),
    ai_rewrite_ratio: toBoundedNumber(localForm.ai_rewrite_ratio, 70, 0, 100),
    ai_rewrite_failure_mode: localForm.ai_rewrite_failure_mode === "skip" ? "skip" : "fallback",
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
      listen_required_keywords: "[]",
      replace_words: "{}",
      footer: "",
      remove_contact_lines: false,
      filter_qr_code: false,
      filter_chat_screenshot: false,
      video_watermark: null,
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
  return emit("submit", payload)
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
.field-label {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.add-channel-button {
  width: 22px;
  height: 22px;
  min-height: 22px;
  padding: 0;
}

.channel-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  width: 100%;
}

.channel-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 8px;
  width: 100%;
}

.task-form {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.form-section {
  padding: 12px;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  background: #ffffff;
}

.section-title {
  margin-bottom: 10px;
  font-size: 14px;
  font-weight: 600;
  color: #303133;
}

.field-tip {
  margin-top: 6px;
  font-size: 12px;
  line-height: 1.4;
  color: #909399;
}

.form-grid {
  display: grid;
  gap: 10px 12px;
}

.form-grid.two {
  grid-template-columns: repeat(2, minmax(0, 1fr));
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

  .form-grid.two {
    grid-template-columns: 1fr;
  }
}
</style>
