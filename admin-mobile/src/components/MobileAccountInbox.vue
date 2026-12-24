<template>
  <section
    class="account-inbox page"
    :class="{ 'account-inbox--conversation': activePeer }"
    aria-label="Telegram 账号私信"
  >
    <template v-if="!activePeer">
      <header class="account-switcher">
        <div class="inbox-heading">
          <strong>私信</strong>
          <el-select v-if="enabledAccounts.length"
            aria-label="切换 Telegram 账号"
            placeholder="选择 Telegram 账号"
            :model-value="selectedAccountId"
            @update:model-value="handleAccountChange"
          >
            <template #label="{ label, value }">
              <span class="account-option">
                <span class="account-option__name">{{ label }}</span>
                <el-badge v-if="unreadByAccount[value] > 0" :value="unreadByAccount[value]" :max="99"
                  :aria-label="`${unreadByAccount[value]} 条未读私信`" />
              </span>
            </template>
            <el-option v-for="account in enabledAccounts" :key="account.id" :value="account.id" :label="accountLabel(account)">
              <span class="account-option">
                <span class="account-option__name">{{ accountLabel(account) }}</span>
                <el-badge v-if="unreadByAccount[account.id] > 0" :value="unreadByAccount[account.id]" :max="99"
                  :aria-label="`${unreadByAccount[account.id]} 条未读私信`" />
              </span>
            </el-option>
          </el-select>
          <request-button circle text aria-label="刷新私信" title="刷新私信"
            :loading="loading.chats || accountsLoading" @click="selectedAccount ? loadChats() : emit('reload-accounts')">
            <el-icon><Refresh /></el-icon>
          </request-button>
          <InboxReplyTools v-if="selectedAccount" :key="selectedAccount.id" :account-id="selectedAccount.id"
            :account-label="accountLabel(selectedAccount)" :shanghai-example="hasShanghaiExample">
            <InboxPushToggle :account-id="selectedAccount.id" @endpoint="pushEndpoint = $event" />
          </InboxReplyTools>
        </div>
        <div v-if="selectedAccount && (peers.length || query || unreadOnly)" class="inbox-filters">
          <el-input v-model="query" :prefix-icon="Search" clearable aria-label="搜索私信"
            placeholder="搜索客户、用户名或最近消息" />
          <button type="button" class="unread-filter" :aria-pressed="unreadOnly" @click="unreadOnly = !unreadOnly">
            <el-icon v-if="unreadOnly"><Check /></el-icon>未读
          </button>
        </div>
      </header>
      <el-alert
        v-if="error || syncError"
        type="error"
        show-icon
        :closable="false"
        :title="error || syncError"
        class="inbox-alert"
      />

      <div v-if="(loading.chats || accountsLoading) && !peers.length" class="inbox-state" role="status">
        <el-icon class="is-loading"><Loading /></el-icon>
        <span>正在读取私信…</span>
      </div>

      <EmptyState
        v-else-if="!enabledAccounts.length"
        title="暂无可用 Telegram 账号"
        text="请先在更多功能的账号管理中完成账号登录，登录后的账号会出现在这里。"
      />
      <EmptyState
        v-else-if="!peers.length && !error && !syncError"
        title="暂无私信"
        text="这个账号收到新私信后会显示在这里。"
      />
      <div v-else-if="peers.length && !visiblePeers.length" class="no-matches">
        <strong>{{ query.trim() ? '没有找到匹配的会话' : '未读私信都处理完了' }}</strong>
        <el-button link type="primary" @click="resetFilters">查看全部私信</el-button>
      </div>
      <div v-else-if="peers.length" class="peer-list" aria-label="私信联系人列表">
        <request-button native
          v-for="peer in visiblePeers"
          :key="peer.id"
          class="peer-row"
          @click="openPeer(peer)"
        >
          <span class="peer-avatar" aria-hidden="true" :style="{ background: avatarColors[peer.id % avatarColors.length] }">{{ avatarText(peer) }}</span>
          <span class="peer-main">
            <span class="peer-line">
              <strong>{{ peer.display_name || peer.username || peer.telegram_user_id }}</strong>
              <time>{{ formatShortDate(peer.last_message_at) }}</time>
            </span>
            <span class="peer-line peer-line--secondary">
              <span v-if="drafts.has(draftKey(peer))"><em>草稿</em> {{ drafts.get(draftKey(peer)).text || '附件' }}</span>
              <span v-else>{{ peer.last_message_text || '媒体消息' }}</span>
              <el-badge v-if="peer.unread_count" :value="peer.unread_count" class="peer-unread" />
            </span>
          </span>
        </request-button>
      </div>
    </template>

    <template v-else>

      <el-alert v-if="error || syncError" type="error" show-icon :closable="false" :title="error || syncError" class="inbox-alert" />
      <div v-if="loading.messages" class="inbox-state" role="status">
        <el-icon class="is-loading"><Loading /></el-icon>
        <span>正在读取对话…</span>
      </div>
      <EmptyState v-else-if="!messages.length && !error && !syncError" title="暂无消息记录" text="发送第一条回复后，对话会显示在这里。" />
      <div v-else ref="messageListRef" class="message-list" @scroll.passive="queueVisibleRead" role="region" tabindex="0" aria-label="私信消息记录">
        <article
          v-for="message in messages"
          :key="message.id"
          :data-message-id="message.id"
          class="message-bubble"
          :class="message.direction === 'outgoing' ? 'message-bubble--outgoing' : 'message-bubble--incoming'"
        >
          <InboxMessageMedia
            v-if="message.media_type"
            :message="message"
            :account-id="selectedAccountId"
            :peer-id="activePeer.id"
          />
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
        <div v-if="pendingFiles.length" class="composer__files" aria-label="待发送附件" role="list">
          <div v-for="(file, index) in pendingFiles" :key="index" class="composer__file-preview" role="listitem">
            <span v-if="pendingFiles.length > 1" class="composer__file-index">{{ index + 1 }}/{{ pendingFiles.length }}</span>
            <span class="composer__file-name" :title="file.name">{{ file.name }}</span>
            <request-button circle text :aria-label="'移除附件 ' + file.name" title="从草稿移除附件"
              :disabled="loading.send" @click="pendingFiles.splice(index, 1)">
              <el-icon><Close /></el-icon>
            </request-button>
          </div>
        </div>
        <div v-if="captionTooLong" class="composer__validation" role="alert">附件说明不能超过 1024 个字符，请缩短后发送</div>
        <div class="composer__tools">
          <InboxReplyTools v-if="selectedAccount" :key="selectedAccount.id" conversation
            :account-id="selectedAccount.id" :account-label="accountLabel(selectedAccount)"
            :shanghai-example="hasShanghaiExample" :disabled="loading.ai || loading.send" :draft="composer"
            :rich-draft="richDraft" :has-file="!!pendingFiles.length" @insert="insertPhrase" />
          <request-button text :loading="loading.ai" :disabled="loading.send || !!pendingFiles.length" @click="generateAiReply">
            <el-icon><MagicStick /></el-icon>AI 拟回复
          </request-button>
          <span v-if="pendingFiles.length" class="composer__count">{{ captionLength }}/1024</span>
          <span v-else-if="composer.length >= 3600" class="composer__count">{{ composer.length }}/4000</span>
        </div>
        <div class="composer__actions">
          <request-button circle text aria-label="添加媒体" :title="hasPhraseMedia ? '请先移除常用语附件' : '添加媒体'"
            :disabled="loading.send || loading.ai || hasPhraseMedia" @click="openFilePicker">
            <el-icon><Paperclip /></el-icon>
          </request-button>
          <TelegramEditor :key="draftKey(activePeer)" target="account" compact
            v-model="composer" switchable v-model:rich="richDraft"
            :autosize="{ minRows: 1, maxRows: 5 }"
            resize="none"
            maxlength="4000"
            :placeholder="richDraft ? '编辑富文本（HTML）…' : '输入消息…'"
            aria-label="回复内容"
            :aria-invalid="captionTooLong"
            :disabled="loading.send || loading.ai"
            @keydown.ctrl.enter.prevent="sendMessage"
            @keydown.meta.enter.prevent="sendMessage"
          />
          <request-button type="primary" circle :loading="loading.send"
            :disabled="!canSend"
            aria-label="发送回复" title="发送回复" @click="sendMessage">
            <el-icon><Promotion /></el-icon>
          </request-button>
        </div>
        <input
          ref="fileInputRef"
          class="composer__file-input"
          type="file"
          accept="*/*"
          @change="handleFileChange"
        />
      </form>
    </template>
  </section>
