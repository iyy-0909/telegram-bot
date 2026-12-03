<template>
  <section
    class="account-inbox page"
    :class="{ 'account-inbox--conversation': activePeer }"
    aria-label="Telegram 账号私信"
  >
    <template v-if="!activePeer">
      <div class="inbox-toolbar">
        <div>
          <div class="section-title">账号私信</div>
          <div class="section-subtitle">只显示当前账号收到的私聊，不包含群组和频道</div>
        </div>
        <request-button circle plain aria-label="刷新私信" title="刷新私信" :loading="loading.chats" @click="loadChats">
          <el-icon><Refresh /></el-icon>
        </request-button>
      </div>

      <div class="account-switcher data-card">
        <div class="account-switcher__label">当前 Telegram 账号</div>
        <el-select
          v-model="selectedAccountId"
          class="account-switcher__select"
          placeholder="选择账号"
          :disabled="loading.accounts || !enabledAccounts.length"
          @change="handleAccountChange"
        >
          <el-option
            v-for="account in enabledAccounts"
            :key="account.id"
            :label="accountLabel(account)"
            :value="account.id"
          />
        </el-select>
        <div v-if="selectedAccount" class="account-switcher__hint">
          {{ selectedAccount.username ? `@${selectedAccount.username}` : selectedAccount.phone_masked || '已登录账号' }}
          <StatusPill
            :status="selectedAccount.enabled ? 'enabled' : 'disabled'"
            :label="selectedAccount.enabled ? '已启用' : '已停用'"
          />
        </div>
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
      <div class="conversation-toolbar">
        <request-button circle plain aria-label="返回私信列表" title="返回私信列表" @click="closePeer">
          <el-icon><ArrowLeft /></el-icon>
        </request-button>
        <div class="conversation-toolbar__title">
          <strong>{{ activePeer.display_name || activePeer.username || activePeer.telegram_user_id }}</strong>
          <span>{{ activePeer.username ? `@${activePeer.username}` : activePeer.telegram_user_id }}</span>
        </div>
        <request-button circle plain aria-label="刷新对话" title="刷新对话" :loading="loading.messages" @click="loadMessages">
          <el-icon><Refresh /></el-icon>
        </request-button>
      </div>

      <el-alert v-if="error" type="error" show-icon :closable="false" :title="error" class="inbox-alert" />
      <div v-if="loading.messages" class="inbox-state" role="status">
        <el-icon class="is-loading"><Loading /></el-icon>
        <span>正在读取对话…</span>
      </div>
      <EmptyState v-else-if="!messages.length" title="暂无消息记录" text="发送第一条回复后，对话会显示在这里。" />
      <div v-else ref="messageListRef" class="message-list" aria-label="私信消息记录">
        <article
          v-for="message in messages"
          :key="message.id"
          class="message-bubble"
          :class="message.direction === 'outgoing' ? 'message-bubble--outgoing' : 'message-bubble--incoming'"
        >
          <div class="message-bubble__text">{{ message.text || '媒体消息' }}</div>
          <time>{{ formatMessageTime(message.sent_at) }}</time>
        </article>
      </div>

      <form class="composer" @submit.prevent="sendMessage">
        <el-input
          v-model="composer"
          type="textarea"
          :rows="2"
          resize="none"
          maxlength="4000"
          placeholder="输入回复内容…"
          aria-label="回复内容"
          :disabled="loading.send || loading.ai"
          @keydown.ctrl.enter.prevent="sendMessage"
          @keydown.meta.enter.prevent="sendMessage"
        />
        <div class="composer__actions">
          <request-button plain :loading="loading.ai" :disabled="loading.send" @click="generateAiReply">
            <el-icon><MagicStick /></el-icon>
            AI 拟回复
          </request-button>
          <request-button
            type="primary"
            native
            :loading="loading.send"
            :disabled="!composer.trim() || loading.ai"
            aria-label="发送回复"
            title="发送回复"
            @click="sendMessage"
          >
            <el-icon><Promotion /></el-icon>
            发送
          </request-button>
        </div>
        <div class="composer__meta">
          <div class="composer__hint">Ctrl / ⌘ + Enter 发送 · AI 仅生成草稿</div>
          <span class="composer__count">{{ composer.length }}/4000</span>
        </div>
      </form>
    </template>
  </section>
</template>

<script setup>
import { computed, nextTick, ref, watch } from "vue"
import { ElMessage } from "element-plus"
import { ArrowLeft, ArrowRight, Loading, MagicStick, Promotion, Refresh } from "@element-plus/icons-vue"
import EmptyState from "./EmptyState.vue"
import StatusPill from "./StatusPill.vue"
import {
  generateAccountPrivateAiReply,
  getAccountPrivateChats,
  getAccountPrivateMessages,
  sendAccountPrivateMessage,
} from "../api"
import { getErrorMessage } from "../api/client"

const props = defineProps({
  accounts: { type: Array, default: () => [] },
})
const emit = defineEmits(["conversation-change"])

