<template>
  <el-dialog
    :model-value="visible"
    @update:model-value="handleVisibleChange"
    :title="isRelogin ? '重新登录采集账号' : '登录新增采集账号'"
    class="account-login-dialog"
    width="min(640px, calc(100vw - 24px))"
    append-to-body
    destroy-on-close
  >
    <el-alert
      title="验证码和二步验证密码仅用于本次登录。"
      type="info"
      show-icon
      :closable="false"
    />

    <el-steps :active="activeStep" finish-status="success" class="login-steps">
      <el-step title="基础信息" />
      <el-step :title="needPassword ? '二步验证' : '验证码'" />
      <el-step title="完成" />
    </el-steps>

    <el-form
      v-if="activeStep === 0"
      label-width="130px"
      :model="form"
      class="login-form"
    >
      <el-form-item label="账号名称" required>
        <el-input v-model="form.name" placeholder="例如 主采集账号" />
      </el-form-item>

      <el-form-item label="手机号" :required="!isRelogin">
        <el-input
          v-model="form.phone"
          :placeholder="isRelogin && account?.has_phone ? `已配置 ${account.phone_masked || ''}，留空继续使用` : '例如 +86138xxxx 或 86138xxxx'"
        />
        <div v-if="isRelogin && account?.has_phone" class="field-help">手机号不会完整回显；留空会使用当前账号手机号。</div>
      </el-form-item>

      <el-form-item label="代理">
        <el-input
          v-model="form.proxy"
          type="password"
          show-password
          autocomplete="new-password"
          :placeholder="isRelogin && account?.has_proxy ? '代理已配置，留空继续使用' : '可留空，例如 socks5://host:port'"
        />
        <div v-if="isRelogin && account?.has_proxy" class="field-help">代理凭据不会回显；填写新值可替换。</div>
      </el-form-item>

      <el-form-item label="备注">
        <el-input v-model="form.remark" type="textarea" :rows="3" />
      </el-form-item>
    </el-form>

    <div v-else-if="activeStep === 1" class="verify-panel">
      <el-alert
        v-if="!notice"
        :title="verifyHint"
        type="info"
        show-icon
        :closable="false"
      />

      <el-form label-width="130px" class="login-form">
        <el-form-item label="验证码" required>
          <el-input v-model="verifyForm.code" placeholder="请输入 Telegram 验证码" />
        </el-form-item>

        <el-form-item v-if="needPassword" label="二步验证密码" required>
          <el-input
            v-model="verifyForm.password"
            type="password"
            show-password
            placeholder="请输入 Telegram 二步验证密码"
          />
        </el-form-item>
      </el-form>
    </div>

    <div v-else class="success-panel">
      <el-result
        icon="success"
        title="账号登录成功"
        :sub-title="successText"
      />
    </div>

    <el-alert
      v-if="notice"
      :title="notice"
      :type="waiting ? 'warning' : 'error'"
      show-icon
      :closable="false"
    />

    <template #footer>
      <request-button @click="handleVisibleChange(false)">关闭</request-button>

      <request-button
        v-if="activeStep !== 2"
        type="primary"
        :loading="loading"
        :disabled="waiting || loading"
        @click="submit(form)"
      >
        {{ activeStep === 0 ? "发送验证码" : needPassword ? "提交密码" : "登录" }}
      </request-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { useRequestEmit } from '../../../frontend-shared/requestActions.mjs'

import { computed, reactive, ref, watch } from "vue"
import { useAccountLogin } from "../../../frontend-shared/useAccountLogin.mjs"
import { startAccountLogin, verifyAccountLogin } from "../api/accounts"

const props = defineProps({
  requestActions: { type: Object, default: () => ({}) },
  visible: Boolean,
  account: {
    type: Object,
    default: null,
  },
})

const rawEmit = defineEmits(["update:visible", "success"])
const emit = useRequestEmit(rawEmit, props)

const savedAccount = ref(null)
const { step: activeStep, loading, needPassword, verifyForm, waiting, notice, submit, reset } = useAccountLogin({
  startAccountLogin,
  verifyAccountLogin,
  onSuccess(account) {
    savedAccount.value = account
    return emit("success", account)
  },
})

const form = reactive({
  account_id: null,
  name: "",
  phone: "",
  proxy: "",
  remark: "",
  update_existing: false,
})

const isRelogin = computed(() => Boolean(form.account_id))

const verifyHint = computed(() => (
  needPassword.value
    ? "该账号开启了二步验证，请继续输入二步验证密码。"
    : "验证码已发送到 Telegram，请输入收到的验证码。"
))

const successText = computed(() => {
  const account = savedAccount.value || {}
  const username = account.username ? `@${account.username}` : "-"
  return `ID：${account.id || "-"}，用户名：${username}，登录凭证已由系统自动保存`
})

watch(
  () => props.visible,
  (visible) => {
    reset()
    if (!visible) return
    resetState()
  },
  { immediate: true },
)

function resetState() {
  const account = props.account || {}
  savedAccount.value = null
  form.account_id = account.id || null
  form.name = account.name || ""
  form.phone = account.phone || ""
  form.proxy = account.proxy || ""
  form.remark = account.remark || ""
  form.update_existing = Boolean(account.id)
}

function handleVisibleChange(value) {
  emit("update:visible", value)
}
</script>

<style scoped>
.field-help {
  margin-top: 4px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 1.5;
}
</style>

<style scoped>
.login-steps {
  margin: 18px 0;
}

.login-form {
  margin-top: 12px;
}

.verify-panel,
.success-panel {
  margin-top: 12px;
}

:global(.account-login-dialog) {
  display: flex;
  flex-direction: column;
  max-height: calc(100vh - 24px);
  margin: 12px auto !important;
}

:global(.account-login-dialog .el-dialog__body) {
  min-height: 0;
  overflow-y: auto;
}

:global(.account-login-dialog .el-dialog__header),
:global(.account-login-dialog .el-dialog__footer) {
  flex: 0 0 auto;
}

@media (max-width: 480px) {
  .login-form {
    --el-form-label-font-size: 13px;
  }

  .login-steps :deep(.el-step__title) {
    font-size: 12px;
  }
}
</style>
