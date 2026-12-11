<template>
  <section
    class="account-inbox page"
    :class="{ 'account-inbox--conversation': activePeer }"
    aria-label="Telegram 账号私信"
  >
    <el-tabs
      v-if="!activePeer && enabledAccounts.length"
      class="account-tabs"
      aria-label="Telegram 账号"
      :model-value="selectedAccountId"
      @update:model-value="handleAccountChange"
    >
      <el-tab-pane
        v-for="account in enabledAccounts"
        :key="account.id"
        :name="account.id"
        :label="accountLabel(account)"
        :disabled="loading.ai || loading.send"
      >
        <template #label>
          <span class="account-tab-label">
            {{ accountLabel(account) }}
            <el-badge v-if="unreadByAccount[account.id] > 0" :value="unreadByAccount[account.id]"
              :max="99" :aria-label="`${unreadByAccount[account.id]} 条未读私信`" />
          </span>
        </template>
      </el-tab-pane>
    </el-tabs>

    <template v-if="!activePeer">
      <div v-if="selectedAccount" class="reply-settings-entry">
        <InboxPushToggle :key="'push-' + selectedAccount.id" :account-id="selectedAccount.id"
          @endpoint="pushEndpoint = $event" />
        <InboxReplyTools :key="selectedAccount.id" :account-id="selectedAccount.id" :account-label="accountLabel(selectedAccount)"
          :shanghai-example="hasShanghaiExample" />
      </div>
      <el-alert
        v-if="error"
        type="error"
        show-icon
        :closable="false"
        :title="error"
        class="inbox-alert"
      />

      <div v-if="loading.chats && !peers.length" class="inbox-state" role="status">
        <el-icon class="is-loading"><Loading /></el-icon>
        <span>正在读取私信…</span>
      </div>

      <EmptyState
        v-else-if="!enabledAccounts.length"
        title="暂无可用 Telegram 账号"
        text="请先在更多功能的账号管理中完成账号登录，登录后的账号会出现在这里。"
      />
      <EmptyState
        v-else-if="!peers.length"
        title="暂无私信"
        text="当前账号收到新的私聊后，会自动出现在这里。"
      />
      <div v-else class="peer-list" aria-label="私信联系人列表">
        <button
          v-for="peer in peers"
          :key="peer.id"
          type="button"
          class="peer-row"
          @click="openPeer(peer)"
        >
          <span class="peer-avatar" aria-hidden="true">{{ avatarText(peer) }}</span>
          <span class="peer-main">
            <span class="peer-line">
              <strong>{{ peer.display_name || peer.username || peer.telegram_user_id }}</strong>
              <time>{{ formatShortDate(peer.last_message_at) }}</time>
            </span>
            <span class="peer-line peer-line--secondary">
              <span>{{ peer.last_message_text || '媒体消息' }}</span>
              <el-badge v-if="peer.unread_count" :value="peer.unread_count" class="peer-unread" />
            </span>
          </span>
          <el-icon class="peer-arrow"><ArrowRight /></el-icon>
        </button>
      </div>
    </template>

    <template v-else>

      <el-alert v-if="error" type="error" show-icon :closable="false" :title="error" class="inbox-alert" />
      <div v-if="loading.messages" class="inbox-state" role="status">
        <el-icon class="is-loading"><Loading /></el-icon>
        <span>正在读取对话…</span>
      </div>
      <EmptyState v-else-if="!messages.length" title="暂无消息记录" text="发送第一条回复后，对话会显示在这里。" />
      <div v-else ref="messageListRef" class="message-list" role="region" tabindex="0" aria-label="私信消息记录">
        <article
          v-for="message in messages"
          :key="message.id"
          class="message-bubble"
          :class="message.direction === 'outgoing' ? 'message-bubble--outgoing' : 'message-bubble--incoming'"
        >
          <div v-if="message.media_type" class="message-media">
            <img
              v-if="message.media_type === 'photo' && mediaUrl(message)"
              :src="mediaUrl(message)"
              :alt="message.media_name || '图片消息'"
              class="message-media__image"
            />
            <video
              v-else-if="message.media_type === 'video' && mediaUrl(message)"
              :src="mediaUrl(message)"
              class="message-media__video"
              controls
              preload="metadata"
            />
            <audio
              v-else-if="['audio', 'voice'].includes(message.media_type) && mediaUrl(message)"
              :src="mediaUrl(message)"
              class="message-media__audio"
              controls
              preload="metadata"
            />
            <a
              v-else-if="mediaUrl(message)"
              :href="mediaUrl(message)"
              class="message-media__file"
              target="_blank"
              rel="noopener"
              download
            >
              {{ message.media_name || '下载媒体文件' }}
            </a>
            <span v-else class="message-media__pending">正在加载媒体…</span>
          </div>
          <div v-if="message.text && message.text !== '[媒体消息]'" class="message-bubble__text">{{ message.text }}</div>
          <div v-else-if="!message.media_type" class="message-bubble__text">媒体消息</div>
          <time>
            {{ formatMessageTime(message.sent_at) }}
            <span v-if="message.direction === 'outgoing'" class="message-bubble__state">
              · {{ message.is_read ? '客户已读' : '已发送' }}
            </span>
          </time>
        </article>
      </div>

      <form class="composer" @submit.prevent="sendMessage">
        <div v-if="pendingFile" class="composer__file-preview">
          <span class="composer__file-name">{{ pendingFile.name }}</span>
          <request-button circle plain aria-label="移除附件" title="移除附件" @click="clearPendingFile">
            <el-icon><Close /></el-icon>
          </request-button>
        </div>
        <el-input
          v-model="composer"
          type="textarea"
          :rows="2"
          resize="none"
          maxlength="4000"
          :placeholder="richDraft ? '编辑富文本（HTML）…' : '输入回复内容…'"
          aria-label="回复内容"
          :disabled="loading.send || loading.ai"
          @keydown.ctrl.enter.prevent="sendMessage"
          @keydown.meta.enter.prevent="sendMessage"
        />
        <details v-if="richDraft" class="draft-preview"><summary>富文本预览</summary><PhrasePreview :text="composer" /></details>
        <div class="composer__actions">
          <div class="composer__tools">
            <request-button
              circle
              plain
              aria-label="添加媒体"
              title="添加媒体"
              :disabled="loading.send || loading.ai"
              @click="openFilePicker"
            >
              <el-icon><Paperclip /></el-icon>
            </request-button>
            <request-button plain :loading="loading.ai" :disabled="loading.send || pendingFile" @click="generateAiReply">
              <el-icon><MagicStick /></el-icon>
              AI 拟回复
            </request-button>
            <InboxReplyTools v-if="selectedAccount" :key="selectedAccount.id" conversation
              :account-id="selectedAccount.id" :account-label="accountLabel(selectedAccount)"
              :shanghai-example="hasShanghaiExample" :disabled="loading.ai || loading.send" :draft="composer"
              :rich-draft="richDraft" :has-file="!!pendingFile" @insert="insertPhrase" />
          </div>
          <request-button
            type="primary"
            native
            :loading="loading.send"
            :disabled="(!composer.trim() && !pendingFile) || loading.ai"
            aria-label="发送回复"
            title="发送回复"
            @click="sendMessage"
          >
            <el-icon><Promotion /></el-icon>
            发送
          </request-button>
        </div>
        <input
          ref="fileInputRef"
          class="composer__file-input"
          type="file"
          accept="*/*"
          @change="handleFileChange"
        />
        <div class="composer__meta">
          <div class="composer__hint">Ctrl / ⌘ + Enter 发送 · AI 仅生成草稿</div>
          <span class="composer__count">{{ composer.length }}/4000</span>
        </div>
      </form>
    </template>
  </section>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue"