</template>

<script setup>
import { createVisibleRefresh } from "../../../frontend-shared/visibleRefresh.mjs"
import { useRequestEmit } from '../../../frontend-shared/requestActions.mjs'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue"
import { ElMessage } from "element-plus"
import { Check, Close, Loading, MagicStick, Paperclip, Promotion, Refresh, Search } from "@element-plus/icons-vue"
import EmptyState from "./EmptyState.vue"
import InboxReplyTools from "./InboxReplyTools.vue"
import InboxMessageMedia from "./InboxMessageMedia.vue"
import InboxPushToggle from "./InboxPushToggle.vue"
import { localSubscription, markPushSeen, pushUnavailable } from "../utils/inboxPush"
import TelegramEditor from "../../../frontend-shared/TelegramEditor.vue"
import { attachmentError, mediaList, packMedia, visibleLength } from "../../../frontend-shared/replyPhrases.mjs"
import {
  acknowledgePrivateMessage,
  generateAccountPrivateAiReply,
  getAccountPrivateChats,
  getAccountPrivateMessages,
  sendAccountPrivateMedia,
  sendAccountPrivateMessage,
} from "../api"
import { getErrorMessage } from "../api/client"

const props = defineProps({
  requestActions: { type: Object, default: () => ({}) },
  accounts: { type: Array, default: () => [] },
  initialAccountId: Number,
  accountsLoading: Boolean,
  drafts: { type: Map, required: true },
})
const rawEmit = defineEmits(["conversation-change", "account-change", "reload-accounts"])
const emit = useRequestEmit(rawEmit, props)

