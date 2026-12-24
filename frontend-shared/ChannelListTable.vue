<template>
  <div class="channel-list-table" :aria-busy="loading">
    <p v-if="narrow && rows.length" class="scroll-hint">左右滑动表格查看更多信息</p>
    <el-table ref="table" v-loading="loading" :data="rows" row-key="id" :max-height="narrow ? 520 : 740"
      :aria-label="label" :empty-text="loading ? '正在加载频道…' : emptyText"
      scrollbar-always-on>
      <el-table-column label="频道名称 / 标识" fixed :min-width="narrow ? 128 : 146">
        <template #default="{ row }">
          <request-button v-if="openDetail" native class="channel-name detail-link"
            :aria-label="`查看${nameOf(row)}的详情`" :title="nameOf(row)" @click="openDetail(row)">
            {{ nameOf(row) }}
          </request-button>
          <strong v-else class="channel-name" :title="nameOf(row)">{{ nameOf(row) }}</strong>
          <CopyText v-if="row.username || row.chat_id" :value="row.username || row.chat_id" tone="primary" />
          <span v-else class="secondary">未设置频道标识</span>
        </template>
      </el-table-column>
      <el-table-column label="成员数 / 任务" width="118">
        <template #default="{ row }">
          <div class="count">{{ memberCountText(row) }}</div>
          <ChannelTaskLink :channel="row" :open="() => openTasks(row)" />
        </template>
      </el-table-column>
      <el-table-column label="状态 / 内容更新" width="122">
        <template #default="{ row }">
          <el-tag size="small" :type="statusTypes[row.status] || 'info'">{{ channelLabels[row.status] || channelLabels.unknown }}</el-tag>
          <span class="secondary" :class="{ stale: row.update_status === 'error' }"
            :title="row.last_content_at ? '上次更新 ' + formatTime(row.last_content_at) : '尚未获取内容时间，请使用可访问频道的在线用户号进行检测'">
            {{ activityLabels[row.update_status] || activityLabels.unknown }}
          </span>
        </template>
      </el-table-column>
      <el-table-column label="分组 / 创建人" min-width="120">
        <template #default="{ row }">
          <span class="line" :title="row.group_name">{{ row.group_name || '未分组' }}</span>
          <CopyText v-if="row.can_view_creator && row.creator_username" :value="row.creator_username" tone="primary" />
          <span v-else class="secondary">{{ row.can_view_creator ? '—' : '不可查看' }}</span>
        </template>
      </el-table-column>
      <el-table-column label="分发机器人" min-width="124">
        <template #default="{ row }">
          <CopyText v-if="botName(row)" :value="botName(row)" tone="primary" />
          <span v-else>—</span>
          <span v-if="row.bot_name && row.bot_name !== botName(row)" class="secondary line" :title="row.bot_name">{{ row.bot_name }}</span>
        </template>
      </el-table-column>
      <el-table-column label="收录状态" width="82">
        <template #default="{ row }">
          <el-tag size="small" :type="collectionType(row.collection_status)">{{ row.collection_status || '未收录' }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="收录机器人 ID / 提交账号" min-width="134">
        <template #header>收录机器人 ID<br />提交账号</template>
        <template #default="{ row }">
          <div v-for="record in row.collected_bots" :key="record.search_bot_id" class="collection-pair">
            <CopyText :value="record.username ? botIdentifier(record) : record.search_bot_id" :text="botIdentifier(record)" tone="primary" />
            <CopyText v-if="submitterIdentifier(record)" :value="submitterIdentifier(record)" tone="primary" />
            <span v-else class="secondary">{{ missingSubmitterLabel(record) }}</span>
          </div>
          <span v-if="!row.collected_bots?.length">—</span>
        </template>
      </el-table-column>
      <el-table-column prop="remark" label="备注" :min-width="narrow ? 190 : 94" :show-overflow-tooltip="!narrow">
        <template #default="{ row }">{{ row.remark || '—' }}</template>
      </el-table-column>
      <el-table-column v-if="openDetail" label="最近动态时间" width="176">
        <template #default="{ row }">{{ formatTime(row.last_content_at || row.updated_at || row.last_check_at) }}</template>
      </el-table-column>
      <el-table-column v-if="$slots.actions" label="操作" :fixed="narrow ? false : 'right'" :width="narrow ? 164 : 148" align="center">
        <template #default="{ row }"><slot name="actions" :row="row" /></template>
      </el-table-column>
    </el-table>
  </div>
</template>

<script setup>
import { ref, watch } from 'vue'
import { activityLabels, botIdentifier, channelLabels, memberCountText, missingSubmitterLabel, submitterIdentifier } from './channelCard.mjs'
import ChannelTaskLink from './ChannelTaskLink.vue'
import CopyText from './CopyText.vue'

const props = defineProps({
  rows: { type: Array, required: true },
  page: { type: Number, required: true },
  loading: Boolean,
  narrow: Boolean,
  label: { type: String, required: true },
  emptyText: String,
  openTasks: { type: Function, required: true },
  openDetail: Function,
  botName: { type: Function, required: true },
  collectionType: { type: Function, required: true },
  formatTime: { type: Function, required: true },
})
const table = ref(null)
const nameOf = row => row.title || row.username || `频道 #${row.id}`
const statusTypes = { enabled: 'success', error: 'danger', pending: 'warning' }
watch(() => props.page, () => table.value?.setScrollTop(0), { flush: 'post' })
</script>

<style scoped>
.channel-list-table { min-width: 0; width: 100%; }
.scroll-hint { margin: 6px 12px; color: var(--el-text-color-regular); font-size: 13px; }
.channel-list-table :deep(th.el-table__cell) { background: var(--el-fill-color-light); color: var(--el-text-color-regular); }
.channel-list-table :deep(.cell) { padding: 0 8px; }
.channel-name, .line { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.channel-name { color: var(--el-text-color-primary); font-weight: 600; }
.detail-link { border: 0; background: transparent; padding: 0; width: 100%; font-size: inherit; text-align: left; color: var(--el-color-primary-dark-2); cursor: pointer; min-height: 40px; }
.count { font-variant-numeric: tabular-nums; font-weight: 600; }
.secondary { display: block; color: var(--el-text-color-regular); font-size: 13px; }
.stale { color: var(--el-color-danger-dark-2); }
.channel-list-table :deep(.copy-text) { display: flex; padding: 0; border: 0; background: transparent; color: var(--el-color-primary-dark-2); border-radius: 2px; }
.channel-list-table :deep(.copy-text:hover), .detail-link:hover { text-decoration: underline; }
.collection-pair + .collection-pair { border-top: 1px solid var(--el-border-color-lighter); }
@media (max-width: 900px) {
  .channel-list-table :deep(.copy-text) { min-height: 40px; }
  .channel-list-table :deep(.copy-text span), .line, .channel-name {
    white-space: normal; overflow-wrap: anywhere; line-height: 1.4;
  }
}
</style>
