<template>
  <section class="channel-explorer" :class="{ 'channel-explorer--detail': selectedId }">
    <template v-if="!selectedId">
      <div class="list-heading">
        <div>
          <h1>{{ disabledTab ? '已停用频道' : '频道' }}</h1>
          <p v-if="!disabledTab">查看频道状态、运行中任务和收录情况</p>
        </div>
        <request-button v-if="!disabledTab" type="primary" @click="emit('create')">新增</request-button>
      </div>

      <el-input
        :model-value="keyword"
        class="channel-search"
        size="large"
        clearable
        aria-label="搜索频道"
        placeholder="搜索频道、分组、机器人或提交账号"
        @update:model-value="emit('update:keyword', $event)"
      >
        <template #prefix><el-icon><Search /></el-icon></template>
      </el-input>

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
        <request-button v-if="!disabledTab" plain :disabled="loading" @click="emit('batch-check', channels)">检测已加载的 {{ channels.length }} 条</request-button>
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
            <span class="channel-avatar" aria-hidden="true">{{ avatarText(item) }}</span>
            <span class="channel-row-body">
              <span class="channel-row-top">
                <strong>{{ item.title || item.username || `频道 #${item.id}` }}</strong>
                <time>{{ shortDate(item.last_content_at || item.updated_at || item.last_check_at) }}</time>
              </span>
              <span class="channel-row-subtitle">
                <span>{{ item.username || item.chat_id || '未设置频道标识' }}</span>
                <span>成员数 {{ memberCountText(item) }}</span>
              </span>
              <span class="channel-row-bottom">
                <span>{{ item.bot_name ? `Bot · ${item.bot_name}` : (item.group_name || '未分组') }}</span>
                <el-tag size="small" :type="collectionTag(item.collection_status)">{{ item.collection_status || '未收录' }}</el-tag>
              </span>
            </span>
            <el-icon class="channel-chevron" aria-hidden="true"><ArrowRight /></el-icon>
          </request-button>
          <div class="channel-tasks">
            <ChannelTaskLink :channel="item" :open="() => openChannel(item, true)" />
          </div>
          <div v-if="item.collected_bots?.length" class="channel-collections">
            <span class="collection-pair collection-labels"><span>收录机器人 ID</span><span>提交账号</span></span>
            <span v-for="record in item.collected_bots" :key="record.search_bot_id" class="collection-pair">
              <span>{{ botIdentifier(record) }}</span>
              <button v-if="submitterIdentifier(record)" class="copy-submitter" type="button" @click="copySubmitter(record)">
                {{ submitterIdentifier(record) }}<el-icon><CopyDocument /></el-icon>
              </button>
              <span v-else>{{ missingSubmitterLabel(record) }}</span>
            </span>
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
          <span class="channel-avatar channel-avatar--large" aria-hidden="true">{{ avatarText(channel) }}</span>
          <h1>{{ channel.title || channel.username || `频道 #${channel.id}` }}</h1>
          <p>{{ channel.username || channel.chat_id }}</p>
          <div class="detail-hero-tags">
            <StatusPill :status="channel.status" :label="channelLabels[channel.status] || channelLabels.unknown" />
            <el-tag :type="collectionTag(overview?.collection_status)">{{ overview?.collection_status || '未收录' }}</el-tag>
          </div>
        </div>

        <div class="detail-actions">
          <request-button plain @click="emit('check', channel)">检测</request-button>
          <request-button plain @click="emit('edit', channel)">编辑</request-button>
          <request-button v-if="channel.status === 'disabled'" type="primary" @click="toggleStatus(channel)">启用</request-button>
          <request-button v-else type="primary" :disabled="!channel.group_name" @click="emit('submit', channel)">提交收录</request-button>
        </div>
        <p v-if="channel.status !== 'disabled' && !channel.group_name" class="detail-hint">提交收录前，请先编辑频道并设置分组。</p>
        <p v-if="overviewLoading" class="detail-refreshing" role="status">正在更新频道详情…</p>

        <div class="detail-summary" aria-label="频道概况">
          <div><span>关联任务</span><strong>{{ overview?.tasks?.length || 0 }}</strong></div>
          <div><span>运行中</span><strong>{{ canViewTasks ? runningTasks.length : '-' }}</strong></div>
          <div><span>收录机器人</span><strong>{{ collectedCount }}/{{ overview?.collections?.length || 0 }}</strong></div>
        </div>

        <section ref="taskSection" class="detail-section channel-task-section">
          <div class="section-heading">
            <h2>任务与进度</h2>
            <el-segmented v-if="canViewTasks" v-model="taskScope" aria-label="任务范围" :options="[
              { label: '全部 ' + overview.tasks.length, value: 'all' },
              { label: '运行中 ' + runningTasks.length, value: 'running' },
            ]" />
          </div>
          <div v-if="canCreateTask && channel.status !== 'disabled' && (channel.username || channel.chat_id)" class="detail-actions">
            <request-button type="primary" @click="emit('create-task', channel)">新增任务</request-button>
          </div>
          <p class="section-note">显示当前频道作为来源或目标的任务；累计发送量为整项任务的记录。</p>
          <div v-if="visibleTasks.length" class="detail-list">
            <article v-for="task in visibleTasks" :key="`${task.type}-${task.id}`" class="detail-list-item task-item">
              <div class="item-main">
                <span class="item-icon" aria-hidden="true">{{ task.type === 'clone' ? '克' : '听' }}</span>
                <div class="item-text">
                  <strong>{{ task.name }}</strong>
                  <span>{{ task.type === 'clone' ? '多条克隆' : '监听' }} #{{ task.id }} · {{ taskRoleText(task) }}</span>
                </div>
                <StatusPill :status="task.runtime_status || task.status" :label="task.runtime_label || taskStatus(task)" />
              </div>
              <div class="item-detail">
                <span>发送 Bot：{{ task.bot_name || '按目标频道绑定' }}</span>
                <span>任务累计发送：{{ task.sent_count }} 条</span>
                <span v-if="task.type === 'clone' && task.last_message_id">处理至源消息 #{{ task.last_message_id }}</span>
                <span v-if="task.type === 'listener' && task.last_received_at">最近收到：{{ formatDate(task.last_received_at) }}</span>
                <span v-if="task.last_error" class="item-error">{{ task.last_error }}</span>
              </div>
              <request-button plain size="small" @click="emit('open-task', task)">查看任务</request-button>
            </article>
          </div>
          <EmptyState v-else-if="!canViewTasks" title="当前账号无权查看任务" text="" />
          <EmptyState v-else-if="taskScope === 'running'" title="该频道暂无运行中的任务" text="" />
          <EmptyState v-else title="暂无关联任务" text="在监听任务或多条克隆中选择此频道后，会显示在这里。" />
          <p v-if="canViewTasks && restrictedTasks" class="permission-note">仅统计有权限查看的任务。</p>
        </section>

        <section class="detail-section">
          <h2>分发机器人</h2>
          <div v-if="overview?.bots?.length" class="detail-list">
            <div v-for="bot in overview.bots" :key="bot.id" class="detail-list-item bot-item">
              <span class="item-icon item-icon--bot" aria-hidden="true">B</span>
              <div class="item-text">
                <strong>{{ bot.name }}</strong>
                <span>{{ bot.username || `Bot #${bot.id}` }} · {{ bot.sources.join('、') }}</span>
              </div>
              <StatusPill :status="bot.enabled ? 'enabled' : 'disabled'" :label="bot.enabled ? '正常' : '已停用'" />
            </div>
          </div>
          <EmptyState v-else title="暂无明确绑定的 Bot" text="未指定分发 Bot 的任务需要有效的频道绑定。" />
        </section>

        <section class="detail-section">
          <div class="section-heading">
            <h2>搜索机器人收录</h2>
            <request-button plain size="small" @click="emit('submissions', channel)">查看记录</request-button>
          </div>
          <div v-if="overview?.collections?.length" class="detail-list">
            <div v-for="record in overview.collections" :key="record.search_bot_id" class="detail-list-item collection-item">
              <span class="item-icon item-icon--search" aria-hidden="true">搜</span>
              <div class="item-text">
                <strong>{{ record.name }}</strong>
                <span>{{ botIdentifier(record) }} · {{ reviewLabel(record.review_status) }}</span>
                <span>提交账号：{{ submitterIdentifier(record) || missingSubmitterLabel(record) }}</span>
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
          <request-button v-if="channel.status !== 'disabled'" plain @click="toggleStatus(channel)">停用频道</request-button>
          <request-button type="danger" plain @click="emit('delete', channel)">删除频道</request-button>
        </section>
      </template>
    </template>
  </section>