const enabledAccounts = computed(() => props.accounts.filter((account) => account.enabled))
const selectedAccountId = ref(null)
const selectedAccount = computed(() => enabledAccounts.value.find((item) => Number(item.id) === Number(selectedAccountId.value)) || null)
const peers = ref([])
const activePeer = ref(null)
const messages = ref([])
const composer = ref("")
const error = ref("")
const messageListRef = ref(null)
const loading = ref({ accounts: false, chats: false, messages: false, send: false, ai: false })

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

async function loadChats() {
  error.value = ""
  if (!selectedAccountId.value) {
    peers.value = []
    return
  }
  loading.value.chats = true
  try {
    const response = await getAccountPrivateChats(selectedAccountId.value)
    peers.value = Array.isArray(response.data?.items) ? response.data.items : []
  } catch (requestError) {
    error.value = getErrorMessage(requestError, "私信列表加载失败，请重试")
  } finally {
    loading.value.chats = false
  }
}

async function handleAccountChange() {
  emit("conversation-change", null)
  activePeer.value = null
  messages.value = []
  await loadChats()
}

async function openPeer(peer) {
  activePeer.value = peer
  emit("conversation-change", peer)
  messages.value = []
  error.value = ""
  await loadMessages()
}

function closePeer() {
  emit("conversation-change", null)
  activePeer.value = null
  messages.value = []
  composer.value = ""
  loadChats()
}

async function loadMessages() {
  if (!selectedAccountId.value || !activePeer.value) return
  loading.value.messages = true
  error.value = ""
  try {
    const response = await getAccountPrivateMessages(selectedAccountId.value, activePeer.value.id)
    messages.value = Array.isArray(response.data?.messages) ? response.data.messages : []
    if (response.data?.peer) {
      activePeer.value = response.data.peer
      emit("conversation-change", response.data.peer)
    }
    await nextTick()
    if (messageListRef.value) messageListRef.value.scrollTop = messageListRef.value.scrollHeight
  } catch (requestError) {
    error.value = getErrorMessage(requestError, "对话加载失败，请重试")
  } finally {
    loading.value.messages = false
  }
}

async function sendMessage() {
  const text = composer.value.trim()
  if (!text || !selectedAccountId.value || !activePeer.value) return
  loading.value.send = true
  error.value = ""
  try {
    const response = await sendAccountPrivateMessage(selectedAccountId.value, activePeer.value.id, text)
    if (response.data?.message) messages.value.push(response.data.message)
    composer.value = ""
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
  loading.value.ai = true
  error.value = ""
  try {
    const response = await generateAccountPrivateAiReply(selectedAccountId.value, activePeer.value.id)
    composer.value = response.data?.draft || ""
    if (composer.value) ElMessage.success("AI 回复草稿已生成，请确认后发送")
  } catch (requestError) {
    error.value = getErrorMessage(requestError, "AI 回复生成失败，请检查 AI 设置")
  } finally {
    loading.value.ai = false
  }
}

defineExpose({ loadChats, loadMessages, closePeer })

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
.account-inbox {
  padding-bottom: 14px;
}

.account-inbox--conversation {
  display: flex;
  min-height: calc(100vh - 56px - env(safe-area-inset-top));
  flex-direction: column;
  padding: 0;
}

.inbox-toolbar,
.conversation-toolbar,
.peer-line,
.composer__actions {
  display: flex;
  align-items: center;
}

.inbox-toolbar {
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}

.account-switcher {
  display: grid;
  gap: 8px;
  margin-bottom: 12px;
}

.account-switcher__label {
  color: var(--muted);
  font-size: 12px;
}

.account-switcher__select {
  width: 100%;
}

.account-switcher__hint {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  color: var(--muted);
  font-size: 12px;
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

.conversation-toolbar {
  display: none;
  position: sticky;
  top: calc(-14px - env(safe-area-inset-top));
  z-index: 3;
  gap: 8px;
  margin: -14px -14px 12px;
  padding: 10px 14px;
  background: rgba(255, 255, 255, 0.96);
  border-bottom: 1px solid var(--border);
  backdrop-filter: blur(12px);
}

.conversation-toolbar__title {
  min-width: 0;
  flex: 1;
}

.conversation-toolbar__title strong,
.conversation-toolbar__title span {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.conversation-toolbar__title span {
  margin-top: 2px;
  color: var(--muted);
  font-size: 12px;
}

.message-list {
  display: grid;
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
}

.message-bubble {
  max-width: 84%;
  padding: 9px 11px;
  border-radius: 12px;
  background: #ffffff;
  border: 1px solid var(--border);
}

.message-bubble--incoming {
  justify-self: start;
  border-top-left-radius: 4px;
}

.message-bubble--outgoing {
  justify-self: end;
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

.composer {
  position: sticky;
  flex: 0 0 auto;
  bottom: 0;
  z-index: 2;
  margin: 0;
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