import { ElMessage } from "element-plus"
import { ArrowRight, Close, Loading, MagicStick, Paperclip, Promotion } from "@element-plus/icons-vue"
import EmptyState from "./EmptyState.vue"
import InboxReplyTools from "./InboxReplyTools.vue"
import InboxPushToggle from "./InboxPushToggle.vue"
import { localSubscription, markPushSeen, pushUnavailable } from "../utils/inboxPush"
import PhrasePreview from "./PhrasePreview"
import {
  generateAccountPrivateAiReply,
  getAccountPrivateChats,
  getAccountPrivateMessages,
  getAccountPrivateMessageMedia,
  sendAccountPrivateMedia,
  sendAccountPrivateMessage,
} from "../api"
import { getErrorMessage } from "../api/client"

const props = defineProps({
  accounts: { type: Array, default: () => [] },
})
const emit = defineEmits(["conversation-change"])

const enabledAccounts = computed(() => props.accounts.filter((account) => account.enabled))
const selectedAccountId = ref(null)
const pushEndpoint = ref("")
let lastSeen = ""
const selectedAccount = computed(() => enabledAccounts.value.find(item => item.id === selectedAccountId.value))
const hasShanghaiExample = computed(() => selectedAccount.value?.username?.replace(/^@/, "").toLowerCase() === "shanghai_xiaozhang")
const peers = ref([])
const unreadByAccount = ref({})
let chatRequest = 0
let lastAppliedChatRequest = 0
const activePeer = ref(null)
const messages = ref([])
const composer = ref("")
const richDraft = ref(false)
function insertPhrase({ text, rich, media }) {
  composer.value = text
  richDraft.value = rich
  if (media) pendingFile.value = media
}
const pendingFile = ref(null)
const fileInputRef = ref(null)
const error = ref("")
const messageListRef = ref(null)
const mediaUrls = reactive({})
const mediaLoading = reactive({})
const loading = ref({ accounts: false, chats: false, messages: false, send: false, ai: false })
let realtimeTimer = null