</template>

<script setup>
import { useRequestEmit } from '../../../frontend-shared/requestActions.mjs'
import { computed, ref, watch } from 'vue'
import { ArrowRight, CopyDocument, Search } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import EmptyState from './EmptyState.vue'
import StatusPill from './StatusPill.vue'
import { formatDate } from '../utils/format'
import { botIdentifier, channelLabels, memberCountText, missingSubmitterLabel, runningChannelTasks, submitterIdentifier, taskRoleText } from '../../../frontend-shared/channelCard.mjs'
import ChannelTaskLink from '../../../frontend-shared/ChannelTaskLink.vue'
import { copyText } from '../../../frontend-shared/clipboard.mjs'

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
const visibleTasks = computed(() => taskScope.value === 'running' ? runningTasks.value : props.overview?.tasks || [])
const canViewTasks = computed(() => props.overview?.permissions?.listener_tasks || props.overview?.permissions?.clone_tasks)
function openChannel(item, runningOnly) {
  taskScope.value = runningOnly ? 'running' : 'all'
  return emit('open', item.id)
}
watch(taskSection, section => {
  if (section && taskScope.value === 'running') section.scrollIntoView({ block: 'start' })
}, { flush: 'post' })
const collectedCount = computed(() => (props.overview?.collections || []).filter(row => row.collection_status === 'collected' && row.block_status !== 'blocked').length)
const restrictedTasks = computed(() => props.overview && (!props.overview.permissions?.listener_tasks || !props.overview.permissions?.clone_tasks))

