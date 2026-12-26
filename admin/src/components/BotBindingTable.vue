<template>
  <section class="desk-page">
    <header class="desk-heading">
      <h2>目标频道绑定</h2>
      <request-button :icon="Plus" @click="emit('add')">新增绑定</request-button>
    </header>
    <AssetList kind="bindings" label="频道绑定" :rows="bindings" :loading="loading" :bots="bots"
      placeholder="搜索频道、Bot 名称、ID 或备注" empty-text="暂无绑定，请点击“新增绑定”选择频道使用的分发 Bot。">
      <template #default="{ visibleRows, compact, page }">
        <el-table :key="page" :data="visibleRows" v-loading="loading" class="desk-table" row-key="id"
          :show-header="!compact" max-height="clamp(360px, 100dvh - 306px, 740px)" aria-label="目标频道绑定列表">
          <el-table-column label="目标频道" min-width="200">
            <template #default="{ row }">
              <strong class="record-line" :title="row.target_channel">{{ row.target_channel || '—' }}</strong>
              <span class="record-meta">绑定 #{{ row.id }}</span>
            </template>
          </el-table-column>
          <el-table-column label="分发 Bot" min-width="180" :show-overflow-tooltip="!compact">
            <template #default="{ row }">
              <span v-if="compact" class="record-label">分发 Bot</span>{{ getBotName(row.bot_id) }}
            </template>
          </el-table-column>
          <el-table-column label="状态" width="125" class-name="record-state">
            <template #default="{ row }">
              <request-switch :model-value="row.enabled" :aria-label="'启用绑定 · ' + row.target_channel"
                @change="value => toggle(row, value)" />
              <span class="record-meta">{{ row.enabled ? '正常' : '已禁用' }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="remark" label="备注" min-width="160" :show-overflow-tooltip="!compact">
            <template #default="{ row }">
              <span v-if="compact" class="record-label">备注</span>{{ row.remark || '—' }}
            </template>
          </el-table-column>
          <el-table-column label="操作" width="130" align="center" class-name="record-actions">
            <template #default="{ row }">
              <request-button link type="primary" @click="emit('edit', row)">编辑</request-button>
              <request-button link type="danger" @click="emit('delete', row.id)">删除</request-button>
            </template>
          </el-table-column>
        </el-table>
      </template>
    </AssetList>
  </section>
</template>

<script setup>
import { Plus } from "@element-plus/icons-vue"
import { ElMessageBox } from "element-plus"
import { useRequestEmit } from "../../../frontend-shared/requestActions.mjs"
import AssetList from "./AssetList.vue"

const props = defineProps({
  requestActions: { type: Object, default: () => ({}) },
  bindings: { type: Array, required: true },
  bots: { type: Array, default: () => [] },
  loading: Boolean,
})
const rawEmit = defineEmits(["add", "edit", "delete", "toggle"])
const emit = useRequestEmit(rawEmit, props)

function getBotName(botId) {
  const bot = props.bots.find(item => item.id === botId)
  return bot ? `${bot.name} (#${bot.id})` : `Bot #${botId}`
}

async function toggle(row, value) {
  if (!value) {
    await ElMessageBox.confirm(`确定停用“${row.target_channel}”与 ${getBotName(row.bot_id)} 的绑定？`, "停用绑定", {
      type: "warning", confirmButtonText: "停用", cancelButtonText: "取消",
    })
  }
  return emit("toggle", row, value)
}
</script>

<style scoped>
h2 { margin: 0; font-size: 18px; color: var(--el-text-color-primary); }
.el-switch { margin-right: 6px; }
</style>
