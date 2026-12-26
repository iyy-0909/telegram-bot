<template>
  <section class="channel-explorer" :class="{ 'channel-explorer--detail': selectedId }">
    <template v-if="!selectedId">
      <div class="channel-toolbar">
        <el-input
          :model-value="keyword"
          class="channel-search"
          size="large"
          clearable
          aria-label="搜索频道"
          placeholder="频道、分组、机器人或账号"
          @update:model-value="emit('update:keyword', $event)"
        >
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
        <request-button v-if="!disabledTab" type="primary" :icon="Plus" @click="emit('create')">新增</request-button>
      </div>

      <div class="channel-filters" role="group" aria-label="筛选频道状态">
        <button
          v-for="item in filters"
          :key="item.key"
          type="button"
          :class="{ active: filter === item.key }"
          :aria-pressed="filter === item.key"
          @click="emit('update:filter', item.key)"
        >{{ item.label }}</button>
      </div>

      <div v-if="channels.length" class="list-summary">
        <span role="status">已加载 {{ channels.length }} / {{ total }} 条</span>
        <request-button v-if="!disabledTab" link type="primary" :icon="CircleCheck" :disabled="loading" @click="emit('batch-check', channels)">检测已加载的 {{ channels.length }} 条</request-button>
      </div>
      <div v-if="loading && !listError && !channels.length" class="channel-list-loading" role="status" aria-label="正在加载频道">
        <el-skeleton v-for="index in 5" :key="index" animated :rows="1" />
      </div>
      <div v-else-if="listError && !channels.length" class="detail-error">
        <el-alert type="error" show-icon :closable="false" :title="listError" />
        <request-button type="primary" :loading="loading" @click="emit('retry-list')">重新加载</request-button>
      </div>
      <div v-else-if="channels.length" class="channel-list" :aria-label="disabledTab ? '已停用频道列表' : '我的频道列表'">
        <article v-for="item in channels" :key="item.id" class="channel-entry">
          <request-button native
            class="channel-row"
            :aria-label="`查看${item.title || item.username || `频道 ${item.id}`}的详情`"
            @click="openChannel(item, false)"
          >
            <span class="channel-avatar" :style="channelAvatarStyle(item)" aria-hidden="true">{{ channelInitial(item) }}</span>
            <span class="channel-row-body">
              <span class="channel-row-top">
                <strong>{{ item.title || item.username || `频道 #${item.id}` }}</strong>
                <StatusPill :status="item.status" :label="channelLabels[item.status] || channelLabels.unknown" />
                <time>{{ shortDate(item.last_content_at || item.updated_at || item.last_check_at) }}</time>
              </span>
              <span class="channel-row-subtitle">
                <span>{{ item.username || item.chat_id || '未设置频道标识' }}</span>
                <span>成员数 {{ memberCountText(item) }}</span>
              </span>
            </span>
            <el-icon class="channel-chevron" aria-hidden="true"><ArrowRight /></el-icon>
          </request-button>
          <div class="channel-tasks">
            <el-tag size="small" round :type="collectionTag(item.collection_status)">{{ item.collection_status || '未收录' }}</el-tag>
            <span class="channel-binding">{{ item.bot_name ? `Bot · ${item.bot_name}` : (item.group_name || '未分组') }}</span>
            <ChannelTaskLink :channel="item" :open="() => openChannel(item, true)" />
          </div>
          <div v-if="item.collected_bots?.length" class="channel-collections">
            <div class="collection-pair collection-labels"><span>收录机器人 ID</span><span>提交账号</span></div>
            <div v-for="record in item.collected_bots" :key="record.search_bot_id" class="collection-pair">
              <CopyText :value="record.username ? botIdentifier(record) : record.search_bot_id" :text="botIdentifier(record)" />
              <CopyText v-if="submitterIdentifier(record)" class="copy-submitter" :value="submitterIdentifier(record)" />
              <span v-else>{{ missingSubmitterLabel(record) }}</span>
            </div>
          </div>
        </article>
      </div>
      <EmptyState
        v-else
        :title="keyword.trim() || filter !== 'all' ? '没有匹配的频道' : disabledTab ? '暂无已停用频道' : '还没有频道'"
        :text="keyword.trim() || filter !== 'all' ? '试着清空搜索或切换筛选。' : disabledTab ? '' : '点击新增频道，开始管理投放和收录。'"
      />
      <div v-if="channels.length" ref="loadTrigger" class="list-end" aria-live="polite">
        <span v-if="loading">正在加载频道…</span>
        <template v-else-if="listError">
          <el-alert type="error" show-icon :closable="false" :title="listError" />
          <request-button @click="loadMore">重试加载</request-button>
        </template>
        <request-button v-else-if="hasMore" plain @click="loadMore">加载更多</request-button>
        <template v-else-if="channels.length !== total">
          <span>频道列表有更新</span>
          <request-button @click="emit('retry-list')">刷新列表</request-button>
        </template>
        <span v-else>已加载全部 {{ channels.length }} 条</span>
      </div>
    </template>

    <template v-else>
      <div v-if="overviewLoading && !overview && !overviewError" class="detail-loading" role="status" aria-label="正在加载频道详情">
        <el-skeleton animated :rows="9" />
      </div>
      <div v-else-if="overviewError" class="detail-error">
        <el-alert type="error" show-icon :closable="false" :title="overviewError" />
        <request-button type="primary" :loading="overviewLoading" @click="emit('retry')">重新加载</request-button>
      </div>
      <template v-else-if="channel">
        <div class="detail-hero">
          <span class="channel-avatar channel-avatar--large" :style="channelAvatarStyle(channel)" aria-hidden="true">{{ channelInitial(channel) }}</span>
          <div class="detail-identity">
            <h1>{{ channel.title || channel.username || `频道 #${channel.id}` }}</h1>
            <p>{{ channel.username || channel.chat_id || '未设置频道标识' }}</p>
            <div class="detail-hero-tags">
              <StatusPill :status="channel.status" :label="channelLabels[channel.status] || channelLabels.unknown" />
              <el-tag size="small" round :type="collectionTag(overview?.collection_status)">{{ overview?.collection_status || '未收录' }}</el-tag>
            </div>
          </div>
        </div>

        <div class="detail-actions">
          <request-button text bg :icon="CircleCheck" @click="emit('check', channel)">检测</request-button>
          <request-button text bg :icon="Edit" @click="emit('edit', channel)">编辑</request-button>
          <request-button v-if="channel.status === 'disabled'" type="primary" @click="toggleStatus(channel)">启用</request-button>
          <request-button v-else type="primary" :disabled="!channel.group_name" @click="emit('submit', channel)">提交收录</request-button>
        </div>
        <p v-if="channel.status !== 'disabled' && !channel.group_name" class="detail-hint">提交收录前，请先编辑频道并设置分组。</p>
        <p v-if="overviewLoading" class="detail-refreshing" role="status">正在更新频道详情…</p>

        <div class="detail-summary" aria-label="频道概况">
          <div><span>关联任务</span><strong>{{ canViewTasks ? overview.tasks?.length || 0 : '-' }}</strong></div>
          <div><span>运行中</span><strong>{{ canViewTasks ? runningTasks.length : '-' }}</strong></div>
          <div><span>收录机器人</span><strong>{{ collectedCount }}/{{ overview?.collections?.length || 0 }}</strong></div>
        </div>

        <section ref="taskSection" class="detail-section channel-task-section">
          <div class="section-heading">
            <h2>任务与进度</h2>
            <request-button v-if="canCreateTask && channel.status !== 'disabled' && (channel.username || channel.chat_id)"
              type="primary" link :icon="Plus" @click="emit('create-task', channel)">新增任务</request-button>
          </div>
          <el-segmented v-if="canViewTasks" v-model="taskScope" block aria-label="任务范围" :options="[
            { label: '全部 ' + (overview.tasks?.length || 0), value: 'all' },
            { label: '运行中 ' + runningTasks.length, value: 'running' },
          ]" />
          <div v-if="visibleTasks.length" class="detail-list">
            <article v-for="task in visibleTasks" :key="`${task.type}-${task.id}`" class="detail-list-item task-item">
              <div class="item-main">
                <span class="item-icon" aria-hidden="true">{{ task.type === 'clone' ? '克' : '听' }}</span>
                <div class="item-text">
                  <strong>{{ task.name || `任务 #${task.id}` }}</strong>
                  <span>{{ task.type === 'clone' ? '多条克隆' : '监听' }} #{{ task.id }}<template v-if="task.roles?.length"> · {{ taskRoleText(task) }}</template></span>
                </div>
                <StatusPill :status="task.runtime_status || task.status" :label="task.runtime_label || taskStatus(task)" />
              </div>
              <div class="item-detail">
                <span>发送 Bot：{{ task.bot_name || '按目标频道绑定' }}</span>
                <span>任务累计发送：{{ task.sent_count ?? '-' }} 条</span>
                <span v-if="task.type === 'clone' && task.last_message_id">处理至源消息 #{{ task.last_message_id }}</span>
                <span v-if="task.type === 'listener' && task.last_received_at">最近收到：{{ formatDate(task.last_received_at) }}</span>
                <span v-if="task.last_error" class="item-error">{{ task.last_error }}</span>
              </div>
              <request-button type="primary" link @click="emit('open-task', task)">查看任务</request-button>
            </article>
          </div>
          <EmptyState v-else-if="!canViewTasks" title="当前账号无权查看任务" text="" />
          <EmptyState v-else-if="taskScope === 'running'" title="该频道暂无运行中的任务" text="" />
          <EmptyState v-else title="暂无关联任务" text="在监听任务或多条克隆中选择此频道后，会显示在这里。" />
          <p v-if="visibleTasks.length" class="section-note">含来源和目标任务，发送量按整项任务统计。</p>
          <p v-if="canViewTasks && restrictedTasks" class="permission-note">仅统计有权限查看的任务。</p>
        </section>

        <section class="detail-section">
          <h2>分发机器人</h2>
          <div v-if="overview?.bots?.length" class="detail-list">
            <div v-for="bot in overview.bots" :key="bot.id" class="detail-list-item bot-item">
              <span class="item-icon item-icon--bot" aria-hidden="true">B</span>
              <div class="item-text">
                <strong>{{ bot.name }}</strong>
                <span>{{ bot.username || `Bot #${bot.id}` }}<template v-if="bot.sources?.length"> · {{ bot.sources.join('、') }}</template></span>
              </div>
              <StatusPill :status="bot.enabled ? 'enabled' : 'disabled'" :label="bot.enabled ? '正常' : '已停用'" />
            </div>
          </div>
          <EmptyState v-else title="暂无明确绑定的 Bot" text="未指定分发 Bot 的任务需要有效的频道绑定。" />
        </section>

        <section class="detail-section">
          <div class="section-heading">
            <h2>搜索机器人收录</h2>
            <request-button type="primary" link @click="emit('submissions', channel)">查看记录</request-button>
          </div>
          <div v-if="overview?.collections?.length" class="detail-list">
            <div v-for="record in overview.collections" :key="record.search_bot_id" class="detail-list-item collection-item">
              <span class="item-icon item-icon--search" aria-hidden="true">搜</span>
              <div class="item-text">
                <strong>{{ record.name }}</strong>
                <span>{{ reviewLabel(record.review_status) }}</span>
                <CopyText :value="record.username ? botIdentifier(record) : record.search_bot_id" :text="botIdentifier(record)" />
                <div>提交账号
                  <CopyText v-if="submitterIdentifier(record)" class="copy-submitter" :value="submitterIdentifier(record)" />
                  <template v-else>{{ missingSubmitterLabel(record) }}</template>
                </div>
                <span v-if="record.last_error" class="item-error">{{ record.last_error }}</span>
              </div>
              <el-tag size="small" :type="recordTag(record)">{{ recordLabel(record) }}</el-tag>
            </div>
          </div>
          <EmptyState v-else title="尚无收录记录" text="提交到搜索机器人后，可在这里查看审核与收录结果。" />
        </section>

        <section class="detail-section channel-facts">
          <h2>频道信息</h2>
          <dl>
            <div><dt>成员数</dt><dd>{{ memberCountText(channel) }}</dd></div>
            <div><dt>分组</dt><dd>{{ channel.group_name || '未分组' }}</dd></div>
            <div><dt>投放状态</dt><dd>{{ channel.delivery_status || '未知' }}</dd></div>
            <div><dt>最近内容</dt><dd>{{ formatDate(channel.last_content_at) }}</dd></div>
            <div><dt>最后检测</dt><dd>{{ formatDate(channel.last_check_at) }}</dd></div>
            <div><dt>频道 ID</dt><dd>{{ channel.chat_id || '-' }}</dd></div>
            <div v-if="channel.last_error"><dt>最近错误</dt><dd class="item-error">{{ channel.last_error }}</dd></div>
          </dl>
          <div class="channel-maintenance">
            <request-button v-if="channel.status !== 'disabled'" text bg @click="toggleStatus(channel)">停用频道</request-button>
            <request-button type="danger" text bg @click="emit('delete', channel)">删除频道</request-button>
          </div>
        </section>
      </template>
    </template>
  </section>
