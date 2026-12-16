<template>
  <NotificationPanel :api="notifications">
    <template #table="{ filteredRows, emptyText, pending, edit, test }">
      <el-table :data="filteredRows" :empty-text="emptyText" border max-height="560" row-key="account_id">
        <el-table-column label="Telegram 账号" min-width="170" show-overflow-tooltip>
          <template #default="{ row }">
            <strong>{{ row.account_name }}</strong>
            <div class="account-meta">{{ row.username }} · #{{ row.account_id }}</div>
          </template>
        </el-table-column>
        <el-table-column label="账号状态" width="90" align="center">
          <template #default="{ row }">
            <StatusTag :status="row.account_enabled ? 'enabled' : 'disabled'" />
          </template>
        </el-table-column>
        <el-table-column label="推送渠道" width="104">
          <template #default="{ row }">
            {{ row.channel }}
            <div class="account-meta">{{ row.templateLabel }}</div>
          </template>
        </el-table-column>
        <el-table-column label="接收设备 / 主题" min-width="165" show-overflow-tooltip>
          <template #default="{ row }">
            <span>{{ row.destination }}</span>
            <el-tag v-if="row.provider === 'bark' && row.bark_encrypted" type="success" size="small">加密</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="通知" width="86" align="center">
          <template #default="{ row }">
            <el-tag :type="row.active ? 'success' : 'info'" size="small">{{ row.state }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="最近测试" min-width="162">
          <template #default="{ row }">
            <el-tooltip :disabled="!row.last_test_message" :content="row.last_test_message" placement="top">
              <span :class="{ failure: row.last_test_status === 'error' }">{{ row.testLabel }}</span>
            </el-tooltip>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="166" fixed="right" align="center">
          <template #default="{ row }">
            <request-button link type="primary" :icon="Setting" :disabled="pending.busy" @click="edit(row)">配置</request-button>
            <request-button link type="primary" :icon="Promotion" :loading="pending.testing === row.account_id"
              :disabled="pending.busy || !row.canTest" @click="test(row)">测试</request-button>
          </template>
        </el-table-column>
      </el-table>
    </template>
  </NotificationPanel>
</template>

<script setup>
import { Promotion, Setting } from "@element-plus/icons-vue"
import NotificationPanel from "../../../frontend-shared/NotificationPanel.vue"
import { notifications } from "../api/notifications"
import StatusTag from "./StatusTag.vue"
</script>

<style scoped>
.account-meta { color: var(--text-muted); font-size: 12px; }
.failure { color: var(--el-color-danger); }
.el-tag { margin-left: 4px; }
</style>
