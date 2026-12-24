<template>
  <el-card shadow="never" class="accounts">
    <template #header>
      <div class="account-heading">
        <strong>账号管理</strong>
        <request-button type="primary" @click="emit('login')">登录账号</request-button>
      </div>
    </template>

    <TableSearch v-model="keyword" label="搜索采集账号"
      :placeholder="canNotify ? '搜索账号、手机号、备注、渠道或主题' : '搜索账号、用户名、手机号或备注'"
      :count="filteredAccounts.length" :total="accounts.length" />
    <NotificationPanel v-if="canNotify && accounts.length" ref="panel" :api="notifications"
      :accounts="accounts" :accounts-loading="loading" />

    <div v-if="compact" v-loading="loading" class="compact-list">
      <el-empty v-if="!loading && !filteredAccounts.length" :description="emptyText" :image-size="72" />
      <article v-for="row in filteredAccounts" :key="row.id">
        <div class="account-heading">
          <strong>{{ row.name }} · #{{ row.id }}</strong>
          <StatusTag :status="row.enabled ? 'enabled' : 'disabled'" />
        </div>
        <div class="account-heading">
          <CopyText v-if="row.username" :value="formatUsername(row.username)" tone="primary" />
          <span v-else>无用户名</span>
          <el-tag v-if="row.is_default" type="success" size="small">全局默认</el-tag>
          <request-button v-else link type="primary" :disabled="!row.enabled" :loading="defaultSettingId === row.id"
            @click="emit('set-default', row)">设为默认</request-button>
        </div>
        <div class="meta">{{ phone(row) }} · Session {{ row.has_session_path ? '已配置' : '未配置' }}</div>
        <div class="meta">自动回复 · {{ replies(row) }}</div>
        <div v-if="row.remark" class="meta">{{ row.remark }}</div>
        <div v-if="canNotify" class="account-notification">
          <strong>消息通知</strong>
          <NotificationSettings :row="panel?.byId.get(row.id)" :panel="panel" compact />
        </div>
        <AccountActions :row="row" :action="emit" :phrases-loading="phraseAccountId === row.id && !!phraseDrawer?.busy" @phrases="phraseAccountId = row.id" />
      </article>
    </div>
    <el-table v-else :data="filteredAccounts" v-loading="loading" row-key="id" border height="560" :empty-text="emptyText">
      <el-table-column label="Telegram 账号" min-width="150">
        <template #default="{ row }">
          <div class="account-name" :title="row.name"><strong>{{ row.name }}</strong> · #{{ row.id }}</div>
          <CopyText v-if="row.username" :value="formatUsername(row.username)" tone="primary" />
          <span v-else class="meta">无用户名</span>
        </template>
      </el-table-column>
      <el-table-column label="手机号 / Session" width="134">
        <template #default="{ row }">
          <div>{{ phone(row) }}</div>
          <div class="meta">Session {{ row.has_session_path ? '已配置' : '未配置' }}</div>
        </template>
      </el-table-column>
      <el-table-column label="账号状态" width="94" align="center">
        <template #default="{ row }">
          <div><StatusTag :status="row.enabled ? 'enabled' : 'disabled'" /></div>
          <el-tag v-if="row.is_default" type="success" size="small">全局默认</el-tag>
          <request-button v-else link type="primary" :disabled="!row.enabled" :loading="defaultSettingId === row.id"
            @click="emit('set-default', row)">设为默认</request-button>
        </template>
      </el-table-column>
      <el-table-column label="自动回复" min-width="114">
        <template #default="{ row }">
          <div class="reply-tags">
            <el-tag v-if="row.greeting_enabled" type="success" size="small">问候 {{ row.greeting_messages?.length || 1 }} 条</el-tag>
            <el-tag v-if="row.away_enabled" type="warning" size="small">离线</el-tag>
            <span v-if="!row.greeting_enabled && !row.away_enabled">未开启</span>
          </div>
        </template>
      </el-table-column>
      <el-table-column v-if="canNotify" label="消息通知" width="224">
        <template #default="{ row }">
          <NotificationSettings :row="panel?.byId.get(row.id)" :panel="panel" />
        </template>
      </el-table-column>
      <el-table-column prop="remark" label="备注" min-width="64" show-overflow-tooltip />
      <el-table-column label="账号操作" width="264">
        <template #default="{ row }">
          <AccountActions :row="row" :action="emit" :phrases-loading="phraseAccountId === row.id && !!phraseDrawer?.busy" @phrases="phraseAccountId = row.id" />
        </template>
      </el-table-column>
    </el-table>
    <ReplyPhraseDrawer ref="phraseDrawer" v-if="phraseAccount" :key="phraseAccount.id" :account-id="phraseAccount.id"
      :account-label="(phraseAccount.name || formatUsername(phraseAccount.username)) + ' · #' + phraseAccount.id"
      :api="phraseApi" @closed="phraseAccountId = null" />
  </el-card>