const enabledAccounts = computed(() => props.accounts.filter((account) => account.enabled))
const selectedAccountId = ref(props.initialAccountId)
const pushEndpoint = ref("")
let lastSeen = ""
let pendingSeen = ""
const selectedAccount = computed(() => enabledAccounts.value.find(item => item.id === selectedAccountId.value))
const hasShanghaiExample = computed(() => selectedAccount.value?.username?.replace(/^@/, "").toLowerCase() === "sample_05")
const peers = ref([])
const query = ref("")
const unreadOnly = ref(false)
const avatarColors = ["#3574ca", "#08837e", "#996021", "#7660ba", "#be5870", "#477a47"]
const drafts = props.drafts
let listScroll = 0
let messageRequest = 0
let messageTag = ""
const visiblePeers = computed(() => {
  const term = query.value.trim().toLowerCase()
  return peers.value.filter(peer => {
    if (unreadOnly.value && !peer.unread_count) return false
    return !term || [peer.display_name, peer.username && '@' + peer.username, peer.last_message_text]
      .some(value => value?.toLowerCase().includes(term))
  })
})

function resetFilters() {
  query.value = ""
  unreadOnly.value = false
}

function draftKey(peer) {
  return [selectedAccountId.value, peer.id].join("/")
}

function saveDraft() {
  if (!activePeer.value) return
  const key = draftKey(activePeer.value)
  if (composer.value || pendingFiles.value.length) {
    drafts.set(key, { text: composer.value, rich: richDraft.value, media: packMedia(pendingFiles.value) })
  } else {
    drafts.delete(key)
  }
}
const unreadByAccount = ref({})
let chatTag = ""
const activePeer = ref(null)
const messages = ref([])
const composer = ref("")
const richDraft = ref(false)
const pendingFiles = ref([])

function insertPhrase({ text, rich, media }) {
  composer.value = text
  richDraft.value = rich
  const files = mediaList(media)
  if (files.length) pendingFiles.value = files
}

const hasPhraseMedia = computed(() => pendingFiles.value.some(file => file.ref))
const captionLength = computed(() => visibleLength(composer.value.trim(), richDraft.value))
const captionTooLong = computed(() => pendingFiles.value.length > 0 && captionLength.value > 1024)
const fileInputRef = ref(null)
const error = ref("")
const syncError = ref("")
const messageListRef = ref(null)
const loading = ref({ chats: false, messages: false, send: false, ai: false })
const canSend = computed(() => !!selectedAccount.value && !!activePeer.value
  && !loading.value.send && !loading.value.ai && !captionTooLong.value
  && !!(composer.value.trim() || pendingFiles.value.length))
