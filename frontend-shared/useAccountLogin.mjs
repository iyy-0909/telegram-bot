import { computed, onScopeDispose, reactive, ref } from "vue"
import { ElMessage } from "element-plus"

function waitTime(seconds) {
  const hours = Math.floor(seconds / 3600)
  const minutes = Math.floor(seconds / 60) % 60
  return [hours && hours + " 小时", minutes && minutes + " 分", (seconds % 60) + " 秒"]
    .filter(Boolean).join(" ")
}

export function useAccountLogin({ startAccountLogin, verifyAccountLogin, onSuccess }) {
  const step = ref(0)
  const loading = ref(false)
  const needPassword = ref(false)
  const verifyForm = reactive({ code: "", password: "" })
  const error = ref("")
  const remaining = ref(0)
  const waiting = computed(() => remaining.value > 0)
  const notice = computed(() => {
    if (!waiting.value) return error.value
    const action = step.value === 0 ? "重新获取验证码" : "重试"
    return `操作过于频繁，请等待 ${waitTime(remaining.value)} 后${action}。`
  })
  let timer
  let loginId = ""
  let generation = 0

  function resetVerification() {
    step.value = 0
    loginId = ""
    needPassword.value = false
    verifyForm.code = ""
    verifyForm.password = ""
  }

  function reset() {
    generation++
    clearInterval(timer)
    remaining.value = 0
    loading.value = false
    error.value = ""
    resetVerification()
  }
  onScopeDispose(reset)

  function countdown(seconds) {
    const deadline = Date.now() + seconds * 1000
    remaining.value = seconds
    timer = setInterval(() => {
      remaining.value = Math.max(0, Math.ceil((deadline - Date.now()) / 1000))
      if (!remaining.value) clearInterval(timer)
    }, 1000)
  }

  async function submit(form) {
    if (loading.value || waiting.value || step.value === 2) return
    const starting = step.value === 0
    if (starting && !form.name.trim()) return ElMessage.warning("请输入账号名称")
    if (starting && !form.account_id && !form.phone.trim()) return ElMessage.warning("请输入手机号")
    if (!starting && !verifyForm.code.trim()) return ElMessage.warning("请输入验证码")
    if (needPassword.value && !verifyForm.password) return ElMessage.warning("请输入二步验证密码")

    const current = generation
    const fallback = starting ? "发送验证码失败" : "登录验证失败"
    loading.value = true
    error.value = ""
    try {
      const response = starting
        ? await startAccountLogin({ ...form })
        : await verifyAccountLogin({ login_id: loginId, ...verifyForm })
      if (current !== generation) return
      const data = response.data || {}
      if (data.ok && starting && !data.already_authorized) {
        loginId = data.login_id
        step.value = 1
        ElMessage.success(data.message || "验证码已发送")
        return
      }
      if (data.ok) {
        resetVerification()
        step.value = 2
        ElMessage.success(data.message || "账号登录成功")
        await onSuccess(data.account)
        return
      }
      if (data.restart_required || ["login_expired", "login_not_found"].includes(data.code)) {
        resetVerification()
      }
      if (data.code === "flood_wait" && data.retry_after > 0) {
        countdown(data.retry_after)
        return
      }
      if (data.need_password) {
        needPassword.value = true
        if (!data.code) return
      }
      error.value = data.message || fallback
    } catch (cause) {
      if (current !== generation) return
      const body = cause.response?.data
      error.value = body?.message || (typeof body?.detail === "string" && body.detail)
        || (cause.response?.status === 403 ? "当前账号没有登录权限" : fallback + "，请稍后重试。")
    } finally {
      if (current === generation) loading.value = false
    }
  }

  return { step, loading, needPassword, verifyForm, waiting, notice, submit, reset }
}