</template>

<script setup>
import { useRequestEmit } from '../../../frontend-shared/requestActions.mjs'
import { computed, ref, watch } from 'vue'
import { ArrowRight, CircleCheck, Edit, Plus, Search } from '@element-plus/icons-vue'
import EmptyState from './EmptyState.vue'
import StatusPill from './StatusPill.vue'
import { formatDate } from '../utils/format'
import {
  botIdentifier, channelAvatarStyle, channelInitial, channelLabels, memberCountText,
  missingSubmitterLabel, runningChannelTasks, submitterIdentifier, taskRoleText,
} from '../../../frontend-shared/channelCard.mjs'
import ChannelTaskLink from '../../../frontend-shared/ChannelTaskLink.vue'
import CopyText from '../../../frontend-shared/CopyText.vue'

const props = defineProps({
  requestActions: { type: Object, default: () => ({}) },
  canCreateTask: Boolean,
  disabledTab: Boolean,
  toggleStatus: { type: Function, required: true },
  channels: { type: Array, default: () => [] },
  filter: { type: String, default: 'all' },
  total: { type: Number, required: true },
  hasMore: Boolean,
  loadMore: { type: Function, required: true },
  keyword: { type: String, default: '' },
  loading: Boolean,
  listError: { type: String, default: '' },
  selectedId: { type: Number, default: null },
  overview: { type: Object, default: null },
  overviewLoading: Boolean,
  overviewError: { type: String, default: '' },
})
const rawEmit = defineEmits([
  'update:filter', 'update:keyword', 'open', 'retry', 'retry-list', 'create', 'batch-check', 'edit', 'check',
  'submit', 'submissions', 'delete', 'open-task', 'create-task',
])
const emit = useRequestEmit(rawEmit, props)
const loadTrigger = ref(null)
watch(loadTrigger, (element, _, onCleanup) => {
  if (!element) return
  // Only advance on downward scroll, not when the card list is rendered.
  let lastY = window.scrollY
  function onScroll() {
    const down = window.scrollY > lastY
    lastY = window.scrollY
    if (!down || props.loading || props.listError || !props.hasMore) return
    if (element.getBoundingClientRect().top <= window.innerHeight + 100) props.loadMore()
  }
  window.addEventListener('scroll', onScroll, { passive: true })
  onCleanup(() => window.removeEventListener('scroll', onScroll))
}, { flush: 'post' })
const filters = [
  { key: 'all', label: '全部' },
  { key: 'collected', label: '已收录' },
  { key: 'reviewing', label: '审核中' },
  { key: 'problem', label: '异常' },
]
const channel = computed(() => props.overview?.channel || props.channels.find(item => Number(item.id) === props.selectedId))
const taskScope = ref('all')
const taskSection = ref(null)
const runningTasks = computed(() => runningChannelTasks(props.overview))
const canViewTasks = computed(() => props.overview?.permissions?.listener_tasks || props.overview?.permissions?.clone_tasks)
const visibleTasks = computed(() => {
  if (!canViewTasks.value) return []
  return taskScope.value === 'running' ? runningTasks.value : props.overview.tasks || []
})
function openChannel(item, runningOnly) {
  taskScope.value = runningOnly ? 'running' : 'all'
  return emit('open', item.id)
}
watch(taskSection, section => {
  if (section && taskScope.value === 'running') section.scrollIntoView({ block: 'start' })
}, { flush: 'post' })
const collectedCount = computed(() => (props.overview?.collections || []).filter(row => row.collection_status === 'collected' && row.block_status !== 'blocked').length)
const restrictedTasks = computed(() => props.overview && (!props.overview.permissions?.listener_tasks || !props.overview.permissions?.clone_tasks))