const sync = createVisibleRefresh({
  key: () => selectedAccountId.value && [selectedAccountId.value, activePeer.value?.id || "list"].join("/"),
  load: options => activePeer.value ? fetchMessages(options) : fetchChats(options),
  delay(idle, failures) {
    if (failures) return 5000 * 2 ** Math.min(failures - 1, 3)
    if (!activePeer.value) return Math.min(30000, 5000 * 2 ** Math.min(idle, 3))
    // A foreground device has 3.5 s to suppress its Web Push notification.
    if (pushEndpoint.value && document.hasFocus()) return 2500
    return 2500 * 2 ** Math.min(idle, 2)
  },
})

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

function openFilePicker() {
  fileInputRef.value?.click()
}

function handleFileChange(event) {
  const file = event.target.files?.[0] || null
  event.target.value = ""
  if (!file || hasPhraseMedia.value || loading.value.send) return
  error.value = attachmentError([file], 0)
  if (error.value) return
  pendingFiles.value = [file]
}

function loadChats() {
  if (!activePeer.value) return sync.refresh()
}

function loadMessages() {
  if (activePeer.value) return sync.refresh()
}

async function fetchChats({ silent, signal }) {
  if (!silent) {
    syncError.value = ""
    loading.value.chats = true
  }
  const accountId = selectedAccountId.value
  try {
    const response = await getAccountPrivateChats(accountId, { signal, etag: silent && chatTag })
    if (signal.aborted) return
    syncError.value = ""
    if (response.status === 304) return "unchanged"
    chatTag = response.headers?.etag || ""
    peers.value = Array.isArray(response.data?.items) ? response.data.items : []
    unreadByAccount.value = response.data?.unread_by_account ?? {
      ...unreadByAccount.value,
      [accountId]: peers.value.reduce((sum, peer) => sum + Number(peer.unread_count || 0), 0),
    }
  } catch (requestError) {
    if (signal.aborted) return
    if (!silent || !peers.value.length) syncError.value = getErrorMessage(requestError, "私信列表加载失败，请重试")
    return "failed"
  } finally {
    if (!signal.aborted) loading.value.chats = false
  }
}

function handleAccountChange(accountId, refresh = true) {
  if (accountId === selectedAccountId.value) return
  if (activePeer.value) closePeer(false)
  chatTag = ""
  selectedAccountId.value = accountId
  emit("account-change", accountId)
  resetFilters()
  pushEndpoint.value = ""
  loading.value.chats = false
  peers.value = []
  window.scrollTo(0, 0)
  if (refresh) return loadChats()
}

async function openPeer(peer) {
  if (activePeer.value) saveDraft()
  else listScroll = window.scrollY
  sync.cancel()
  loading.value.chats = false
  messageTag = ""
  syncError.value = ""
  readThrough = 0
  readRetryAt = 0
  activePeer.value = peer
  const draft = drafts.get(draftKey(peer))
  composer.value = draft?.text || ""
  pendingFiles.value = mediaList(draft?.media)
  richDraft.value = !!draft?.rich
  loading.value.messages = false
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
  if (accountId !== selectedAccountId.value) handleAccountChange(accountId, false)
  if (accountId !== selectedAccountId.value || disposed) return
  const peer = peers.value.find(item => item.id === peerId) || { id: peerId, display_name: "正在打开会话…" }
  await openPeer(peer)
}

let disposed = false
let readThrough = 0
let readRetryAt = 0
let pendingRead = ""
let readTimer = null

function visibleIncoming() {
  if (disposed || !activePeer.value || !messageListRef.value ||
      document.visibilityState !== "visible" || !document.hasFocus()) return
  const latest = messages.value.findLast(item => item.direction === "incoming")
  if (!latest) return
  const list = messageListRef.value
  const bubble = list.querySelector(`[data-message-id="${latest.id}"]`)
  if (!bubble) return
  const bounds = list.getBoundingClientRect()
  const rect = bubble.getBoundingClientRect()
  const top = Math.max(bounds.top, rect.top, 0)
  const bottom = Math.min(bounds.bottom, rect.bottom, window.innerHeight)
  if (bottom <= top || !bubble.contains(document.elementFromPoint(
    (rect.left + rect.right) / 2, (top + bottom) / 2,
  ))) return
  return latest
}

