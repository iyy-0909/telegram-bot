<template>
  <div class="channel-list-table" :class="{ compact: narrow }" :aria-busy="loading">
    <el-skeleton v-if="loading && !rows.length" class="load-state" :rows="6" animated aria-label="正在加载频道" />
    <div v-else-if="error" class="message-state" role="alert">
      <el-alert type="error" :title="error" show-icon :closable="false" />
      <request-button @click="retry">重新加载</request-button>
    </div>
    <el-empty v-else-if="!rows.length" :image-size="68" :description="emptyText" />
    <el-table v-else ref="table" v-loading="loading" :data="rows" row-key="id"
      :max-height="narrow ? 700 : 'clamp(360px, 100dvh - 328px, 740px)'"
      :show-header="!narrow" :aria-label="label" :row-class-name="rowClass">
      <el-table-column label="频道名称" class-name="identity" :fixed="!narrow" min-width="174">
        <template #default="{ row }">
          <div class="channel-identity">
            <span class="initial" :style="channelAvatarStyle(row)" aria-hidden="true">{{ channelInitial(row) }}</span>
            <div class="identity-label">
              <request-button v-if="openDetail" native class="channel-name detail-link"
                :aria-label="`查看${nameOf(row)}的详情`" :title="nameOf(row)" @click="openDetail(row)">
                {{ nameOf(row) }}
              </request-button>
              <strong v-else class="channel-name" :title="nameOf(row)">{{ nameOf(row) }}</strong>
              <CopyText v-if="row.username || row.chat_id" :value="row.username || row.chat_id" />
              <span v-else class="secondary">未设置频道标识</span>
            </div>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="成员与任务" class-name="metrics" width="116">
        <template #default="{ row }">
          <div class="count"><span v-if="narrow">成员 </span>{{ memberCountText(row) }}</div>
          <ChannelTaskLink :channel="row" :open="() => openTasks(row)" />
        </template>
      </el-table-column>
      <el-table-column label="频道状态" class-name="health" width="116">
        <template #default="{ row }">
          <el-tag size="small" class="status" :type="statusTypes[row.status] || 'info'"
            :title="row.last_check_at ? '上次检测 ' + formatTime(row.last_check_at) : '尚无检测时间'">
            {{ channelLabels[row.status] || channelLabels.unknown }}
          </el-tag>
          <span class="secondary" :class="{ stale: row.update_status === 'error' }"
            :title="row.last_content_at ? '上次更新 ' + formatTime(row.last_content_at) : '尚未获取内容时间，请使用可访问频道的在线用户号进行检测'">
            {{ activityLabels[row.update_status] || activityLabels.unknown }}
          </span>
        </template>
      </el-table-column>
      <el-table-column label="分组 / 创建人" class-name="extra grouping" min-width="102">
        <template #default="{ row }">
          <span v-if="narrow" class="field-label">分组 / 创建人</span>
          <span class="line" :title="row.group_name">{{ row.group_name || '未分组' }}</span>
          <CopyText v-if="row.can_view_creator && row.creator_username" :value="row.creator_username" />
          <span v-else class="secondary">{{ row.can_view_creator ? '—' : '不可查看' }}</span>
        </template>
      </el-table-column>
      <el-table-column label="分发机器人" class-name="extra sender" min-width="106">
        <template #default="{ row }">
          <span v-if="narrow" class="field-label">分发机器人</span>
          <CopyText v-if="botName(row)" :value="botName(row)" />
          <span v-else class="secondary">—</span>
          <span v-if="row.bot_name && row.bot_name !== botName(row)" class="secondary line" :title="row.bot_name">{{ row.bot_name }}</span>
        </template>
      </el-table-column>
      <el-table-column label="收录状态" class-name="collection" width="72">
        <template #default="{ row }">
          <el-tag size="small" :type="collectionType(row.collection_status)">{{ row.collection_status || '未收录' }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="收录 Bot / 提交人" class-name="extra accounts" min-width="132">
        <template #default="{ row }">
          <span v-if="narrow" class="field-label">收录机器人 ID / 提交账号</span>
          <div v-for="record in row.collected_bots" :key="record.search_bot_id" class="collection-pair">
            <CopyText :value="record.username ? botIdentifier(record) : record.search_bot_id" :text="botIdentifier(record)" />
            <CopyText v-if="submitterIdentifier(record)" :value="submitterIdentifier(record)" />
            <span v-else class="secondary">{{ missingSubmitterLabel(record) }}</span>
          </div>
          <span v-if="!row.collected_bots?.length" class="secondary">—</span>
        </template>
      </el-table-column>
      <el-table-column prop="remark" label="备注" class-name="extra notes" min-width="64" :show-overflow-tooltip="!narrow">
        <template #default="{ row }">
          <span v-if="narrow" class="field-label">备注</span>
          {{ row.remark || '—' }}
        </template>
      </el-table-column>
      <el-table-column v-if="$slots.actions" label="操作" class-name="operations" :fixed="narrow ? false : 'right'" width="132" align="center">
        <template #default="{ row }">
          <button v-if="narrow" type="button" class="expand" :aria-expanded="expanded.has(row.id)"
            @click="toggleDetails(row.id)">
            {{ expanded.has(row.id) ? '收起资料' : '展开资料' }}
            <el-icon><ArrowDown /></el-icon>
          </button>
          <slot name="actions" :row="row" />
        </template>
      </el-table-column>
    </el-table>
  </div>
</template>

<script setup>
import { reactive, ref, watch } from 'vue'
import { ArrowDown } from '@element-plus/icons-vue'
import {
  activityLabels, botIdentifier, channelAvatarStyle, channelInitial, channelLabels,
  memberCountText, missingSubmitterLabel, submitterIdentifier,
} from './channelCard.mjs'
import ChannelTaskLink from './ChannelTaskLink.vue'
import CopyText from './CopyText.vue'

const props = defineProps({
  rows: { type: Array, required: true },
  page: { type: Number, required: true },
  loading: Boolean,
  narrow: Boolean,
  label: { type: String, required: true },
  emptyText: String,
  error: String,
  retry: Function,
  openTasks: { type: Function, required: true },
  openDetail: Function,
  botName: { type: Function, required: true },
  collectionType: { type: Function, required: true },
  formatTime: { type: Function, required: true },
})
const table = ref(null)
const nameOf = row => row.title || row.username || `频道 #${row.id}`
const statusTypes = { enabled: 'success', error: 'danger', pending: 'warning' }
const expanded = reactive(new Set())
const rowClass = ({ row }) => expanded.has(row.id) ? 'show-details' : ''
function toggleDetails(id) {
  if (expanded.has(id)) expanded.delete(id)
  else expanded.add(id)
}
watch(() => props.page, () => {
  expanded.clear()
  table.value?.setScrollTop(0)
}, { flush: 'post' })
</script>

<style scoped>
.channel-list-table { min-width: 0; width: 100%; }
.load-state { box-sizing: border-box; padding: 12px 20px 24px; }
.message-state { display: flex; align-items: center; gap: 12px; padding: 8px 16px 24px; }
.channel-list-table :deep(.el-table) {
  --el-table-border-color: var(--el-border-color-lighter);
  --el-table-row-hover-bg-color: var(--el-fill-color-extra-light);
  --el-table-header-bg-color: var(--el-fill-color-light);
  --el-table-header-text-color: var(--el-text-color-regular);
}
.channel-list-table :deep(.cell) { padding: 0 8px; line-height: 22px; }
.channel-list-table :deep(.operations .cell) { padding: 0 4px; }
.channel-list-table :deep(.channel-task-link) { font-size: 12px; }
.channel-list-table :deep(.channel-task-link strong) { font-size: 13px; margin: 0 2px 0 4px; }
.channel-list-table :deep(.task-unavailable) { font-size: 12px; }
.channel-list-table:not(.compact) :deep(td.el-table__cell) { padding-block: 7px; }
.channel-list-table :deep(th.el-table__cell) { font-weight: 600; font-size: 13px; padding-block: 10px; }
.channel-list-table:not(.compact) :deep(.identity .cell) { padding-left: 18px; }
.channel-list-table :deep(td.notes .cell) { font-size: 13px; }
.channel-identity { display: flex; gap: 10px; align-items: center; }
.identity-label { min-width: 0; }
.initial {
  display: grid; place-items: center; flex: none;
  width: 36px; height: 36px; border-radius: 50%; font-size: 16px; font-weight: 600;
}
.channel-name, .line { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.channel-name { color: var(--el-text-color-primary); font-weight: 600; }
.detail-link {
  border: 0; background: transparent; padding: 0; max-width: 100%; font-size: inherit;
  text-align: left; cursor: pointer; line-height: 24px;
}
.count { color: var(--el-text-color-primary); font-variant-numeric: tabular-nums; font-weight: 600; }
.secondary { display: block; color: var(--channel-muted, var(--el-text-color-regular)); font-size: 13px; }
.stale { color: var(--el-color-danger-dark-2); }
.channel-list-table :deep(.copy-text) {
  display: flex; padding: 0; border: 0; background: transparent; border-radius: 2px;
  gap: 4px; font-size: 13px; color: var(--el-text-color-regular);
}
.channel-list-table :deep(.copy-icon) { color: var(--channel-muted, var(--el-text-color-regular)); }
@media (hover: hover) and (pointer: fine) {
  .channel-list-table :deep(.copy-icon) { opacity: 0.38; }
  .channel-list-table :deep(tr:hover .copy-icon), .channel-list-table :deep(.copy-text:focus-visible .copy-icon) { opacity: 1; }
}
.identity-label :deep(.copy-text), .collection-pair :deep(.copy-text + .copy-text) { color: var(--channel-muted, var(--el-text-color-regular)); }
.channel-list-table :deep(.copy-text:hover), .detail-link:hover { color: var(--el-color-primary-dark-2); text-decoration: underline; }
.channel-list-table :deep(button:focus-visible) { outline: 2px solid var(--el-color-primary); outline-offset: -2px; }
.channel-list-table :deep(.el-tag) {
  border: 0;
  color: color-mix(in srgb, var(--el-tag-text-color) 64%, var(--el-text-color-primary));
  font-weight: 500;
}
.channel-list-table :deep(.status) { background-color: transparent; padding: 0; }
.status::before { content: ""; width: 6px; height: 6px; border-radius: 50%; background: var(--el-tag-text-color); margin-right: 6px; }
.collection-pair + .collection-pair { border-top: 1px solid var(--el-border-color-lighter); margin-top: 4px; padding-top: 4px; }
@media (max-width: 900px) {
  .channel-list-table :deep(.copy-text), .detail-link { min-height: 36px; }
}
.compact :deep(.el-table) { --el-table-row-hover-bg-color: transparent; }
.compact :deep(.el-table__body), .compact :deep(.el-scrollbar__view) { width: 100% !important; }
.compact :deep(colgroup) { display: none; }
.compact :deep(.el-table__body tbody) { display: block; }
.compact :deep(.el-table__row) {
  display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 38%); align-items: center;
  border-top: 1px solid var(--el-border-color-lighter); padding: 6px 12px;
}
.compact :deep(td.el-table__cell) { display: block; min-width: 0; border: 0; padding: 0; font-size: 14px; }
.compact :deep(.cell) { padding: 0; }
.compact :deep(.el-table__row:not(.show-details) .extra) { display: none; }
.compact :deep(.show-details .extra) { padding-block: 4px; }
.compact :deep(.health) { grid-row: 1; grid-column: 2; text-align: right; }
.compact :deep(.collection) { grid-row: 2; grid-column: 2; text-align: right; }
.compact :deep(.accounts), .compact :deep(.notes), .compact :deep(.operations) { grid-column: 1 / -1; }
.compact :deep(.metrics .cell), .compact :deep(.operations .cell) {
  display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 0 8px;
}
.compact :deep(.metrics .cell) { justify-content: flex-start; }
.compact .count { font-size: 13px; font-weight: 500; }
.compact .collection-pair { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
.compact .field-label { display: block; font-size: 12px; color: var(--channel-muted, var(--el-text-color-regular)); }
.compact :deep(.notes .cell), .compact :deep(.copy-text span), .compact .line { white-space: normal; overflow-wrap: anywhere; }
.expand {
  display: inline-flex; align-items: center; gap: 6px; cursor: pointer;
  border: 0; background: transparent; color: var(--el-text-color-regular);
  padding: 0; min-height: 40px; font-size: 13px;
}
.expand[aria-expanded=true] .el-icon { transform: rotate(180deg); }
@media (min-width: 720px) {
  .compact :deep(.el-table__row) {
    grid-template-columns: minmax(0, 1fr) 115px 116px 76px 212px;
    column-gap: 6px;
  }
  .compact :deep(.metrics .cell) { display: block; }
  .compact :deep(.identity-label .copy-text span) { white-space: nowrap; }
  .compact :deep(.health) { grid-area: 1 / 3; text-align: left; }
  .compact :deep(.collection) { grid-area: 1 / 4; text-align: left; }
  .compact :deep(.operations) { grid-area: 1 / 5; }
  .compact :deep(.grouping), .compact :deep(.accounts) { grid-column: 1 / 3; }
  .compact :deep(.sender), .compact :deep(.notes) { grid-column: 3 / -1; }
  .compact :deep(.show-details .extra) { padding: 8px; background-color: var(--el-fill-color-extra-light); align-self: stretch; }
}
@media (min-width: 901px) and (max-width: 992px) {
  .compact :deep(.el-table__row) { grid-template-columns: minmax(0, 1fr) 100px 106px 54px 190px; }
}

</style>