async function copySubmitter(record) {
  try {
    if (await copyText(submitterIdentifier(record))) return ElMessage.success('已复制')
  } catch {
    // Clipboard access may be blocked by the browser.
  }
  ElMessage.error('复制失败')
}

function avatarText(item) {
  return String(item?.title || item?.username || '频').trim().slice(0, 1).toUpperCase()
}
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
.channel-explorer { max-width: 820px; min-height: 60vh; margin: 0 auto; background: var(--panel); }
.channel-explorer--detail { max-width: 920px; padding-bottom: 32px; }
.list-heading { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding: 22px 20px 14px; }
.list-heading h1, .detail-hero h1 { margin: 0; font-size: 23px; line-height: 1.25; }
.list-heading p { margin: 5px 0 0; color: var(--muted); font-size: 13px; }
.channel-search { display: flex; width: 100%; padding: 0 16px 12px; box-sizing: border-box; }
.channel-filters { display: flex; gap: 8px; padding: 0 16px 12px; overflow-x: auto; }
.channel-filters button { flex: 0 0 auto; min-height: 42px; padding: 0 15px; border: 0; border-radius: 21px; background: var(--bg); color: var(--muted); font: inherit; }
.channel-filters button.active { background: color-mix(in srgb, var(--primary) 12%, var(--panel)); color: var(--primary); font-weight: 700; }
.channel-filters button:focus-visible, .channel-row:focus-visible { outline: 2px solid var(--primary); outline-offset: -2px; }
.channel-list-loading { padding: 4px 18px; }
.channel-list-loading :deep(.el-skeleton) { padding: 12px 0; }
.channel-entry { border-bottom: 1px solid var(--border); }
.channel-row { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; align-items: center; gap: 12px; width: 100%; min-height: 88px; padding: 10px 16px; border: 0; background: var(--panel); color: var(--text); text-align: left; font: inherit; }
.channel-row:hover { background: var(--bg); }
.channel-tasks { display: flex; align-items: center; margin: 0 16px 2px 72px; min-height: 40px; }
.channel-entry .channel-row { padding-bottom: 2px; }
.channel-task-section { scroll-margin-top: 80px; }
.channel-task-section .section-heading { flex-wrap: wrap; margin-bottom: 14px; }
.channel-task-section h2 { margin: 0; }
.channel-task-section .el-segmented { min-height: 40px; }
.task-item .item-detail { overflow-wrap: anywhere; }
.channel-avatar { display: inline-flex; flex: 0 0 50px; align-items: center; justify-content: center; width: 50px; height: 50px; border-radius: 50%; background: var(--primary); color: white; font-size: 20px; font-weight: 700; }
.channel-row-body { display: block; min-width: 0; }
.channel-row-top, .channel-row-bottom { display: flex; align-items: center; justify-content: space-between; gap: 9px; }
.channel-row-top strong { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 15px; }
.channel-row-top time { flex: 0 0 auto; color: var(--muted); font-size: 12px; }
.channel-row-subtitle, .channel-row-bottom > span:first-child { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--muted); font-size: 13px; }
.channel-row-subtitle { display: flex; justify-content: space-between; gap: 6px; margin: 3px 0 5px; }
.channel-row-subtitle > span:first-child { overflow: hidden; text-overflow: ellipsis; }
.channel-row-subtitle > span:last-child { flex: none; }
.channel-collections { display: grid; margin: 0 14px; border-top: 1px solid var(--border); padding: 7px 0 4px; font-size: 13px; }
.collection-pair { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; align-items: center; overflow-wrap: anywhere; }
.collection-pair:not(.collection-labels) { min-height: 40px; }
.copy-submitter { display: flex; align-items: center; gap: 5px; min-height: 44px; padding: 0; border: 0; background: transparent; color: var(--primary); font: inherit; text-align: left; overflow-wrap: anywhere; }
.copy-submitter .el-icon { flex: none; }
.collection-labels { font-size: 12px; color: var(--muted); }
.channel-row-bottom > span:first-child { min-width: 0; }
.channel-chevron { flex: 0 0 auto; color: var(--soft); }
.list-summary, .list-end { display: flex; align-items: center; gap: 8px; color: var(--muted); font-size: 13px; }
.list-summary { justify-content: space-between; flex-wrap: wrap; padding: 0 16px 8px; }
/* Keep the viewport on the rows being read when cards are appended. */
:global(html:has(.channel-explorer .list-end)) { overflow-anchor: none; }
.list-end { justify-content: center; min-height: 72px; padding: 16px; }
.list-end :deep(.el-alert) { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.list-summary :deep(.el-button), .list-end :deep(.el-button) { min-height: 40px; }
.detail-loading, .detail-error { padding: 24px 18px; }
.detail-error :deep(.el-button) { margin-top: 14px; }
.detail-hero { display: flex; flex-direction: column; align-items: center; padding: 28px 16px 20px; text-align: center; }
.channel-avatar--large { width: 72px; height: 72px; flex-basis: 72px; margin-bottom: 14px; font-size: 29px; }
.detail-hero p { margin: 5px 0 13px; color: var(--muted); overflow-wrap: anywhere; }
.detail-hero-tags { display: flex; gap: 8px; }
.detail-actions { display: flex; flex-wrap: wrap; justify-content: center; gap: 8px; padding: 0 16px 16px; }
.detail-actions :deep(.el-button) { margin-left: 0; min-height: 44px; }
.detail-hint, .detail-refreshing, .permission-note { padding: 0 18px; color: var(--muted); font-size: 13px; }
.detail-summary { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); border-top: 8px solid var(--bg); border-bottom: 8px solid var(--bg); }
.detail-summary > div { padding: 14px 8px; text-align: center; }
.detail-summary > div + div { border-left: 1px solid var(--border); }
.detail-summary span { display: block; color: var(--muted); font-size: 12px; }
.detail-summary strong { display: block; margin-top: 5px; font-size: 21px; }
.detail-section { padding: 17px 18px 20px; border-bottom: 8px solid var(--bg); }
.detail-section h2 { margin: 0 0 11px; font-size: 16px; }
.section-note { margin: -4px 0 12px; color: var(--muted); font-size: 12px; }
.section-heading { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.detail-list-item { border-top: 1px solid var(--border); padding: 13px 0; }
.item-main, .bot-item, .collection-item { display: flex; align-items: center; gap: 10px; }
.item-icon { display: inline-flex; flex: 0 0 38px; align-items: center; justify-content: center; width: 38px; height: 38px; border-radius: 50%; background: color-mix(in srgb, var(--primary) 12%, var(--panel)); color: var(--primary); font-size: 14px; font-weight: 700; }
.item-icon--bot { background: color-mix(in srgb, var(--success) 12%, var(--panel)); color: var(--success); }
.item-icon--search { background: color-mix(in srgb, var(--warning) 12%, var(--panel)); color: var(--warning); }
.item-text { flex: 1 1 auto; min-width: 0; }
.item-text strong, .item-text span { display: block; overflow-wrap: anywhere; }
.item-text strong { font-size: 14px; }
.item-text span { margin-top: 3px; color: var(--muted); font-size: 12px; }
.item-main :deep(.el-tag), .bot-item :deep(.el-tag), .collection-item :deep(.el-tag) { flex: 0 0 auto; }
.item-detail { display: grid; gap: 3px; margin: 9px 0 8px 48px; color: var(--muted); font-size: 12px; }
.item-error, .item-text .item-error { color: var(--danger); overflow-wrap: anywhere; }
.task-item > :deep(.el-button) { margin-left: 48px; min-height: 40px; padding-inline: 14px; }
.channel-facts dl { margin: 0 0 16px; }
.channel-facts dl div { display: flex; justify-content: space-between; gap: 16px; padding: 10px 0; border-top: 1px solid var(--border); font-size: 13px; }
.channel-facts dt { flex: 0 0 auto; color: var(--muted); }
.channel-facts dd { margin: 0; text-align: right; overflow-wrap: anywhere; }
@media (min-width: 900px) { .channel-explorer { margin-top: 24px; border: 1px solid var(--border); border-radius: 12px; overflow: hidden; } }
@media (max-width: 420px) { .list-heading { padding: 18px 14px 12px; } .channel-row { padding: 9px 12px; gap: 10px; } .detail-section { padding-left: 14px; padding-right: 14px; } .detail-actions { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); } .detail-actions :deep(.el-button) { width: 100%; padding-left: 5px; padding-right: 5px; } }
</style>
