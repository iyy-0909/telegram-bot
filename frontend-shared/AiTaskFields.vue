<template>
  <el-alert v-if="!profiles.length" type="warning" :closable="false" title="供应商列表尚未加载，请刷新后再配置 AI。" />
  <section v-else class="rewrite-config">
    <div class="rewrite-grid" :class="{ compact }">
      <el-form-item label="模型供应商">
        <el-select :model-value="form.ai_rewrite_provider" aria-label="模型供应商"
          @update:model-value="id => changeTaskProvider(form, id)">
          <el-option v-if="selected.unavailable" :label="selected.name" :value="selected.id" disabled />
          <el-option v-for="item in profiles" :key="item.id" :label="item.name" :value="item.id" />
        </el-select>
      </el-form-item>
      <el-form-item label="模型名称（可选）">
        <el-input v-model="form.ai_rewrite_model" clearable maxlength="120"
          :placeholder="selected.model ? '默认 ' + selected.model : '使用供应商默认模型'" />
      </el-form-item>
      <el-form-item label="最大输出字数" :error="limitError">
        <el-input-number v-model="form.ai_rewrite_max_chars" :min="100" :max="4000" :precision="0" controls-position="right" />
      </el-form-item>
      <el-form-item label="调用失败时">
        <el-select v-model="form.ai_rewrite_failure_mode" aria-label="调用失败时">
          <el-option label="发送清洗后的原文" value="fallback" />
          <el-option label="跳过本条内容" value="skip" />
        </el-select>
      </el-form-item>
    </div>
    <el-alert v-if="selected.unavailable || !selected.configured" type="warning" :closable="false"
      :title="selected.unavailable ? '原供应商不可用，请重新选择。' : '此供应商尚未保存密钥，调用失败将按上方策略处理。'" />
    <el-form-item label="改写提示词">
      <slot name="prompt-status">
        <AiPromptSelect v-model="form.ai_prompt_template_id" :profile="selected" :prompts="prompts"
          v-model:mode="form.ai_prompt_mode" v-model:legacy="form.ai_rewrite_prompt" />
      </slot>
    </el-form-item>
    <el-form-item v-if="form.ai_prompt_mode !== 'auto' || !autoUsesProvider(selected)" label="改写比例">
      <AiRewriteRatioField v-model="form.ai_rewrite_ratio" :provider="form.ai_rewrite_provider" />
    </el-form-item>
  </section>
</template>

<script setup>
import { computed, inject } from "vue"
import { autoUsesProvider, changeTaskProvider, providerProfiles, selectedProfile } from "./aiProviders.mjs"
import AiPromptSelect from "./AiPromptSelect.vue"
import AiRewriteRatioField from "./AiRewriteRatioField.vue"

const props = defineProps({
  form: { type: Object, required: true },
  prompts: { type: Array, required: true },
  compact: Boolean,
  limitError: String,
})
const settings = inject("aiSettings")
const profiles = computed(() => providerProfiles(settings.value))
const selected = computed(() => selectedProfile(profiles.value, props.form.ai_rewrite_provider))
</script>

<style scoped>
.rewrite-config { margin-top: 12px; min-width: 0; }
.rewrite-grid { display: grid; gap: 0 12px; grid-template-columns: repeat(2, minmax(0, 1fr)); }
.rewrite-grid.compact { grid-template-columns: minmax(0, 1fr); }
.rewrite-grid :deep(.el-input-number) { width: 100%; }
.el-alert { margin-bottom: 12px; }
@media (max-width: 900px) {
  .rewrite-grid { grid-template-columns: minmax(0, 1fr); }
}
</style>
