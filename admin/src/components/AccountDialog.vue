<template>
  <el-dialog
    :model-value="visible"
    @update:model-value="emit('update:visible', $event)"
    title="编辑账号"
    width="min(720px, calc(100vw - 24px))"
    class="account-reply-dialog"
    align-center
    destroy-on-close
  >
    <el-form ref="formRef" :model="localForm" :rules="rules" label-position="top">
      <div class="form-grid">
        <el-form-item label="账号名称" prop="name">
          <el-input v-model="localForm.name" placeholder="例如 主账号" />
        </el-form-item>
        <el-form-item label="Telegram 用户名">
          <el-input v-model="localForm.username" placeholder="例如 review 或 @review" />
        </el-form-item>
        <el-form-item label="代理">
          <el-input
            v-model="localForm.proxy"
            type="password"
            show-password
            autocomplete="new-password"
            :disabled="localForm.clear_proxy"
            :placeholder="isEdit && localForm.has_proxy ? '已配置，留空保持不变' : '留空则使用系统代理'"
          />
          <div v-if="isEdit && localForm.has_proxy" class="field-help">代理凭据不会回显；填写新值可替换。</div>
          <el-checkbox v-if="isEdit && localForm.has_proxy" v-model="localForm.clear_proxy">清除当前代理配置</el-checkbox>
        </el-form-item>
      </div>

      <el-form-item label="账号状态">
        <el-switch v-model="localForm.enabled" active-text="启用" inactive-text="停用" />
      </el-form-item>

      <el-divider content-position="left">私聊自动回复</el-divider>
      <el-alert
        title="仅回复其他用户发给该账号的私聊消息；群组、频道和机器人消息不会触发。"
        type="info"
        :closable="false"
        show-icon
        class="section-tip"
      />

      <section class="reply-section">
        <div class="section-heading">
          <div>
            <div class="section-title">问候消息</div>
            <div v-if="!localForm.greeting_enabled" class="section-description">每位联系人首次私聊时发送一次。</div>
          </div>
          <el-switch v-model="localForm.greeting_enabled" :disabled="uploading || saving" aria-label="启用问候消息" />
        </div>
        <template v-if="localForm.greeting_enabled">
          <GreetingEditor :items="localForm.greeting_messages" :account-id="localForm.id"
            :upload="uploadPhraseMedia" :saving="saving" :show-errors="showErrors" />
          <details class="field-help">
            <summary>文字和附件说明支持 HTML</summary>
            支持 Telegram HTML：<code>&lt;b&gt;加粗&lt;/b&gt;</code>、<code>&lt;i&gt;斜体&lt;/i&gt;</code>、<code>&lt;u&gt;下划线&lt;/u&gt;</code>、<code>&lt;s&gt;删除线&lt;/s&gt;</code>、<code>&lt;code&gt;等宽文字&lt;/code&gt;</code>。
            链接示例：<code>&lt;a href="https://t.me/example"&gt;联系客服&lt;/a&gt;</code>。
            换行请直接按回车，不使用 &lt;br&gt;；普通文本可直接填写。显示尖括号或 &amp; 时请写成 &amp;lt;、&amp;gt;、&amp;amp;。
          </details>
        </template>
      </section>

      <section class="reply-section">
        <div class="section-heading">
          <div>
            <div class="section-title">离线消息</div>
            <div class="section-description">每天营业时间之外收到私聊时自动发送，并按间隔限制重复回复。</div>
          </div>
          <el-switch v-model="localForm.away_enabled" aria-label="启用离线消息" />
        </div>
        <template v-if="localForm.away_enabled">
          <el-form-item label="离线内容" prop="away_message">
            <TelegramEditor v-model="localForm.away_message" target="account"
              switchable v-model:rich="localForm.away_is_html" :disabled="saving"
              :rows="3"
              maxlength="4096"
              show-word-limit
              placeholder="例如：当前为非营业时间，我们将在上班后尽快回复。"
            />
          </el-form-item>
          <div class="schedule-grid">
            <el-form-item label="营业开始" prop="business_start_time">
              <el-time-select v-model="localForm.business_start_time" start="00:00" step="00:30" end="23:30" placeholder="选择开始时间" />
            </el-form-item>
            <el-form-item label="营业结束" prop="business_end_time">
              <el-time-select v-model="localForm.business_end_time" start="00:00" step="00:30" end="23:30" placeholder="选择结束时间" />
            </el-form-item>
            <el-form-item label="重复回复间隔" prop="away_repeat_hours">
              <el-input-number v-model="localForm.away_repeat_hours" :min="1" :max="168" />
              <span class="field-suffix">小时</span>
            </el-form-item>
          </div>
          <div class="schedule-note">按服务器本地时间判断；开始时间晚于结束时间时视为跨夜营业。</div>
        </template>
      </section>

      <el-form-item label="备注">
        <el-input v-model="localForm.remark" type="textarea" :rows="2" />
      </el-form-item>
    </el-form>

    <template #footer>
      <request-button :disabled="saving" @click="emit('update:visible', false)">取消</request-button>
      <request-button type="primary" :loading="saving" :disabled="uploading" @click="submit">保存</request-button>
    </template>
  </el-dialog>