function accountLabel(account) {
  const name = account.name || `账号 #${account.id}`
  return account.username ? `${name} · @${account.username}` : name
}

function avatarText(peer) {
  return String(peer.display_name || peer.username || peer.telegram_user_id || "?").trim().slice(0, 1).toUpperCase()
}

function formatShortDate(value) {
  if (!value) return ""
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ""
  const now = new Date()
  if (date.toDateString() === now.toDateString()) {
    return date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
  }
  return `${date.getMonth() + 1}/${date.getDate()}`
}

function formatMessageTime(value) {
  if (!value) return ""
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ""
  const now = new Date()
  const sameDay = date.toDateString() === now.toDateString()
  return date.toLocaleString([], sameDay
    ? { hour: "2-digit", minute: "2-digit" }
    : { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" })
}

function mediaUrl(message) {
  return mediaUrls[message.id] || ""
}

async function loadMessageMedia(message) {
  if (!message?.media_type || mediaUrls[message.id] || mediaLoading[message.id]) return
  if (!selectedAccountId.value || !activePeer.value) return
  mediaLoading[message.id] = true
  try {
    const response = await getAccountPrivateMessageMedia(
      selectedAccountId.value,
      activePeer.value.id,
      message.id,
    )
    mediaUrls[message.id] = URL.createObjectURL(response.data)
  } catch {
    mediaUrls[message.id] = ""
  } finally {
    mediaLoading[message.id] = false
  }
}

function loadAllMessageMedia(items = messages.value) {
  items.filter((message) => message.media_type).forEach(loadMessageMedia)
}

function openFilePicker() {
  fileInputRef.value?.click()
}

function clearPendingFile() {
  pendingFile.value = null
}

function handleFileChange(event) {
  const file = event.target.files?.[0] || null
  event.target.value = ""
  if (!file) return
  if (file.size > 50 * 1024 * 1024) {
    error.value = "媒体文件不能超过 50MB"
    return
  }
  error.value = ""
  pendingFile.value = file
}

async function loadChats({ silent = false } = {}) {
  if (!silent) error.value = ""
  if (!selectedAccountId.value) {
    peers.value = []
    return
  }
  if (loading.value.chats) return
  if (!silent) loading.value.chats = true
  const accountId = selectedAccountId.value
  const request = ++chatRequest
  try {
    const response = await getAccountPrivateChats(accountId)
    if (selectedAccountId.value !== accountId || request < lastAppliedChatRequest) return
    lastAppliedChatRequest = request
    peers.value = Array.isArray(response.data?.items) ? response.data.items : []
    unreadByAccount.value = response.data?.unread_by_account ?? {
      ...unreadByAccount.value,
      [accountId]: peers.value.reduce((sum, peer) => sum + Number(peer.unread_count || 0), 0),
    }
  } catch (requestError) {
    if (!silent && selectedAccountId.value === accountId) error.value = getErrorMessage(requestError, "私信列表加载失败，请重试")
  } finally {
    if (!silent && selectedAccountId.value === accountId) loading.value.chats = false
  }
}

async function handleAccountChange(accountId) {
  if (accountId === selectedAccountId.value) return
  selectedAccountId.value = accountId
  loading.value.chats = false
  peers.value = []
  return closePeer()
}

async function openPeer(peer) {
  activePeer.value = peer
  emit("conversation-change", peer)
  messages.value = []
  error.value = ""
  await loadMessages()
}

async function openNotification(accountId, peerId) {
  if (!enabledAccounts.value.some(item => item.id === accountId)) {
    ElMessage.warning("此账号不可用或无权访问")
    return
  }
  if (accountId !== selectedAccountId.value) await handleAccountChange(accountId)
  const peer = peers.value.find(item => item.id === peerId) || { id: peerId, display_name: "正在打开会话…" }
  await openPeer(peer)
}

async function acknowledgeVisible(accountId, peerId, latest) {
  if (!latest || document.visibilityState !== "visible" || !document.hasFocus()
      || pushUnavailable() || Notification.permission !== "granted") return
  const key = [accountId, peerId, latest.id].join("/")
  if (key === lastSeen) return
  const endpoint = pushEndpoint.value || (await localSubscription())?.endpoint
  if (!endpoint || activePeer.value?.id !== peerId || selectedAccountId.value !== accountId) return
  await markPushSeen(accountId, endpoint, peerId, latest.id)
  lastSeen = key
}

function closePeer() {
  emit("conversation-change", null)
  activePeer.value = null
  messages.value = []
  composer.value = ""
  richDraft.value = false
  clearPendingFile()
  loading.value.messages = false
  return loadChats()
}

async function loadMessages({ silent = false } = {}) {
  if (!selectedAccountId.value || !activePeer.value) return
  if (loading.value.messages) return
  if (!silent) {
    loading.value.messages = true
    error.value = ""
  }
  const accountId = selectedAccountId.value
  const peerId = activePeer.value.id
  const stillOpen = () => selectedAccountId.value === accountId && activePeer.value?.id === peerId
  const previousLastMessageId = messages.value.at(-1)?.id
  try {
    const response = await getAccountPrivateMessages(accountId, peerId)
    if (!stillOpen()) return
    const list = messageListRef.value
    const nearBottom = !list || list.scrollHeight - list.clientHeight - list.scrollTop < 48
    messages.value = Array.isArray(response.data?.messages) ? response.data.messages : []
    if (response.data?.peer) {
      activePeer.value = response.data.peer
      emit("conversation-change", response.data.peer)
    }
    loadAllMessageMedia(messages.value)
    if (!silent) loading.value.messages = false
    await nextTick()
    const nextLastMessageId = messages.value.at(-1)?.id
    if (stillOpen()) {
      const incoming = messages.value.findLast(item => item.direction === "incoming")
      void acknowledgeVisible(accountId, peerId, incoming).catch(() => {})
    }
    if (stillOpen() && messageListRef.value && (!silent || (nearBottom && previousLastMessageId !== nextLastMessageId))) {
      messageListRef.value.scrollTop = messageListRef.value.scrollHeight
    }
  } catch (requestError) {
    if (!silent && stillOpen()) error.value = getErrorMessage(requestError, "对话加载失败，请重试")
  } finally {
    if (!silent && stillOpen()) loading.value.messages = false
  }
}

async function sendMessage() {
  if (loading.value.send || loading.value.ai) return
  const text = composer.value.trim()
  if ((!text && !pendingFile.value) || !selectedAccountId.value || !activePeer.value) return
  loading.value.send = true
  error.value = ""
  try {
    const file = pendingFile.value
    const response = file && !file.ref
      ? await sendAccountPrivateMedia(selectedAccountId.value, activePeer.value.id, file, text, richDraft.value)
      : await sendAccountPrivateMessage(selectedAccountId.value, activePeer.value.id, text, richDraft.value ? "html" : "text", file)
    if (response.data?.message) messages.value.push(response.data.message)
    composer.value = ""
    richDraft.value = false
    pendingFile.value = null
    loadAllMessageMedia(messages.value)
    await nextTick()
    if (messageListRef.value) messageListRef.value.scrollTop = messageListRef.value.scrollHeight
  } catch (requestError) {
    error.value = getErrorMessage(requestError, "消息发送失败，请检查账号连接状态")
  } finally {
    loading.value.send = false
  }
}

async function generateAiReply() {
  if (!selectedAccountId.value || !activePeer.value) return
  const accountId = selectedAccountId.value
  const peerId = activePeer.value.id
  const stillOpen = () => selectedAccountId.value === accountId && activePeer.value?.id === peerId
  loading.value.ai = true
  error.value = ""
  try {
    const response = await generateAccountPrivateAiReply(accountId, peerId)
    if (!stillOpen()) return
    composer.value = response.data?.draft || ""
    richDraft.value = false
    if (composer.value) ElMessage.success("AI 回复草稿已生成，请确认后发送")
  } catch (requestError) {
    if (stillOpen()) error.value = getErrorMessage(requestError, "AI 回复生成失败，请检查 AI 设置")
  } finally {
    loading.value.ai = false
  }
}

function startRealtimeSync() {
  if (realtimeTimer) clearInterval(realtimeTimer)
  realtimeTimer = window.setInterval(() => {
    if (activePeer.value) loadMessages({ silent: true })
    else loadChats({ silent: true })
  }, 2500)
}

function stopRealtimeSync() {
  if (!realtimeTimer) return
  clearInterval(realtimeTimer)
  realtimeTimer = null
}

defineExpose({ loadChats, loadMessages, closePeer, openNotification })

onMounted(startRealtimeSync)
onBeforeUnmount(() => {
  stopRealtimeSync()
  Object.values(mediaUrls).forEach((url) => url && URL.revokeObjectURL(url))
})

watch(enabledAccounts, (items) => {
  if (!items.some((item) => Number(item.id) === Number(selectedAccountId.value))) {
    selectedAccountId.value = items[0]?.id || null
    emit("conversation-change", null)
    activePeer.value = null
    messages.value = []
    loadChats()
  }
}, { immediate: true })

</script>

<style scoped>
.draft-preview { max-height: 15dvh; overflow: auto; margin-top: 4px; }
.reply-settings-entry { margin-bottom: 10px; text-align: right; }
.account-inbox {
  padding-bottom: 14px;
}

.account-inbox--conversation {
  display: flex;
  height: 100%;
  min-height: 0;
  flex-direction: column;
  padding: 0;
}

.peer-line,
.composer__actions {
  display: flex;
  align-items: center;
}

.account-tabs {
  flex: none;
  min-width: 0;
}

.account-tabs :deep(.el-tabs__header) {
  margin: 0 0 10px;
}

.account-tab-label {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.inbox-alert {
  margin-bottom: 12px;
}

.inbox-state {
  display: flex;
  min-height: 180px;
  align-items: center;
  justify-content: center;
  gap: 8px;
  color: var(--muted);
}

.peer-list {
  overflow: hidden;
  background: var(--panel);
  border: 1px solid var(--border);
  border-radius: 10px;
}

.peer-row {
  display: flex;
  width: 100%;
  align-items: center;
  gap: 10px;
  padding: 12px;
  color: inherit;
  text-align: left;
  background: transparent;
  border: 0;
  border-bottom: 1px solid var(--border);
  cursor: pointer;
}

.peer-row:last-child {
  border-bottom: 0;
}

.peer-row:active,
.peer-row:focus-visible {
  background: #eff6ff;
  outline: none;
}

.peer-avatar {
  display: inline-flex;
  flex: 0 0 42px;
  width: 42px;
  height: 42px;
  align-items: center;
  justify-content: center;
  border-radius: 50%;
  color: white;
  background: var(--primary);
  font-size: 17px;
  font-weight: 700;
}

.peer-main {
  min-width: 0;
  flex: 1;
}

.peer-line {
  justify-content: space-between;
  gap: 8px;
  min-width: 0;
}

.peer-line strong,
.peer-line span:first-child {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.peer-line time {
  flex: 0 0 auto;
  color: var(--soft);
  font-size: 11px;
}

.peer-line--secondary {
  margin-top: 5px;
  color: var(--muted);
  font-size: 12px;
}

.peer-unread :deep(.el-badge__content) {
  position: static;
  transform: none;
}

.peer-arrow {
  flex: 0 0 auto;
  color: var(--soft);
}


.message-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: calc(100vh - 260px);
  overflow-y: auto;
  padding: 4px 2px 14px;
}

.account-inbox--conversation .message-list {
  flex: 1;
  min-height: 0;
  max-height: none;
  padding: 14px 14px 18px;
  overscroll-behavior: contain;
  scrollbar-gutter: stable;
}

.message-bubble {
  flex: none;
  max-width: 84%;
  align-self: flex-start;
  padding: 9px 11px;
  border-radius: 12px;
  background: #ffffff;
  border: 1px solid var(--border);
}

.message-bubble--incoming {
  border-top-left-radius: 4px;
}

.message-bubble--outgoing {
  align-self: flex-end;
  color: #0f2b16;
  background: #dcfce7;
  border-color: #bbf7d0;
  border-top-right-radius: 4px;
}

.message-bubble__text {
  white-space: pre-wrap;
  word-break: break-word;
  line-height: 1.5;
}

.message-bubble time {
  display: block;
  margin-top: 4px;
  color: var(--soft);
  font-size: 10px;
  text-align: right;
}

.message-bubble__state {
  color: var(--primary);
}

.message-media {
  display: grid;
  gap: 6px;
  margin-bottom: 6px;
}

.message-media__image,
.message-media__video {
  display: block;
  width: min(100%, 280px);
  max-height: 280px;
  object-fit: cover;
  border-radius: 8px;
}

.message-media__audio {
  width: min(100%, 280px);
}

.message-media__file {
  display: inline-flex;
  max-width: 280px;
  padding: 8px 10px;
  overflow: hidden;
  color: var(--primary);
  text-overflow: ellipsis;
  white-space: nowrap;
  background: rgba(255, 255, 255, 0.72);
  border: 1px solid var(--border);
  border-radius: 8px;
}

.message-media__pending {
  color: var(--muted);
  font-size: 12px;
}

.composer {
  margin-top: auto;
  flex: 0 0 auto;
  bottom: 0;
  z-index: 2;
  padding: 10px 14px calc(10px + env(safe-area-inset-bottom));
  background: rgba(245, 247, 251, 0.96);
  border-top: 1px solid var(--border);
  backdrop-filter: blur(12px);
}

.composer__actions {
  justify-content: space-between;
  gap: 8px;
  margin-top: 8px;
}

.composer__tools {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 6px;
}

.composer__file-preview {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 8px;
  padding: 5px 8px;
  color: var(--muted);
  font-size: 12px;
  background: var(--panel);
  border: 1px solid var(--border);
  border-radius: 8px;
}

.composer__file-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.composer__file-input {
  display: none;
}

.composer__actions .el-button {
  margin-left: 0;
}

.composer__hint {
  color: var(--soft);
  font-size: 11px;
}

.composer__meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: 6px;
}

.composer__count {
  color: var(--soft);
  font-size: 11px;
}
</style>