function shortDate(value) {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  const now = new Date()
  if (date.toDateString() === now.toDateString()) return date.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })
  return `${date.getMonth() + 1}/${date.getDate()}`
}
function collectionTag(value) {
  if (value === '已收录') return 'success'
  if (value === '审核中') return 'warning'
  return 'info'
}
function taskStatus(task) {
  if (!task.enabled) return '已停用'
  return ({ running: '运行中', paused: '已暂停', stopped: '已停止', idle: '待启动', done: '已完成', error: '异常' })[task.status] || task.status || '未知'
}
function reviewLabel(value) {
  return ({ reviewing: '审核中', approved: '已通过', rejected: '已拒绝', pending: '待审核' })[value] || '审核状态未知'
}
function recordLabel(record) {
  if (record.block_status === 'blocked') return '已拉黑'
  if (record.collection_status === 'collected') return '已收录'
  if (record.review_status === 'reviewing') return '审核中'
  if (record.submit_status === 'failed') return '提交失败'
  return '未收录'
}
function recordTag(record) {
  const label = recordLabel(record)
  if (label === '已收录') return 'success'
  if (label === '审核中') return 'warning'
  if (label === '已拉黑' || label === '提交失败') return 'danger'
  return 'info'
}
</script>

<style scoped>
.channel-explorer { min-height: 60vh; background: var(--panel); }
.channel-explorer--detail { padding-bottom: 24px; }
.channel-toolbar, .channel-filters, .channel-row, .channel-tasks { display: flex; align-items: center; gap: 10px; }
.channel-toolbar { padding: 14px 16px 10px; }
.channel-toolbar :deep(.el-button) { min-height: 44px; border-radius: 8px; }
.channel-search { min-width: 0; }
.channel-search :deep(.el-input__wrapper) { min-height: 44px; border-radius: 8px; padding: 0 12px; background: var(--bg); }
.channel-search :deep(.el-input__wrapper:not(.is-focus)) { box-shadow: none; }
.channel-search :deep(input::placeholder) { color: var(--muted); font-size: 14px; }
.channel-filters { margin: 0 16px; gap: 4px; }
.channel-filters button {
  flex: 1; min-height: 40px; padding: 0; border: 0; border-radius: 8px;
  background: transparent; color: var(--el-text-color-regular); font: inherit; cursor: pointer;
}
.channel-filters button.active { background: var(--el-color-primary-light-9); color: var(--primary); font-weight: 600; }
.channel-filters button:focus-visible, .channel-row:focus-visible, .channel-explorer :deep(.copy-text:focus-visible) {
  outline: 2px solid var(--primary); outline-offset: -2px;
}
.channel-list-loading { padding: 4px 16px; }
.channel-list-loading :deep(.el-skeleton) { padding: 12px 0; }
.channel-entry { margin-inline: 16px; padding: 14px 0 6px; border-bottom: 1px solid var(--border); }
.channel-row {
  width: 100%; gap: 8px; padding: 0; border: 0; background: transparent;
  color: var(--text); text-align: left; font: inherit; cursor: pointer;
}
.channel-row:active { background: var(--bg); }
.channel-avatar {
  display: inline-flex; flex: none; align-items: center; justify-content: center;
  width: 44px; height: 44px; margin-right: 4px; border-radius: 50%; font-size: 18px; font-weight: 600;
}
.channel-row-body { flex: 1; min-width: 0; }
.channel-row-top, .channel-row-subtitle { display: flex; align-items: center; gap: 8px; }
.channel-row-top strong, .channel-row-subtitle > span:first-child, .channel-binding { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.channel-row-top strong { font-size: 16px; line-height: 22px; }
.channel-row-top time, .channel-row-subtitle > span:last-child { flex: none; margin-left: auto; }
.channel-row-top time { color: var(--muted); font-size: 12px; }
.channel-row-subtitle, .channel-binding { color: var(--muted); font-size: 13px; }
.channel-row-subtitle { margin-top: 4px; line-height: 18px; }
.channel-chevron { flex: none; color: var(--soft); }
.channel-explorer :deep(.el-tag) {
  flex: none; border-color: transparent; color: color-mix(in srgb, var(--el-tag-text-color) 55%, var(--text));
}
.channel-tasks { min-height: 44px; margin-top: 4px; }
.channel-binding { flex: 1; }
.channel-tasks :deep(.channel-task-link.el-button) { min-height: 44px; color: var(--primary); }
.channel-tasks :deep(.task-unavailable) { color: var(--muted); }
.channel-collections { margin: 0 0 8px; padding: 10px 12px 0; border-radius: 8px; background: var(--bg); font-size: 13px; }
.collection-pair { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; align-items: center; }
.collection-pair:not(.collection-labels) { min-height: 44px; }
.collection-pair:not(.collection-labels) + .collection-pair { border-top: 1px solid var(--border); }
.collection-labels { color: var(--muted); font-size: 12px; }
.channel-explorer :deep(.copy-text) {
  min-width: 0; min-height: 44px; padding: 0; gap: 4px; background: transparent;
  color: var(--primary); border: 0; border-radius: var(--el-border-radius-base);
}
.channel-explorer :deep(.copy-text span) { white-space: normal; overflow-wrap: anywhere; }
.list-summary, .list-end { display: flex; align-items: center; gap: 8px; color: var(--muted); font-size: 13px; }
.list-summary { justify-content: space-between; flex-wrap: wrap; min-height: 44px; margin-top: 8px; padding: 0 16px; background: var(--bg); }
.list-summary :deep(.el-button:not(.is-disabled)) { color: var(--primary); font-size: 13px; }
/* Keep the viewport on the rows being read when cards are appended. */
:global(html:has(.channel-explorer .list-end)) { overflow-anchor: none; }
.list-end { justify-content: center; min-height: 72px; padding: 16px; }
.list-end :deep(.el-alert) { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.list-summary :deep(.el-button), .list-end :deep(.el-button) { min-height: 40px; }
.detail-loading, .detail-error { padding: 24px 16px; overflow-wrap: anywhere; }
.detail-error :deep(.el-button) { min-height: 44px; margin-top: 14px; }
.channel-explorer :deep(.empty-state) { box-shadow: none; border: 0; padding: 24px 8px; }
.channel-explorer :deep(.empty-text) { line-height: 1.6; }
.detail-hero { display: flex; align-items: center; gap: 12px; padding: 20px 16px 16px; }
.channel-avatar--large { width: 60px; height: 60px; font-size: 24px; }
.detail-identity { min-width: 0; overflow-wrap: anywhere; }
.detail-identity h1 { margin: 0; font-size: 20px; line-height: 1.4; }
.detail-identity p { margin: 4px 0 8px; color: var(--muted); }
.detail-hero-tags { display: flex; gap: 8px; }
.detail-actions, .channel-maintenance { display: flex; gap: 8px; }
.detail-actions { padding: 0 16px 16px; }
.detail-actions :deep(.el-button), .channel-maintenance :deep(.el-button) {
  flex: 1; min-height: 44px; margin: 0; padding: 0 4px; border-radius: 8px;
}
.detail-hint, .detail-refreshing { margin: 0 16px 14px; color: var(--muted); font-size: 13px; }
.detail-summary { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); align-items: center; padding: 14px 0; border-top: 1px solid var(--border); border-bottom: 8px solid var(--bg); }
.detail-summary > div { display: flex; flex-direction: column-reverse; gap: 4px; text-align: center; }
.detail-summary > div + div { border-left: 1px solid var(--border); }
.detail-summary span { color: var(--muted); font-size: 13px; }
.detail-summary strong { font-size: 20px; font-variant-numeric: tabular-nums; }
.detail-section { padding: 16px; border-bottom: 8px solid var(--bg); }
.detail-section h2 { margin: 0 0 12px; font-size: 16px; }
.section-heading { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin: -8px 0 8px; min-height: 44px; }
.section-heading h2 { margin: 0; }
.section-heading :deep(.el-button) { min-height: 44px; color: var(--primary); }
.channel-task-section { scroll-margin-top: var(--mobile-header-height); }
.channel-task-section .el-segmented { min-height: 44px; margin-bottom: 8px; }
.section-note, .permission-note { margin: 8px 0 0; font-size: 13px; color: var(--muted); line-height: 1.5; }
.detail-list-item { border-top: 1px solid var(--border); padding: 13px 0; }
.item-main, .bot-item, .collection-item { display: flex; align-items: center; gap: 10px; }
.item-icon { display: inline-flex; flex: 0 0 38px; align-items: center; justify-content: center; width: 38px; height: 38px; border-radius: 50%; background: color-mix(in srgb, var(--primary) 12%, var(--panel)); color: var(--primary); font-size: 14px; font-weight: 700; }
.item-icon--bot { background: color-mix(in srgb, var(--success) 12%, var(--panel)); color: var(--success); }
.item-icon--search { background: color-mix(in srgb, var(--warning) 12%, var(--panel)); color: var(--warning); }
.item-text { flex: 1 1 auto; min-width: 0; }
.item-text strong, .item-text span { display: block; overflow-wrap: anywhere; }
.item-text strong { font-size: 14px; }
.item-text span, .collection-item .item-text div { margin-top: 3px; color: var(--muted); font-size: 13px; }
.collection-item :deep(.copy-text) { font-size: 13px; }
.item-detail { display: grid; gap: 3px; margin: 8px 0 0 48px; color: var(--muted); font-size: 13px; overflow-wrap: anywhere; }
.item-error, .item-text .item-error { color: var(--danger); overflow-wrap: anywhere; }
.task-item > :deep(.el-button) { margin-left: 48px; min-height: 44px; padding: 0; color: var(--primary); }
.channel-facts dl { margin: 0 0 16px; }
.channel-facts dl div { display: flex; justify-content: space-between; gap: 16px; padding: 10px 0; border-top: 1px solid var(--border); font-size: 13px; }
.channel-facts dt { flex: 0 0 auto; color: var(--muted); }
.channel-facts dd { margin: 0; text-align: right; overflow-wrap: anywhere; }
</style>