</template>

<script setup>
import TelegramEditor from "../../../frontend-shared/TelegramEditor.vue"
import { useRequestEmit } from '../../../frontend-shared/requestActions.mjs'

import { computed, reactive, ref, watch } from "vue"
import { ElMessage } from "element-plus"
import { uploadPhraseMedia } from "../api/accounts"
import GreetingEditor from "../../../frontend-shared/GreetingEditor.vue"
import { greetingDrafts, greetingPayload } from "../../../frontend-shared/greetings.mjs"

const props = defineProps({
  requestActions: { type: Object, default: () => ({}) }, visible: Boolean, form: Object, isEdit: Boolean, saving: Boolean })
const rawEmit = defineEmits(["update:visible", "submit"])
const emit = useRequestEmit(rawEmit, props)
const formRef = ref(null)

const localForm = reactive({
  id: null, name: "", username: "",
  proxy: "", has_proxy: false, clear_proxy: false, enabled: true, remark: "",
  greeting_enabled: false, greeting_messages: [], away_enabled: false, away_message: "", away_is_html: false,
  business_start_time: "09:00", business_end_time: "18:00", away_repeat_hours: 12,
})
const uploading = computed(() => localForm.greeting_messages.some(item => item.uploading))
const showErrors = ref(false)

const requiredWhen = (enabledField, message) => (_rule, value, callback) => {
  if (localForm[enabledField] && !String(value || "").trim()) callback(new Error(message))
  else callback()
}

const rules = {
  name: [{ required: true, message: "请输入账号名称", trigger: "blur" }],
  away_message: [{ validator: requiredWhen("away_enabled", "请输入离线内容"), trigger: "blur" }],
  business_start_time: [{ required: true, message: "请选择营业开始时间", trigger: "change" }],
  business_end_time: [{ required: true, message: "请选择营业结束时间", trigger: "change" }],
}

watch(() => [props.visible, props.form?.id], () => {
  const val = props.form
  if (!val || !props.visible) return
  showErrors.value = false
  Object.assign(localForm, {
    id: val.id ?? null, name: val.name || "", username: val.username || "",
    proxy: "", has_proxy: Boolean(val.has_proxy), clear_proxy: false, enabled: val.enabled !== false,
    remark: val.remark || "", greeting_enabled: Boolean(val.greeting_enabled),
    greeting_messages: greetingDrafts(val), away_enabled: Boolean(val.away_enabled),
    away_message: val.away_message || "", away_is_html: !!val.away_is_html,
    business_start_time: val.business_start_time || "09:00",
    business_end_time: val.business_end_time || "18:00", away_repeat_hours: Number(val.away_repeat_hours || 12),
  })
}, { immediate: true })

async function submit() {
  showErrors.value = true
  if (!formRef.value || !(await formRef.value.validate().catch(() => false))) return
  let messages
  try {
    messages = greetingPayload(localForm)
  } catch (error) {
    ElMessage.error(error.message)
    return
  }
  await emit("submit", { ...localForm, greeting_messages: messages, username: String(localForm.username || "").trim().replace(/^@+/, "") })
}
</script>

<style scoped>
:global(.el-dialog.account-reply-dialog) { display: flex; flex-direction: column; max-height: calc(100dvh - 32px); }
:global(.account-reply-dialog .el-dialog__body) { overflow-y: auto; padding-right: 6px; }
.field-help summary { cursor: pointer; color: var(--el-color-primary); }
.form-grid, .schedule-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 16px; }
.schedule-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); }
.section-tip { margin-bottom: 12px; }
.reply-section { padding: 14px 0; border-bottom: 1px solid var(--el-border-color-lighter); }
.reply-section + .reply-section { margin-bottom: 16px; }
.section-heading { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; margin-bottom: 12px; }
.section-title { color: var(--el-text-color-primary); font-weight: 600; }
.section-description, .schedule-note { margin-top: 4px; color: var(--el-text-color-secondary); font-size: 13px; line-height: 1.5; }
.field-suffix { margin-left: 8px; color: var(--el-text-color-secondary); }
.field-help { margin-top: 4px; color: var(--el-text-color-secondary); font-size: 12px; line-height: 1.5; }
@media (max-width: 600px) { .form-grid, .schedule-grid { grid-template-columns: 1fr; } .section-heading { gap: 12px; } }
</style>
