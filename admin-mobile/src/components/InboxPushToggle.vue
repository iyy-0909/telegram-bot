<template>
  <div class="push-control">
    <div class="push-row">
      <label for="inbox-device-push">本机私信通知</label>
      <el-switch id="inbox-device-push" :model-value="enabled" :loading="busy"
        :disabled="busy || !!unavailable || blocked || !publicKey" aria-label="本机私信通知" @change="toggle" />
    </div>
    <small v-if="error || hint" role="status">{{ error || hint }}
      <request-button v-if="error" link type="primary" :loading="busy" @click="refresh">重试</request-button>
    </small>
  </div>
</template>
<script setup>
import { computed, onMounted, onUnmounted, ref } from "vue"
import { ElMessage } from "element-plus"
import { getErrorMessage } from "../api/client"
import { localSubscription, pushStatus, pushUnavailable, savePush, subscribeBrowser } from "../utils/inboxPush"

const props = defineProps({ accountId: { type: Number, required: true } })
const emit = defineEmits(["endpoint"])
const enabled = ref(false), busy = ref(false), error = ref(""), publicKey = ref("")
const unavailable = pushUnavailable()
const blocked = ref(false)
const hint = computed(() => unavailable || (blocked.value ? "通知已被阻止，可在浏览器的网站设置中允许。" : "仅提醒当前 Telegram 账号，锁屏隐藏消息正文。"))

async function refresh() {
  if (unavailable || busy.value) return
  busy.value = true
  try {
    blocked.value = Notification.permission === "denied"
    const sub = await localSubscription()
    const { data } = await pushStatus(props.accountId, sub?.endpoint || "")
    error.value = ""
    publicKey.value = data.public_key
    enabled.value = !!(data.enabled && sub && Notification.permission === "granted")
    emit("endpoint", enabled.value ? sub.endpoint : "")
  } catch (e) { error.value = getErrorMessage(e, "无法读取通知设置") }
  finally { busy.value = false }
}

async function toggle(on) {
  busy.value = true
  error.value = ""
  try {
    if (on && Notification.permission !== "granted") {
      const permission = await Notification.requestPermission()
      blocked.value = permission === "denied"
      if (permission !== "granted") {
        if (!blocked.value) ElMessage.info("授权后即可收到通知")
        return
      }
    }
    let sub = await localSubscription()
    if (on && !sub) sub = await subscribeBrowser(publicKey.value)
    if (sub) await savePush(props.accountId, sub.endpoint, on ? sub.toJSON().keys : null)
    enabled.value = on
    emit("endpoint", on ? sub.endpoint : "")
    ElMessage.success(on ? "已开启当前账号的通知" : "已关闭当前账号的通知")
  } catch (e) {
    blocked.value = Notification.permission === "denied"
    error.value = e instanceof DOMException
      ? "浏览器未能订阅通知，请检查系统通知权限和网络后重试。"
      : getErrorMessage(e, "设置失败，请重试")
  }
  finally { busy.value = false }
}
onMounted(() => {
  refresh()
  window.addEventListener("focus", refresh)
})
onUnmounted(() => window.removeEventListener("focus", refresh))
</script>
<style scoped>
.push-control { text-align: left; padding: 4px 0 10px; }
.push-row { display: flex; justify-content: space-between; align-items: center; min-height: 44px; font-weight: 600; }
.push-row label { flex: 1; line-height: 44px; cursor: pointer; }
.push-row .el-switch { min-height: 44px; }
.push-control small { display: block; color: var(--el-text-color-regular); }
</style>