</template>

<script setup>
import { useRequestEmit } from "../../../frontend-shared/requestActions.mjs"
import { searchAccounts } from "../../../frontend-shared/accountNotifications.mjs"
import NotificationPanel from "../../../frontend-shared/NotificationPanel.vue"
import ReplyPhraseDrawer from "../../../frontend-shared/ReplyPhraseDrawer.vue"
import { getInboxPreferences, saveInboxPreferences, uploadPhraseMedia } from "../api/accounts"
import { notifications } from "../api/notifications"
import NotificationSettings from "./NotificationSettings.vue"
import AccountActions from "./AccountActions.vue"
import CopyText from "./CopyText.vue"
import StatusTag from "./StatusTag.vue"
import { computed, ref, onUnmounted } from "vue"

const props = defineProps({
  canNotify: Boolean,
  requestActions: { type: Object, default: () => ({}) },
  accounts: {
    type: Array,
    default: () => [],
  },
  loading: {
    type: Boolean,
    default: false,
  },
  defaultSettingId: {
    type: Number,
    default: null,
  },
})

const rawEmit = defineEmits([
  "login",
  "relogin",
  "edit",
  "delete",
  "toggle",
  "set-default",
])
const emit = useRequestEmit(rawEmit, props)
const keyword = ref("")
const panel = ref(null)
const phraseDrawer = ref(null)
const phraseAccountId = ref(null)
const phraseAccount = computed(() => props.accounts.find(row => row.id === phraseAccountId.value))
const phraseApi = { getInboxPreferences, saveInboxPreferences, uploadPhraseMedia }
const filteredAccounts = computed(() => searchAccounts(props.accounts, keyword.value, props.canNotify ? panel.value?.byId : null))
const emptyText = computed(() => keyword.value.trim()
  ? "没有匹配的账号，请调整或清空搜索。"
  : "暂无采集账号，请点击“登录账号”完成 Telegram 授权。")
const media = window.matchMedia("(max-width: 1350px)")
const compact = ref(media.matches)
const updateLayout = () => { compact.value = media.matches }
media.addEventListener("change", updateLayout)
onUnmounted(() => media.removeEventListener("change", updateLayout))

function phone(row) {
  return row.phone_masked || (row.has_phone ? "手机号已配置" : "无手机号")
}

function replies(row) {
  return [row.greeting_enabled && `问候 ${row.greeting_messages?.length || 1} 条`, row.away_enabled && "离线"]
    .filter(Boolean).join("、") || "未开启"
}

function formatUsername(username) {
  const value = String(username || "").trim()

  if (!value) {
    return "-"
  }

  return value.startsWith("@") ? value : `@${value}`
}
</script>

<style scoped>
.account-heading, .reply-tags {
  display: flex;
  gap: 6px;
  align-items: center;
}
.account-heading { justify-content: space-between; }
.reply-tags { flex-wrap: wrap; }
.account-heading > :last-child { flex-shrink: 0; }
.account-heading strong, .compact-list article { overflow-wrap: anywhere; }
.account-name { overflow: hidden; text-overflow: ellipsis; }
.meta, .reply-tags { color: var(--text-muted); }
.meta { font-size: 13px; }
.compact-list { min-height: 150px; }
.compact-list article { display: flex; flex-direction: column; min-width: 0; border-top: 1px solid var(--el-border-color-light); padding-block: 12px; }
.compact-list .account-heading { min-height: 40px; }
.compact-list .account-heading > :first-child { min-width: 0; }
.compact-list .account-heading .el-button { min-height: 40px; }
.compact-list .meta { margin-block: 4px; }
.compact-list article > :last-child { margin-top: auto; }
.account-notification { border-block: 1px solid var(--el-border-color-lighter); margin-top: 10px; padding-block: 8px; }
@media (min-width: 768px) {
  .compact-list { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); column-gap: 24px; }
  .compact-list .el-empty { grid-column: 1 / -1; }
}
@media (max-width: 600px) {
  .accounts { --el-card-padding: 12px; }
}
</style>
