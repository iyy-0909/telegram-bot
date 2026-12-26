<template>
  <div class="desk-page">
    <header class="desk-heading">
      <h1>账号管理</h1>
      <request-button type="primary" :icon="Plus" @click="emit('login')">登录账号</request-button>
    </header>
    <AssetList kind="accounts" label="采集账号" :rows="accounts" :loading="loading"
      :notifications="canNotify ? panel?.byId : undefined"
      :placeholder="canNotify ? '搜索账号、手机号、备注、渠道或主题' : '搜索账号、用户名、手机号或备注'"
      empty-text="暂无采集账号，请点击“登录账号”完成 Telegram 授权。">
      <template v-if="canNotify && accounts.length" #summary>
        <NotificationPanel ref="panel" :api="notifications" :accounts="accounts" :accounts-loading="loading" />
      </template>
      <template #default="{ visibleRows, compact, page }">
        <el-table :key="page" class="desk-table accounts-table" :data="visibleRows" v-loading="loading"
          row-key="id" :show-header="!compact" max-height="clamp(360px, 100dvh - 306px, 740px)" aria-label="采集账号列表">
          <el-table-column label="Telegram 账号" min-width="182">
            <template #default="{ row }">
              <AssetIdentity :row="row" :username="formatUsername(row.username)" />
            </template>
          </el-table-column>
          <el-table-column label="手机号 / Session" width="144">
            <template #default="{ row }">
              <span class="record-line" :title="phone(row)">{{ phone(row) }}</span>
              <span class="record-meta">Session {{ row.has_session_path ? '已配置' : '未配置' }}</span>
            </template>
          </el-table-column>
          <el-table-column label="账号状态" class-name="record-state" width="100" align="center">
            <template #default="{ row }">
              <div><StatusTag :status="row.enabled ? 'enabled' : 'disabled'" /></div>
              <el-tag v-if="row.is_default" type="success" size="small">全局默认</el-tag>
              <request-button v-else link type="primary" :disabled="!row.enabled" :loading="defaultSettingId === row.id"
                @click="emit('set-default', row)">设为默认</request-button>
            </template>
          </el-table-column>
          <el-table-column label="自动回复" min-width="102">
            <template #default="{ row }">
              <div class="reply-tags">
                <span v-if="compact" class="record-label">自动回复</span>
                <el-tag v-if="row.greeting_enabled" type="success" size="small">问候 {{ row.greeting_messages?.length || 1 }} 条</el-tag>
                <el-tag v-if="row.away_enabled" type="warning" size="small">离线</el-tag>
                <span v-if="!row.greeting_enabled && !row.away_enabled" class="record-meta">未开启</span>
              </div>
            </template>
          </el-table-column>
          <el-table-column v-if="canNotify" label="消息通知" class-name="record-wide" width="226">
            <template #default="{ row }">
              <span v-if="compact" class="record-label">消息通知</span>
              <NotificationSettings :row="panel?.byId.get(row.id)" :panel="panel" :compact="compact" />
            </template>
          </el-table-column>
          <el-table-column prop="remark" label="备注" min-width="64" :show-overflow-tooltip="!compact">
            <template #default="{ row }">
              <span v-if="compact" class="record-label">备注</span>{{ row.remark || '—' }}
            </template>
          </el-table-column>
          <el-table-column label="操作" class-name="record-actions" align="center" width="236">
            <template #default="{ row }">
              <AccountActions :row="row" :action="emit" :phrases-loading="phraseAccountId === row.id && !!phraseDrawer?.busy"
                @phrases="phraseAccountId = row.id" />
            </template>
          </el-table-column>
        </el-table>
      </template>
    </AssetList>
    <ReplyPhraseDrawer ref="phraseDrawer" v-if="phraseAccount" :key="phraseAccount.id" :account-id="phraseAccount.id"
      :account-label="(phraseAccount.name || formatUsername(phraseAccount.username)) + ' · #' + phraseAccount.id"
      :api="phraseApi" @closed="phraseAccountId = null" />
  </div>
</template>

<script setup>
import { useRequestEmit } from "../../../frontend-shared/requestActions.mjs"
import { Plus } from "@element-plus/icons-vue"
import NotificationPanel from "../../../frontend-shared/NotificationPanel.vue"
import ReplyPhraseDrawer from "../../../frontend-shared/ReplyPhraseDrawer.vue"
import { getInboxPreferences, saveInboxPreferences, uploadPhraseMedia } from "../api/accounts"
import { notifications } from "../api/notifications"
import NotificationSettings from "./NotificationSettings.vue"
import AccountActions from "./AccountActions.vue"
import AssetIdentity from "./AssetIdentity.vue"
import AssetList from "./AssetList.vue"
import StatusTag from "./StatusTag.vue"
import { computed, ref } from "vue"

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
const panel = ref(null)
const phraseDrawer = ref(null)
const phraseAccountId = ref(null)
const phraseAccount = computed(() => props.accounts.find(row => row.id === phraseAccountId.value))
const phraseApi = { getInboxPreferences, saveInboxPreferences, uploadPhraseMedia }

function phone(row) {
  return row.phone_masked || (row.has_phone ? "手机号已配置" : "无手机号")
}

function formatUsername(username) {
  const value = String(username || "").trim()

  return !value || value.startsWith("@") ? value : `@${value}`
}
</script>

<style scoped>
.reply-tags { display: flex; align-items: center; flex-wrap: wrap; gap: 4px; }
.accounts-table :deep(.notification-meta) { color: var(--el-text-color-regular); }
:deep(.push-summary) { margin-bottom: 0; }
@media (max-width: 1320px) {
  .accounts-table :deep(.record-state .el-button), :deep(.push-summary .el-button) { min-height: 40px; }
}
</style>
