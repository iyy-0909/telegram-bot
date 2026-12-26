<template>
  <div class="desk-page">
    <header class="desk-heading">
      <h1>Bot 管理</h1>
      <request-button type="primary" :icon="Plus" @click="emit('add')">新增 Bot</request-button>
    </header>
    <AssetList kind="bots" label="Bot" :rows="bots" :loading="loading"
      placeholder="搜索名称、用户名、ID 或备注" empty-text="暂无 Bot，请点击“新增 Bot”添加分发机器人。">
      <template #summary>共 {{ bots.length }} 个分发 Bot，已启用 {{ enabledCount }} 个</template>
      <template #default="{ visibleRows, compact, page }">
        <el-table :key="page" :data="visibleRows" v-loading="loading" class="desk-table" row-key="id"
          :show-header="!compact" max-height="clamp(360px, 100dvh - 306px, 740px)" aria-label="分发 Bot 列表">
          <el-table-column label="分发 Bot" min-width="220">
            <template #default="{ row }">
              <AssetIdentity :row="row" :username="botUsername(row)" fallback="测试或保存 Token 后生成用户名" />
            </template>
          </el-table-column>
          <el-table-column label="状态" class-name="record-state" width="96">
            <template #default="{ row }">
              <StatusTag :status="row.enabled ? 'enabled' : 'disabled'" />
            </template>
          </el-table-column>
          <el-table-column label="Token" width="110">
            <template #default="{ row }">
              <span v-if="compact" class="record-label">Token</span>{{ row.has_token || row.token ? '已配置' : '未配置' }}
            </template>
          </el-table-column>
          <el-table-column prop="remark" label="备注" min-width="140" :show-overflow-tooltip="!compact">
            <template #default="{ row }">
              <span v-if="compact" class="record-label">备注</span>{{ row.remark || '—' }}
            </template>
          </el-table-column>
          <el-table-column label="最后错误" min-width="175">
            <template #default="{ row }">
              <span v-if="compact" class="record-label">最后错误</span>
              <ErrorText :message="row.last_error" />
            </template>
          </el-table-column>
          <el-table-column label="操作" class-name="record-actions" width="148" align="center">
            <template #default="{ row }">
              <request-button link type="primary" aria-label="编辑 Bot" @click="emit('edit', row)">编辑</request-button>
              <request-button link type="primary" aria-label="测试 Bot" @click="emit('test', row)">测试</request-button>
              <AssetMore :label="row.name || 'Bot #' + row.id" subject=" Bot" :enabled="row.enabled"
                :disable-notice="'确定停用“' + (row.name || 'Bot #' + row.id) + '”？这可能影响关联频道的分发。'"
                :toggle="() => emit('toggle', row, !row.enabled)" :remove="() => emit('delete', row.id)" />
            </template>
          </el-table-column>
        </el-table>
      </template>
    </AssetList>
  </div>
</template>

<script setup>
import { computed } from "vue"
import { Plus } from "@element-plus/icons-vue"
import { useRequestEmit } from "../../../frontend-shared/requestActions.mjs"
import AssetIdentity from "./AssetIdentity.vue"
import AssetList from "./AssetList.vue"
import AssetMore from "./AssetMore.vue"
import ErrorText from "./ErrorText.vue"
import StatusTag from "./StatusTag.vue"

const props = defineProps({
  requestActions: { type: Object, default: () => ({}) },
  bots: { type: Array, required: true },
  loading: Boolean,
})
const rawEmit = defineEmits(["add", "edit", "delete", "toggle", "test"])
const emit = useRequestEmit(rawEmit, props)
const enabledCount = computed(() => props.bots.filter(bot => bot.enabled).length)

function botUsername(bot) {
  const username = String(bot?.username || "").trim()
  if (username) return username.startsWith("@") ? username : `@${username}`
  const match = String(bot?.bot_link || "").trim().match(/t\.me\/([^/?#]+)/i)
  return match ? `@${match[1]}` : ""
}
</script>
