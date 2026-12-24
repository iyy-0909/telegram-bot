<template>
  <request-button type="primary" :disabled="!text.trim()" @click="start">发送到频道</request-button>
  <el-dialog v-model="open" title="确认发送到频道" class="form-dialog douyin-dialog"
    width="min(530px, calc(100vw - 24px))" align-center append-to-body
    :close-on-click-modal="false" :close-on-press-escape="!sending" :show-close="!sending">
    <el-form label-position="top" :disabled="loading || locked">
      <el-form-item label="发送方式">
        <el-radio-group v-model="mode">
          <el-radio-button value="text">仅文案</el-radio-button>
          <el-radio-button value="video" :disabled="!canAttach">视频＋文案</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <p v-if="!canAttach" class="hint">视频发送支持 50 MB 以内的 MP4 文件。</p>
      <el-form-item label="目标频道">
        <el-skeleton v-if="loading" animated :rows="1" />
        <ScheduledChannelSelect v-else v-model="channelId" :channels="channels" />
      </el-form-item>
      <p v-if="selected" class="identity">
        {{ selected.title }} · {{ selected.username || selected.chat_id }}<br>
        发送机器人 {{ selected.bot_username || selected.bot_name }}
      </p>
    </el-form>
    <div class="preview-label">发送预览 · {{ text.trim().length }} / {{ limit }}</div>
    <video v-if="mode === 'video' && preview" controls playsinline preload="metadata" :src="preview" />
    <div class="post-text">{{ text.trim() }}</div>
    <el-alert v-if="notice" :title="notice" :type="tone" show-icon :closable="false" />
    <template #footer>
      <request-button :disabled="sending" @click="open = false">{{ locked ? '关闭' : '返回编辑' }}</request-button>
      <request-button v-if="uncertain" :loading="checking" @click="check">查询回执</request-button>
      <request-button v-else-if="!locked && (!channels.length || loadError)" :loading="loading" @click="load">刷新频道</request-button>
      <request-button v-else-if="!locked || sending" type="primary" :loading="sending" :disabled="!selected || tooLong" @click="send">
        确认发送
      </request-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, ref, onBeforeUnmount, watch } from "vue"
import ScheduledChannelSelect from "./ScheduledChannelSelect.vue"
import { deliveryPayload, readableError } from "./douyinCopy.mjs"

const props = defineProps({ api: Object, text: String, video: Blob })
const open = ref(false)
const mode = ref("text")
const channels = ref([])
const channelId = ref(null)
const selected = computed(() => channels.value.find(c => c.id === channelId.value))
const preview = ref("")
const canAttach = computed(() => props.video && props.video.size <= 50 * 1024 ** 2 &&
  (props.video.type === "video/mp4" || /\.mp4$/i.test(props.video.name || "")))
const limit = computed(() => mode.value === "video" ? 1024 : 4096)
const tooLong = computed(() => props.text.trim().length > limit.value)
const loading = ref(false)
const sending = ref(false)
const checking = ref(false)
const loadError = ref("")
const status = ref("")
const messageId = ref(null)
const uncertain = computed(() => ["sending", "unknown"].includes(status.value))
const locked = computed(() => !!status.value || sending.value)
const tone = computed(() => status.value === "sent" ? "success" : uncertain.value ? "warning" : "error")
const notice = computed(() => {
  if (sending.value) return "正在发送，请等待 Telegram 回执"
  if (status.value === "sent") return "发送成功，消息编号 " + messageId.value
  if (status.value === "rejected") return "Telegram 拒绝发送，请核对机器人权限和内容后重新预览"
  if (uncertain.value) return "发送结果尚未确认，请查询回执或核对频道，不要重复发送"
  if (loadError.value) return loadError.value
  return tooLong.value ? "文案过长，请返回编辑或选择仅文案" : ""
})
let requestId = ""
let version = 0

function releasePreview() {
  if (preview.value) URL.revokeObjectURL(preview.value)
  preview.value = ""
}
watch([open, mode], () => {
  releasePreview()
  if (open.value && mode.value === "video" && canAttach.value) preview.value = URL.createObjectURL(props.video)
})
onBeforeUnmount(releasePreview)
async function start() {
  open.value = true
  if (uncertain.value || sending.value) return
  mode.value = "text"
  status.value = ""
  await load()
}
async function load() {
  const seq = ++version
  channelId.value = null
  channels.value = []
  loadError.value = ""
  loading.value = true
  try {
    const { data } = await props.api.douyinChannels()
    if (seq !== version) return
    channels.value = data.channels || []
    if (!channels.value.length) loadError.value = "暂无可用频道，请先在「我的频道」绑定可发帖的机器人"
  } catch (e) {
    if (seq === version) loadError.value = await readableError(e)
  } finally {
    if (seq === version) loading.value = false
  }
}
function applyReceipt(data) {
  status.value = ["sent", "rejected", "sending"].includes(data?.status) ? data.status : "unknown"
  messageId.value = data?.message_id
}
async function send() {
  if (locked.value || !selected.value || tooLong.value || loadError.value) return
  requestId = Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, "0")).join("")
  const payload = deliveryPayload(requestId, selected.value, mode.value, props.text)
  sending.value = true
  try {
    applyReceipt((await props.api.publishDouyin(payload, props.video)).data)
  } catch (e) {
    if ([400, 401, 403, 409, 413, 422].includes(e.response?.status)) loadError.value = await readableError(e)
    else status.value = "unknown"
  } finally {
    sending.value = false
  }
}
async function check() {
  if (checking.value) return
  checking.value = true
  try { applyReceipt((await props.api.douyinReceipt(requestId)).data) }
  catch { status.value = "unknown" }
  finally { checking.value = false }
}
</script>

<style scoped>
.identity, .hint { margin: -6px 0 12px; overflow-wrap: anywhere; color: var(--el-text-color-regular); line-height: 1.6; }
.preview-label { color: var(--el-text-color-secondary); margin-bottom: 8px; }
video { width: 100%; max-height: 30dvh; display: block; }
.post-text { white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.7; padding: 12px; background: var(--el-fill-color-light); margin-bottom: 10px; }
</style>
