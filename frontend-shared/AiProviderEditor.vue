<template>
  <el-dialog v-model="visible" :title="row.id ? '编辑供应商' : '新增供应商'"
    class="form-dialog provider-editor" align-center append-to-body destroy-on-close
    width="min(660px, calc(100vw - 24px))" :close-on-click-modal="false"
    :show-close="!locked" :close-on-press-escape="!locked" @closed="emit('close')">
    <el-form ref="editor" label-position="top" :model="form" :rules="rules" :disabled="locked"
      :validate-on-rule-change="false" scroll-to-error @submit.prevent="save">
      <el-form-item v-if="!row.id" label="接入方式">
        <el-segmented :model-value="form.kind" block :options="types" aria-label="接入方式"
          @update:model-value="changeKind" />
      </el-form-item>
      <div class="model-grid">
        <el-form-item label="供应商名称" prop="name">
          <el-input v-model="form.name" maxlength="60" placeholder="例如 频道运营" :readonly="isBuiltIn(row.id)" />
        </el-form-item>
        <el-form-item label="默认模型" prop="model">
          <el-input v-model="form.model" maxlength="120" placeholder="填写服务商提供的模型名称" />
        </el-form-item>
      </div>
      <el-form-item v-if="form.kind === 'compatible'" label="API 基础地址" prop="base_url">
        <el-input v-model="form.base_url" type="url" autocomplete="off" placeholder="https://api.example.com/v1" />
        <div class="hint">请填写可信服务商的公网 HTTPS 地址，可包含 /chat/completions。更换地址需重新填写密钥。</div>
      </el-form-item>
      <p v-else-if="form.kind === 'openai'" class="hint official">OpenAI 官方接口 https://api.openai.com/v1</p>
      <el-form-item label="API Key" prop="api_key">
        <el-input v-model="form.api_key" type="password" show-password autocomplete="new-password"
          :placeholder="row.configured && !addressChanged ? '已配置，留空保留当前密钥' : '输入此供应商的 API Key'" />
        <div class="hint">密钥保存后不回显。保存配置不会调用 AI。</div>
      </el-form-item>
      <div class="prompt-head">
        <strong>专属提示词</strong>
        <request-button v-if="suggestion && !form[current].trim()" link type="primary" :disabled="locked"
          @click="form[current] = suggestion">填入默认写法</request-button>
      </div>
      <el-segmented v-model="current" block :options="promptFields" aria-label="专属提示词用途" />
      <p v-if="form.kind === 'deepseek' && current === 'rewrite_prompt'" class="hint">
        留空沿用原有的自动分类。填写后，自动模式会按这里的写法改写整篇。
      </p>
      <p v-else class="hint">{{ prompt.hint }}{{ form.kind === 'deepseek' && current === 'douyin_prompt'
        ? "此处使用 deepseek-flash 处理视频画面。" : "留空使用默认写法。" }}</p>
      <el-input :key="current" v-model="form[current]" :aria-label="prompt.label + '提示词'"
        type="textarea" :autosize="{ minRows: 4, maxRows: 10 }" :maxlength="8000" show-word-limit :placeholder="suggestion || '在这里填写写作要求'" />
      <el-checkbox v-if="!row.id || row.id !== settings.default_provider" v-model="form.make_default"
        :disabled="(!row.configured || !!addressChanged) && !form.api_key.trim()">设为默认 AI</el-checkbox>
      <p v-else class="hint">当前默认 AI。<span v-if="!isBuiltIn(row.id)">若需移除，请先将其他供应商设为默认。</span></p>
      <div v-if="row.id && (row.configured || !isBuiltIn(row.id))" class="danger-actions">
        <request-button v-if="row.configured" text type="danger" :disabled="locked" @click="confirmAction('clear')">清除密钥</request-button>
        <request-button v-if="!isBuiltIn(row.id)" text type="danger"
          :disabled="locked || row.id === settings.default_provider" @click="confirmAction('remove')">移除供应商</request-button>
      </div>
    </el-form>
    <template #footer>
      <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
      <request-button :disabled="locked" @click="visible = false">取消</request-button>
      <request-button type="primary" :loading="busy" :disabled="locked" @click="save">保存供应商</request-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, onBeforeUnmount, reactive, ref, watch } from "vue"
import { ElMessageBox } from "element-plus"
import {
  apiAddressError, isBuiltIn, profilePayload, promptFields, providerDraft, providerError, providerProfiles,
} from "./aiProviders.mjs"

const props = defineProps({
  row: { type: Object, required: true },
  settings: { type: Object, required: true },
  save: { type: Function, required: true },
  busy: Boolean,
})
const emit = defineEmits(["close"])
const types = [{ label: "OpenAI", value: "openai" }, { label: "OpenAI 兼容服务", value: "compatible" }]
const editor = ref(null)
const visible = ref(true)
const error = ref("")
const form = reactive(providerDraft(props.row))
const current = ref("rewrite_prompt")
const prompt = computed(() => promptFields.find(item => item.value === current.value))
const suggestion = computed(() => props.settings.prompt_defaults?.[form.kind]?.[current.value] || "")
const addressChanged = computed(() => props.row.id && form.kind === "compatible" &&
  form.base_url.trim() !== props.row.base_url)
const pending = ref(false)
const locked = computed(() => props.busy || pending.value)
let active = true
onBeforeUnmount(() => {
  active = false
  form.api_key = ""
})

