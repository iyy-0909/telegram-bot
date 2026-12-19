<template>
  <el-card class="accounts">
    <template #header>
      <div class="card-header">
        <span>账号管理</span>

        <div class="header-actions">
          <request-button type="primary" @click="emit('login')">
            登录账号
          </request-button>
        </div>
      </div>
    </template>

    <TableSearch v-model="keyword" label="搜索采集账号" placeholder="搜索账号名称 / 用户名 / 手机号 / ID / 备注" :count="filteredAccounts.length" :total="accounts.length" />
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
        <AccountActions :row="row" :action="emit" :phrases-loading="phraseAccountId === row.id && !!phraseDrawer?.busy" @phrases="phraseAccountId = row.id" />
      </article>
    </div>
    <el-table v-else
      :data="filteredAccounts"
      v-loading="loading"
      border
      height="492"
      :empty-text="emptyText"
    >
      <el-table-column prop="id" label="ID" width="54" show-overflow-tooltip />
      <el-table-column prop="name" label="账号名称" min-width="94" show-overflow-tooltip />

      <el-table-column label="用户名" min-width="118">
        <template #default="{ row }">
          <CopyText
            v-if="row.username"
            :value="formatUsername(row.username)"
            :text="formatAccountUsername(row)"
            tone="primary"
          />
          <span v-else>-</span>
        </template>
      </el-table-column>

      <el-table-column prop="phone_masked" label="手机号" min-width="100" show-overflow-tooltip>
        <template #default="{ row }">{{ row.phone_masked || (row.has_phone ? "已配置" : "-") }}</template>
      </el-table-column>
      <el-table-column label="Session" width="86">
        <template #default="{ row }">
          <el-tag v-if="row.has_session_path" type="info" size="small">已配置</el-tag>
          <span v-else>-</span>
        </template>
      </el-table-column>

      <el-table-column label="默认账号" width="94" align="center">
        <template #default="{ row }">
          <el-tag v-if="row.is_default" type="success" size="small">全局默认</el-tag>
          <request-button
            v-else
            link
            type="primary"
            :disabled="!row.enabled"
            :loading="defaultSettingId === row.id"
            @click="emit('set-default', row)"
          >
            设为默认
          </request-button>
        </template>
      </el-table-column>

      <el-table-column label="启用" width="76">
        <template #default="{ row }">
          <StatusTag :status="row.enabled ? 'enabled' : 'disabled'" />
        </template>
      </el-table-column>

      <el-table-column label="自动回复" min-width="96">
        <template #default="{ row }">
          <div class="reply-tags">
            <el-tag v-if="row.greeting_enabled" type="success" size="small">问候 {{ row.greeting_messages?.length || 1 }} 条</el-tag>
            <el-tag v-if="row.away_enabled" type="warning" size="small">离线</el-tag>
            <span v-if="!row.greeting_enabled && !row.away_enabled">未开启</span>
          </div>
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
import { useRequestEmit } from '../../../frontend-shared/requestActions.mjs'

import ReplyPhraseDrawer from "../../../frontend-shared/ReplyPhraseDrawer.vue"
import { getInboxPreferences, saveInboxPreferences, uploadPhraseMedia } from "../api/accounts"
import AccountActions from "./AccountActions.vue"
import CopyText from "./CopyText.vue"
import StatusTag from "./StatusTag.vue"
import { computed, ref, onUnmounted } from "vue"
import { searchRows } from "../utils/search"

const props = defineProps({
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
const phraseDrawer = ref(null)
const phraseAccountId = ref(null)
const phraseAccount = computed(() => props.accounts.find(row => row.id === phraseAccountId.value))
const phraseApi = { getInboxPreferences, saveInboxPreferences, uploadPhraseMedia }
const filteredAccounts = computed(() => searchRows(props.accounts, keyword.value, "accounts", row => [row.is_default ? '全局默认' : '']))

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

function formatAccountUsername(row) {
  return `${formatUsername(row.username)} (#${row.id})`
}
</script>

<style scoped>
.reply-tags {
  display: flex;
  gap: 6px;
  align-items: center;
  flex-wrap: wrap;
  color: var(--el-text-color-secondary);
}
</style>

<style scoped>
.card-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.header-actions {
  display: flex;
  gap: 8px;
}

.account-heading { display: flex; gap: 6px; align-items: center; justify-content: space-between; }
.account-heading > :last-child { flex-shrink: 0; }
.account-heading strong, .compact-list article { overflow-wrap: anywhere; }
.meta { color: var(--text-muted); font-size: 13px; }
.compact-list { min-height: 150px; }
.compact-list article { display: flex; flex-direction: column; min-width: 0; border-top: 1px solid var(--el-border-color-light); padding-block: 12px; }
.compact-list .account-heading { min-height: 40px; }
.compact-list .account-heading > :first-child { min-width: 0; }
.compact-list .account-heading .el-button { min-height: 40px; }
.compact-list .meta { margin-block: 4px; }
.compact-list article > :last-child { margin-top: auto; }
@media (min-width: 768px) {
  .compact-list { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); column-gap: 24px; }
  .compact-list .el-empty { grid-column: 1 / -1; }
}
@media (max-width: 600px) {
  .accounts { --el-card-padding: 12px; }
}

@media (max-width: 900px) {
  .card-header,
  .header-actions {
    align-items: stretch;
    flex-direction: column;
    width: 100%;
  }
}

</style>
