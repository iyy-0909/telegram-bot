<template>
  <section class="form-section">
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
        <el-input-tag v-model="blockedKeywordList" save-on-blur placeholder="输入关键词后回车" />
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
      <div class="switch-row">
        <span>跳过含日期或节日的内容</span>
        <el-switch v-model="localForm.filter_dates_holidays" aria-label="跳过含日期或节日的内容" />
      </div>
    </div>
    <div v-if="localForm.filter_chat_screenshot" class="field-help">本地识别聊天截图，保留文案和其他媒体。裁剪、打码或气泡较少时可能漏判。</div>
    <div v-if="localForm.filter_dates_holidays" class="field-help">
      正文或图注含 12.1、12月15日、春节等，跳过整条消息或整组相册。“今天”“今晚”不触发。
    </div>
    <VideoWatermark v-model="localForm.video_watermark" :source-form="localForm" />
  </section>

  <section class="form-section">
    <div class="section-title">AI 改写</div>
    <div class="switch-row">
      <span>启用 AI 改写</span>
      <el-switch v-model="localForm.ai_rewrite_enabled" />
    </div>
    <template v-if="localForm.ai_rewrite_enabled">
      <div class="field-help">先执行现有过滤和联系方式清理，再调用所选模型。未配置密钥或调用失败时按下方策略处理。</div>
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

  <section class="form-section">
    <TemplateRulePanel
      :values="localForm"
      :templates="templates"
      :request-actions="{ 'update': updateTemplateField }"
    />
  </section>
</template>

<script setup>
import VideoWatermark from "./VideoWatermark.vue"
import { computed } from "vue"
import { usesAdaptiveGrok } from "./aiContentTypes.mjs"
import { parseJsonArray, uniqueStrings } from "./cloneKeywords.mjs"
import AiPromptSelect from "./AiPromptSelect.vue"
import AiRewriteRatioField from "./AiRewriteRatioField.vue"
import ReplaceRulesEditor from "./ReplaceRulesEditor.vue"
import TemplateRulePanel from "./TemplateRulePanel.vue"

const props = defineProps({
  localForm: { type: Object, required: true },
  templates: { type: Array, required: true },
  aiPrompts: { type: Array, required: true },
})

const blockedKeywordList = computed({
  get() {
    return parseJsonArray(props.localForm.blocked_keywords)
  },
  set(value) {
    props.localForm.blocked_keywords = JSON.stringify(uniqueStrings(value), null, 0)
  },
})

function enabledTemplateGroupsByType(type) {
  return props.templates.filter(
    (template) => template.type === type && template.enabled && !template.parent_id,
  )
}

function templateLabel(template) {
  return template.name || `模板 ${template.id}`
}

function updateTemplateField({ key, value }) {
  if (Object.prototype.hasOwnProperty.call(props.localForm, key)) {
    props.localForm[key] = value
  }
}
</script>

<style scoped>
.form-section { padding: 12px; border: 1px solid var(--el-border-color); border-radius: var(--el-border-radius-base); }
.section-title { font-size: 14px; font-weight: 600; margin-bottom: 10px; }
.field-help { color: var(--el-text-color-regular); font-size: 12px; line-height: 1.5; margin-top: 6px; }
.form-grid { display: grid; gap: 10px 12px; grid-template-columns: repeat(2, minmax(0,1fr)); }
.form-section :deep(.el-form-item) { margin-bottom: 12px; min-width: 0; }
.switch-grid { display: flex; flex-wrap: wrap; gap: 10px; }
.switch-row { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 4px 10px;
  background: var(--el-fill-color-lighter); border-radius: var(--el-border-radius-base); }
.ai-grid { margin-top: 10px; }
@media (max-width: 900px) {
  .form-section :deep(.el-input-tag__input) { font-size: 16px; }
  .form-section :deep(.el-input-tag) { min-height: 40px; }
  .form-grid { grid-template-columns: minmax(0,1fr); }
  .switch-grid { display: grid; gap: 6px; }
}
</style>