function queueVisibleRead() {
  if (disposed || !activePeer.value || typeof document === "undefined") return
  clearTimeout(readTimer)
  readTimer = setTimeout(acknowledgeVisible, 100)
}

async function markDeviceSeen(accountId, peerId, latest, key) {
  if (key === lastSeen || key === pendingSeen || pushUnavailable() || Notification.permission !== "granted") return
  pendingSeen = key
  try {
    const endpoint = pushEndpoint.value || (await localSubscription())?.endpoint
    if (!endpoint || selectedAccountId.value !== accountId || activePeer.value?.id !== peerId ||
        visibleIncoming()?.id !== latest.id) return
    pushEndpoint.value = endpoint
    await markPushSeen(accountId, endpoint, peerId, latest.id)
    lastSeen = key
  } finally {
    if (pendingSeen === key) pendingSeen = ""
  }
}

async function acknowledgeVisible() {
  const latest = visibleIncoming()
  if (!latest) return
  const accountId = selectedAccountId.value
  const peerId = activePeer.value.id
  const key = [accountId, peerId, latest.id].join("/")
  void markDeviceSeen(accountId, peerId, latest, key).catch(() => {})
  const mid = Number(latest.telegram_message_id)
  if (latest.is_read) readThrough = Math.max(readThrough, mid)
  if (!(mid > readThrough) || pendingRead === key || Date.now() < readRetryAt) return
  const current = () => !disposed && selectedAccountId.value === accountId && activePeer.value?.id === peerId
  pendingRead = key
  try {
    const { data } = await acknowledgePrivateMessage(accountId, peerId, latest.id)
    if (!current()) return
    if (data?.ok) readThrough = Math.max(readThrough, mid)
    else readRetryAt = Date.now() + 5000
  } catch {
    // Retry only on a subsequent foreground check, never as a background write.
    if (current()) readRetryAt = Date.now() + 5000
  } finally {
    if (pendingRead === key) pendingRead = ""
  }
}

function closePeer(refresh = true) {
  sync.cancel()
  clearTimeout(readTimer)
  saveDraft()
  messageRequest++
  emit("conversation-change", null)
  activePeer.value = null
  messages.value = []
  composer.value = ""
  richDraft.value = false
  pendingFiles.value = []
  loading.value.messages = false
  error.value = ""
  syncError.value = ""
  if (refresh) {
    nextTick(() => window.scrollTo(0, listScroll))
    return loadChats()
  }
}

async function fetchMessages({ silent, signal }) {
  if (!silent) {
    loading.value.messages = true
    syncError.value = ""
  }
  const accountId = selectedAccountId.value
  const peerId = activePeer.value.id
  const request = ++messageRequest
  const stillOpen = () => !signal.aborted && request === messageRequest && selectedAccountId.value === accountId && activePeer.value?.id === peerId
  const previousLastMessageId = messages.value.at(-1)?.id
  try {
    const response = await getAccountPrivateMessages(accountId, peerId, {
      signal, polling: silent, etag: silent && messageTag,
    })
    if (!stillOpen()) return
    syncError.value = ""
    if (response.status === 304) {
      queueVisibleRead()
      return "unchanged"
    }
    messageTag = response.headers?.etag || ""
    const list = messageListRef.value
    const nearBottom = !list || list.scrollHeight - list.clientHeight - list.scrollTop < 48
    messages.value = Array.isArray(response.data?.messages) ? response.data.messages : []
    if (response.data?.peer) {
      const contact = peers.value.find(item => item.id === peerId)
      if (contact) Object.assign(contact, response.data.peer)
      activePeer.value = response.data.peer
      emit("conversation-change", response.data.peer)
    }
    if (!silent) loading.value.messages = false
    await nextTick()
    const nextLastMessageId = messages.value.at(-1)?.id
    if (stillOpen() && messageListRef.value && (!silent || (nearBottom && previousLastMessageId !== nextLastMessageId))) {
      messageListRef.value.scrollTop = messageListRef.value.scrollHeight
    }
    if (stillOpen()) queueVisibleRead()
  } catch (requestError) {
    if (stillOpen() && (!silent || !messages.value.length)) {
      syncError.value = getErrorMessage(requestError, "对话加载失败，请重试")
    }
    return "failed"
  } finally {
    if (!silent && stillOpen()) loading.value.messages = false
  }
}