// A token entered for one endpoint must never be reused at a different one.
watch(() => form.base_url, () => { form.api_key = "" }, { flush: "sync" })
watch(() => form.api_key, value => {
  if (!value.trim() && (!props.row.configured || addressChanged.value)) form.make_default = false
})
function changeKind(kind) {
  if (form.kind === kind || props.row.id) return
  Object.assign(form, {
    kind,
    model: kind === "openai" ? "gpt-5.4-mini" : "",
    base_url: "",
    api_key: "",
  })
  if (!form.name || form.name === "OpenAI") form.name = kind === "openai" ? "OpenAI" : ""
  error.value = ""
  editor.value?.clearValidate()
}

const rules = computed(() => ({
  name: [
    { required: true, whitespace: true, message: "请输入供应商名称", trigger: "blur" },
    {
      validator: (_, value, done) => {
        const duplicate = providerProfiles(props.settings).some(row => row.id !== form.id &&
          row.name.trim().toLowerCase() === value.trim().toLowerCase())
        done(duplicate ? new Error("该名称已使用，请换一个名称") : undefined)
      },
      trigger: "blur",
    },
  ],
  model: [{ required: true, whitespace: true, message: "请输入默认模型名称", trigger: "blur" }],
  base_url: [{
    required: true, trigger: "blur",
    validator: (_, value, done) => {
      const issue = apiAddressError(value)
      done(issue ? new Error(issue) : undefined)
    },
  }],
  api_key: [{
    required: !props.row.id || Boolean(addressChanged.value) || (form.make_default && !props.row.configured),
    whitespace: true, message: "请输入此接口的 API Key", trigger: "blur",
  }],
}))

async function persist(payload) {
  try {
    if (active && await props.save(payload)) {
      form.api_key = ""
      visible.value = false
    }
  } catch (err) {
    error.value = providerError(err)
  }
}

async function save() {
  if (locked.value) return
  error.value = ""
  pending.value = true
  try {
    if (!await editor.value.validate().catch(() => false)) return
    const payload = profilePayload(form, props.row)
    if (form.id && Object.keys(payload.profile).length === 1) {
      visible.value = false
      return
    }
    if (addressChanged.value && !await confirmChange("更换接口地址", "新的密钥和后续任务内容将发送至 " + form.base_url.trim() + "。请确认你信任此服务。")) return
    await persist(payload)
  } finally {
    pending.value = false
  }
}

async function confirmChange(title, message) {
  try {
    await ElMessageBox.confirm(message, title, {
      type: "warning", confirmButtonText: "确认" + title, cancelButtonText: "取消",
      closeOnClickModal: false,
    })
    return true
  } catch {
    return false
  }
}

async function confirmAction(action) {
  if (locked.value) return
  const { id, name } = props.row
  const clear = action === "clear"
  const title = clear ? "清除密钥" : "移除供应商"
  const message = clear
    ? "清除「" + name + "」的密钥后，相关任务将无法调用该模型。"
    : "移除「" + name + "」将同时删除其密钥和三项专属提示词。此操作无法撤销。"
  pending.value = true
  error.value = ""
  try {
    if (await confirmChange(title, message)) {
      await persist(clear ? { profile: { id, clear_api_key: true } } : { remove_provider: id })
    }
  } finally {
    pending.value = false
  }
}
</script>

<style scoped>
:global(.el-dialog.provider-editor) {
  display: flex; flex-direction: column; box-sizing: border-box;
  max-height: calc(100dvh - 32px); padding: 20px;
}
:global(.provider-editor .el-dialog__body) {
  min-height: 0; overflow-y: auto; overscroll-behavior: contain; padding: 2px 8px; margin-inline: -8px;
}
:global(.provider-editor .el-dialog__footer) {
  margin-top: 12px; padding-top: 12px; border-top: 1px solid var(--el-border-color-lighter);
}
.model-grid { display: grid; gap: 0 14px; grid-template-columns: repeat(2, minmax(0, 1fr)); }
.el-segmented { width: 100%; --el-segmented-item-selected-bg-color: var(--el-color-primary); }
.hint { color: var(--el-text-color-secondary); font-size: 12px; line-height: 1.55; margin: 6px 0; overflow-wrap: anywhere; }
.official { margin: -4px 0 10px; }
.prompt-head, .danger-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.prompt-head { margin-bottom: 8px; justify-content: space-between; }
.danger-actions { padding-top: 6px; border-top: 1px solid var(--el-border-color-lighter); }
.danger-actions .el-button { margin-left: 0; }
.el-alert { text-align: left; margin-bottom: 10px; overflow-wrap: anywhere; }
.el-checkbox { margin-top: 8px; }
@media (max-width: 600px) {
  :global(.el-dialog.provider-editor) { padding: 14px; }
  :global(.provider-editor .el-dialog__footer) { padding-bottom: env(safe-area-inset-bottom); }
  .model-grid { grid-template-columns: minmax(0, 1fr); }
  .el-form :deep(.el-form-item:not(.is-error)) { margin-bottom: 12px; }
  .el-form :deep(.el-form-item__label) { margin-bottom: 4px; line-height: 20px; }
  .hint { margin-block: 4px; }
  .official { margin-top: -4px; }
  .el-checkbox { margin-top: 4px; }
  .el-button, .el-checkbox, .el-form :deep(.el-input__wrapper) { min-height: 40px; }
  .el-segmented :deep(.el-segmented__item) { min-height: 38px; padding-inline: 2px; font-size: 13px; }
}
</style>