async function sendMessage() {
  if (!canSend.value) return
  const text = composer.value.trim()
  const media = packMedia(pendingFiles.value)
  loading.value.send = true
  const key = draftKey(activePeer.value)
  const stillOpen = () => activePeer.value && draftKey(activePeer.value) === key
  error.value = ""
  try {
    const { data } = media instanceof File
      ? await sendAccountPrivateMedia(selectedAccountId.value, activePeer.value.id, media, text, richDraft.value)
      : await sendAccountPrivateMessage(selectedAccountId.value, activePeer.value.id, text, richDraft.value ? "html" : "text", media)
    const sent = data?.messages ?? [data?.message]
    const expected = Array.isArray(media) ? media.length : 1
    if (data?.ok === false || !Array.isArray(sent) || sent.length !== expected
      || sent.some(message => !message?.id) || new Set(sent.map(message => message.id)).size !== expected) {
      throw new Error("发送回执不完整，请先核对聊天记录，避免重复发送")
    }
    drafts.delete(key)
    if (!stillOpen()) return
    if (!loading.value.messages) messageRequest++
    // A poll can contain some or all of a media group before the send finishes.
    const byId = new Map(messages.value.map(message => [message.id, message]))
    for (const message of sent) if (!byId.has(message.id)) byId.set(message.id, message)
    messages.value = [...byId.values()].sort((a, b) => a.telegram_message_id - b.telegram_message_id)
    composer.value = ""
    richDraft.value = false
    pendingFiles.value = []
    await nextTick()
    if (messageListRef.value) messageListRef.value.scrollTop = messageListRef.value.scrollHeight
  } catch (requestError) {
    const uncertain = Array.isArray(media) && (["ERR_NETWORK", "ECONNABORTED", "ETIMEDOUT"].includes(requestError.code)
      || requestError.response?.status >= 500)
    const detail = uncertain ? "附件发送结果未知，请先核对聊天记录，避免重复发送"
      : getErrorMessage(requestError, "消息发送失败，请检查账号连接状态")
    if (stillOpen()) error.value = detail
    else ElMessage.error(detail)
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

defineExpose({ loadChats, loadMessages, closePeer, openNotification })

onMounted(() => {
  sync.start()
  window.addEventListener("focus", queueVisibleRead)
  document.addEventListener("visibilitychange", queueVisibleRead)
})
onBeforeUnmount(() => {
  disposed = true
  sync.stop()
  clearTimeout(readTimer)
  window.removeEventListener("focus", queueVisibleRead)
  document.removeEventListener("visibilitychange", queueVisibleRead)
})

watch(enabledAccounts, (items) => {
  if (!items.some((item) => Number(item.id) === Number(selectedAccountId.value))) {
    if (activePeer.value) closePeer(false)
    chatTag = ""
    syncError.value = ""
    pushEndpoint.value = ""
    selectedAccountId.value = items[0]?.id || null
    emit("account-change", selectedAccountId.value)
    loading.value.chats = false
    peers.value = []
    resetFilters()
    loadChats()
  } else if (!peers.value.length && !activePeer.value) {
    loadChats()
  }
}, { immediate: true })

</script>

<style scoped>

.account-inbox {
  padding: 0;
  background: var(--panel);
  min-height: calc(100dvh - 72px - env(safe-area-inset-bottom));
}
.account-inbox :deep(.empty-state) { margin: 18px 14px; }
.no-matches {
  display: grid;
  gap: 12px;
  justify-items: center;
  padding: 48px 12px;
}
.no-matches :deep(.el-button) { min-height: 44px; }

.account-inbox--conversation {
  display: flex;
  height: 100%;
  min-height: 0;
  flex-direction: column;
  padding: 0;
  background: var(--bg);
}

.peer-line,
.composer__actions {
  display: flex;
  align-items: center;
}

.account-switcher {
  position: sticky;
  top: 0;
  z-index: 13;
  padding: calc(6px + env(safe-area-inset-top)) 14px 9px;
  background: var(--panel);
  border-bottom: 1px solid var(--border);
}
.inbox-heading, .inbox-filters {
  display: flex;
  align-items: center;
  gap: 8px;
}
.inbox-heading strong { font-size: 19px; flex: none; margin-right: auto; }
.inbox-heading :deep(.el-select) { flex: 1; min-width: 0; }
.inbox-heading :deep(.el-select__wrapper) {
  min-height: 44px;
  padding: 0 5px;
  box-shadow: none;
  background: transparent;
}
.inbox-heading :deep(.el-select__placeholder) { color: var(--primary); font-weight: 600; }
.inbox-heading :deep(.el-select__caret) { color: var(--primary); }
.inbox-heading :deep(.el-select__wrapper.is-focused) { outline: 2px solid var(--el-color-primary-light-7); }
.inbox-heading :deep(.el-button) {
  margin: 0 -4px;
  width: 44px;
  height: 44px;
  color: var(--primary);
  font-size: 20px;
}
.inbox-filters { margin-top: 4px; }
.inbox-filters :deep(.el-input__wrapper) {
  height: 40px;
  border-radius: 12px;
  background: #f1f4f8;
  box-shadow: none;
}
.inbox-filters :deep(.el-input__wrapper.is-focus) { box-shadow: 0 0 0 1px var(--primary); }
.unread-filter {
  flex: none;
  height: 40px;
  min-width: 62px;
  border-radius: 12px;
  border: 0;
  background: #f1f4f8;
  color: var(--el-text-color-regular);
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 3px;
}
.unread-filter[aria-pressed=true] { color: #fff; background: var(--primary); }

.account-option {
  display: flex;
  align-items: center;
  gap: 8px;
}

.account-option__name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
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

.peer-list { padding: 0 14px; }

.peer-row {
  display: flex;
  width: 100%;
  align-items: center;
  gap: 10px;
  padding: 12px 0;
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
  flex: 0 0 48px;
  width: 48px;
  height: 48px;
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

.peer-line strong { font-size: 15px; }
.peer-line time {
  flex: 0 0 auto;
  color: var(--muted);
  font-size: 12px;
}
.peer-line--secondary {
  margin-top: 5px;
  color: var(--muted);
  font-size: 13px;
}
.peer-line--secondary em { font-style: normal; color: var(--danger); }
.peer-unread { flex: none; }

.peer-unread :deep(.el-badge__content) {
  position: static;
  transform: none;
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

.composer {
  margin-top: auto;
  flex: 0 0 auto;
  padding: 0 10px calc(8px + env(safe-area-inset-bottom));
  background: var(--panel);
  border-top: 1px solid var(--border);
}
.composer__actions { align-items: flex-end; gap: 6px; }
.composer__actions :deep(.el-button) {
  flex: none;
  width: 44px;
  height: 44px;
  margin: 0;
  font-size: 20px;
}
.composer__actions :deep(.el-textarea__inner) {
  padding: 10px 12px;
  font-size: 16px;
  line-height: 24px;
  border-radius: 18px;
  background: #f1f4f8;
  box-shadow: none;
}
.composer__actions :deep(.el-textarea__inner:focus) { box-shadow: 0 0 0 1px var(--el-color-primary-light-5); }
.composer__tools {
  display: flex;
  align-items: center;
  gap: 4px;
}
.composer__tools :deep(.el-button) {
  margin: 0;
  color: var(--primary);
  height: 42px;
  padding: 0 8px;
  gap: 5px;
}
.composer__tools :deep(.el-button.is-disabled) { color: var(--soft); }
.composer__tools :deep(.el-icon) { margin-right: 5px; }

.composer__files {
  max-height: clamp(44px, 20dvh, 132px);
  overflow-y: auto;
  overscroll-behavior: contain;
  border-bottom: 1px solid var(--border);
}

.composer__file-preview {
  display: flex;
  align-items: center;
  gap: 8px;
  padding-left: 8px;
  font-size: 13px;
}

.composer__file-preview :deep(.el-button) {
  flex: 0 0 44px;
  width: 44px;
  height: 44px;
  margin: 0;
  font-size: 16px;
}

.composer__file-index {
  color: var(--primary);
  font-variant-numeric: tabular-nums;
}

.composer__file-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.composer__file-input {
  display: none;
}

.composer__validation { color: var(--el-color-danger); font-size: 13px; }
.composer__count { margin-left: auto; color: var(--muted); font-size: 12px; }
</style>
