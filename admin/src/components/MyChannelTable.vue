<template>
  <div class="page">
    <ManagedChannelSyncDialog ref="managedSync" v-model:visible="managedSyncVisible" :request-actions="{ changed: refreshManagedChannels }" />
    <el-tabs v-model="currentTab" class="channel-tabs">
      <el-tab-pane v-for="tab in channelTabs" :key="tab.name" :name="tab.name" :label="tab.label">
        <div v-if="currentTab === tab.name" class="toolbar">
          <div class="actions">
            <el-input
              v-model="filters.keyword"
              placeholder="搜索名称 / 用户名或链接 / ID / 备注"
              :aria-label="disabledTab ? '搜索已停用频道' : '搜索我的频道'"
              clearable
            >
              <template #prefix>
                <el-icon><Search /></el-icon>
              </template>
            </el-input>
            <el-select
              v-model="filters.group_name"
              clearable
              filterable
              placeholder="分组"
              class="status-filter"
            >
              <el-option
                v-for="group in groupOptions"
                :key="group"
                :label="group"
                :value="group"
              />
            </el-select>
            <el-select v-if="!disabledTab" v-model="filters.status" clearable placeholder="状态" class="status-filter">
              <el-option label="正常" value="enabled" />
              <el-option label="待检测" value="pending" />
              <el-option label="异常" value="error" />
            </el-select>
            <el-select
              v-model="filters.collection_status"
              clearable
              placeholder="收录状态"
              class="status-filter"
            >
              <el-option v-for="label in ['已收录', '审核中', '未收录']" :key="label" :label="label" :value="label" />
            </el-select>
            <el-select v-model="filters.managed_account_id" clearable filterable placeholder="管理账号" aria-label="筛选管理账号" class="status-filter">
              <el-option v-for="account in managedAccounts" :key="account.id" :label="account.name" :value="account.id" />
            </el-select>
            <el-select v-model="filters.managed_role" clearable placeholder="账号身份" aria-label="筛选账号身份" class="status-filter">
              <el-option label="创建者" value="creator" />
              <el-option label="管理员" value="administrator" />
            </el-select>
            <request-button @click="refreshManagedChannels">
              <el-icon><Refresh /></el-icon>
              刷新
            </request-button>
            <request-button @click="resetFilters">重置筛选</request-button>
            <request-button v-if="!disabledTab" :disabled="loading || !filteredChannels.length" @click="batchCheck">
              <el-icon><Connection /></el-icon>
              批量检测 ({{ filteredChannels.length }})
            </request-button>
            <request-button v-if="!disabledTab" @click="openManagedSync">同步账号频道</request-button>
            <request-button v-if="!disabledTab" type="primary" @click="openCreate">
              <el-icon><Plus /></el-icon>
              新增频道
            </request-button>
          </div>
        </div>

        <section v-if="currentTab === tab.name" class="channel-results">
          <el-alert v-if="loadError" :title="loadError" type="error" show-icon :closable="false" class="channel-feedback" />
          <div v-loading="loading" class="channel-card-list" :aria-label="disabledTab ? '已停用频道列表' : '我的频道列表'">
            <el-empty v-if="!loading && !loadError && !filteredChannels.length" :description="emptyChannelText" />
            <article v-for="row in filteredChannels" :key="row.id" class="channel-card">
              <header class="channel-card__header">
                <div class="channel-card__identity">
                  <h3>{{ row.title || '未命名频道' }}</h3>
                  <CopyText v-if="row.username" :value="row.username" :text="row.username" tone="primary" />
                  <span v-else class="muted">未设置 username</span>
                </div>
                <el-tag :type="collectionStatusType(row.collection_status)">{{ row.collection_status || '未收录' }}</el-tag>
              </header>
              <div class="channel-card__summary">
                <span>成员数 <strong>{{ memberCountText(row) }}</strong></span>
                <span :class="['channel-state', row.status]">{{ channelLabels[row.status] || channelLabels.unknown }}</span>
                <el-tooltip :content="activityDescription(row)" placement="top">
                  <span tabindex="0" :class="{ 'stale-content': row.update_status === 'error' }">
                    {{ activityLabels[row.update_status] || activityLabels.unknown }}
                  </span>
                </el-tooltip>
                <ChannelTaskLink :channel="row" :open="() => openChannelSubmissionStatus(row, 'running')" />
              </div>
              <div v-if="row.collected_bots?.length" class="channel-card__collections">
                <div class="channel-card__pair channel-card__label">
                  <span>收录机器人 ID</span><span>提交账号</span>
                </div>
                <div v-for="record in row.collected_bots" :key="record.search_bot_id" class="channel-card__pair">
                  <CopyText :value="record.username ? botIdentifier(record) : record.search_bot_id" :text="botIdentifier(record)" tone="primary" />
                  <CopyText v-if="submitterIdentifier(record)" :value="submitterIdentifier(record)" tone="primary" />
                  <span v-else class="muted">{{ missingSubmitterLabel(record) }}</span>
                </div>
              </div>
              <div class="channel-card__details">
                <div class="channel-card__field channel-card__accounts">
                  <span class="channel-card__label">管理账号 / 身份</span>
                  <ChannelAccountRoles :members="row.managed_accounts" :status="row.managed_accounts_status" />
                </div>
                <div class="channel-card__field">
                  <span class="channel-card__label">创建人</span>
                  <CopyText v-if="row.can_view_creator && row.creator_username" :value="row.creator_username" :text="row.creator_username" tone="primary" />
                  <span v-else class="muted">-</span>
                </div>
                <div class="channel-card__field">
                  <span class="channel-card__label">分组</span><span>{{ row.group_name || '-' }}</span>
                </div>
                <div class="channel-card__field">
                  <span class="channel-card__label">分发机器人</span>
                  <CopyText v-if="botUsername(row)" :value="botUsername(row)" :text="botUsername(row)" tone="primary" />
                  <span v-else class="muted">-</span>
                </div>
                <div class="channel-card__field">
                  <span class="channel-card__label">投放状态</span><span>{{ row.delivery_status || '-' }}</span>
                </div>
                <div v-if="row.remark" class="channel-card__field channel-card__remark">
                  <span class="channel-card__label">备注</span><span>{{ row.remark }}</span>
                </div>
              </div>
              <footer class="channel-card__actions">
                <request-button v-if="disabledTab" size="small" type="primary" @click="toggle(row)">启用</request-button>
                <request-button v-else size="small" type="primary" @click="openChannelSubmit(row)">提交</request-button>
                <request-button size="small" type="info" plain @click="openChannelSubmissionStatus(row)">查看</request-button>
                <request-button size="small" @click="openEdit(row)"><el-icon><Edit /></el-icon>编辑</request-button>
                <request-button size="small" :loading="checkingId === row.id" @click="check(row)"><el-icon><Connection /></el-icon>检测</request-button>
                <request-button v-if="!disabledTab" size="small" @click="toggle(row)">停用</request-button>
                <request-button size="small" type="danger" plain @click="remove(row)"><el-icon><Delete /></el-icon>删除</request-button>
              </footer>
            </article>
          </div>
        </section>
      </el-tab-pane>

      <el-tab-pane label="克隆频道" name="sources">
        <div class="toolbar">
          <div class="actions">
            <el-input
              v-model="cloneFilters.keyword"
              placeholder="搜索频道名 / 链接 / 分组 / ID / 备注"
              aria-label="搜索克隆频道"
              clearable
            >
              <template #prefix>
                <el-icon><Search /></el-icon>
              </template>
            </el-input>
            <el-select
              v-model="cloneFilters.group_name"
              clearable
              filterable
              placeholder="分组"
              class="status-filter"
              @change="loadCloneChannels"
            >
              <el-option
                v-for="group in cloneGroupOptions"
                :key="group"
                :label="group"
                :value="group"
              />
            </el-select>
            <request-button @click="loadCloneChannels">
              <el-icon><Refresh /></el-icon>
              刷新
            </request-button>
            <request-button type="primary" @click="openCloneCreate">
              <el-icon><Plus /></el-icon>
              新增克隆频道
            </request-button>
          </div>
        </div>

        <el-card class="table-card">
          <el-table
            :data="filteredCloneChannels"
            v-loading="cloneLoading"
            border
            stripe
            height="492"
            :empty-text="cloneFilters.keyword.trim() ? '没有匹配的频道，请调整或清空搜索。' : '暂无克隆频道，请点击“新增克隆频道”添加源频道。'"
          >
            <el-table-column prop="title" label="频道名" min-width="170" show-overflow-tooltip />
            <el-table-column label="频道链接" min-width="220" show-overflow-tooltip>
              <template #default="{ row }">
                <CopyText v-if="row.channel_link" :value="row.channel_link" :text="row.channel_link" tone="primary" />
                <span v-else>-</span>
              </template>
            </el-table-column>
            <el-table-column prop="group_name" label="分组" min-width="120" show-overflow-tooltip />
            <el-table-column prop="channel_type" label="频道类型" min-width="120" show-overflow-tooltip />
            <el-table-column prop="remark" label="备注" min-width="180" show-overflow-tooltip />
            <el-table-column label="操作" width="150" fixed="right">
              <template #default="{ row }">
                <div class="row-actions">
                  <request-button size="small" @click="openCloneEdit(row)">
                    <el-icon><Edit /></el-icon>
                    编辑
                  </request-button>
                  <request-button size="small" type="danger" plain @click="removeClone(row)">
                    <el-icon><Delete /></el-icon>
                    删除
                  </request-button>
                </div>
              </template>
            </el-table-column>
          </el-table>
        </el-card>
      </el-tab-pane>

      <el-tab-pane label="机器人收录" name="collections">
        <SearchBotCollectionTable ref="collectionRef" @register="openChannelSubmit" @edit-record="openChannelSubmissionEdit" />
      </el-tab-pane>

      <el-tab-pane label="搜索机器人" name="search-bots">
        <SearchBotPanel
          ref="searchBotPanelRef"
          :accounts="accounts"
          :accounts-loading="accountsLoading"
          :request-actions="{ 'submission-changed': handleSubmissionChanged }"
        />
      </el-tab-pane>
    </el-tabs>

    <el-dialog
      v-model="submissionStatusDialogVisible"
      title="频道详情"
      width="min(1060px, calc(100vw - 24px))"
      append-to-body
      destroy-on-close
    >
      <div class="submission-dialog-heading">
        <div>
          <strong>{{ submissionStatusChannel?.title || submissionStatusChannel?.username || "当前频道" }}</strong>
          <span>{{ submissionStatusChannel?.username || submissionStatusChannel?.chat_id || "-" }}</span>
        </div>
        <el-tag
          :type="collectionStatusType(submissionStatusChannel?.collection_status)"
          size="small"
        >
          {{ submissionStatusChannel?.collection_status || "未收录" }}
        </el-tag>
      </div>

      <el-tabs v-model="detailTab" @tab-change="loadDetailTab">
        <el-tab-pane label="收录状态" name="submissions" />
        <el-tab-pane label="关联任务" name="tasks" />
      </el-tabs>
      <div v-if="detailTab === 'tasks'">
        <el-skeleton v-if="taskLoading && !taskLoadError" :rows="3" animated aria-label="正在加载关联任务" />
        <div v-else-if="taskLoadError" class="task-entry">
          <el-alert type="error" :title="taskLoadError" :closable="false" />
          <request-button @click="loadDetailTab('tasks')">重试</request-button>
        </div>
        <template v-else-if="overview">
          <div class="task-entry">
            <el-segmented v-model="taskScope" aria-label="任务范围" :options="[
              { label: '全部 ' + overview.tasks.length, value: 'all' },
              { label: '运行中 ' + runningTasks.length, value: 'running' },
            ]" />
            <template v-if="submissionStatusChannel.status !== 'disabled'">
              <request-button v-if="overview.permissions.listener_tasks" type="primary" plain @click="createForChannel('listener')">新增监听</request-button>
              <request-button v-if="overview.permissions.clone_tasks" type="primary" plain @click="createForChannel('clone')">新增克隆</request-button>
            </template>
          </div>
          <p v-if="!overview.permissions.clone_tasks || !overview.permissions.listener_tasks" class="task-permissions">
            {{ overview.permissions.clone_tasks || overview.permissions.listener_tasks ? '仅统计有权限查看的任务' : '当前账号无权查看任务' }}
          </p>
          <TableSearch v-model="taskKeyword" label="搜索关联任务" placeholder="搜索任务 / 源频道 / Bot" :count="filteredRelatedTasks.length" :total="scopedTasks.length" />
          <el-table class="channel-task-table" :data="filteredRelatedTasks" border stripe max-height="390" :empty-text="taskEmptyText">
            <el-table-column label="任务" :min-width="isNarrow ? 118 : 164" :show-overflow-tooltip="!isNarrow">
              <template #default="{ row }">
                <div :class="{ 'task-compact': isNarrow }">
                  {{ row.type === "clone" ? "克隆" : "监听" }} #{{ row.id }} · {{ row.name }}
                  <template v-if="isNarrow">
                    <span>{{ taskRoleText(row) }} · 已发 {{ row.sent_count }} 条</span>
                    <span>{{ row.bot_name || (row.bot_id ? '#' + row.bot_id : '按频道绑定') }}</span>
                    <StatusTag :status="row.runtime_status || row.status" :labels="taskLabels(row)" />
                  </template>
                </div>
              </template>
            </el-table-column>
            <el-table-column v-if="!isNarrow" label="频道角色" width="108" show-overflow-tooltip>
              <template #default="{ row }">{{ taskRoleText(row) }}</template>
            </el-table-column>
            <el-table-column v-if="!isNarrow" label="任务状态" width="108" align="center">
              <template #default="{ row }"><StatusTag :status="row.runtime_status || row.status" :labels="taskLabels(row)" /></template>
            </el-table-column>
            <el-table-column v-if="!isNarrow" label="累计发送" prop="sent_count" width="94" align="center" />
            <el-table-column v-if="!isNarrow" label="分发 Bot" min-width="108" show-overflow-tooltip>
              <template #default="{ row }">{{ row.bot_name || (row.bot_id ? '#' + row.bot_id : '按频道绑定') }}</template>
            </el-table-column>
            <el-table-column label="操作" width="108" fixed="right" align="center">
              <template #default="{ row }"><request-button size="small" @click="emit('open-task', row)">查看任务</request-button></template>
            </el-table-column>
          </el-table>
        </template>
      </div>
      <div v-else-if="submissionLoadError" class="task-entry">
        <el-alert type="error" :title="submissionLoadError" :closable="false" />
        <request-button @click="loadDetailTab('submissions')">重试</request-button>
      </div>
      <template v-else>
      <TableSearch v-model="submissionKeyword" label="搜索频道提交状态" placeholder="搜索机器人 / 提交账号 / 审核或收录状态" :count="filteredChannelSubmissions.length" :total="channelSubmissionRows.length" />
      <el-table
        v-loading="submissionStatusLoading"
        :data="filteredChannelSubmissions"
        border
        stripe
        max-height="420"
        :empty-text="submissionKeyword.trim() ? '没有匹配的提交记录，请调整或清空搜索。' : '该频道暂无搜索机器人提交记录'"
      >
        <el-table-column label="搜索机器人" min-width="220" show-overflow-tooltip>
          <template #default="{ row }">
            <div class="submission-bot-cell">
              <span>{{ row.search_bot_name || "未命名机器人" }}</span>
              <CopyText
                v-if="row.search_bot_username"
                :value="row.search_bot_username"
                :text="row.search_bot_username"
                tone="primary"
              />
              <small>{{ formatDateTime(row.updated_at || row.last_checked_at) }}</small>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="提交账号" min-width="155" show-overflow-tooltip>
          <template #default="{ row }">{{ submissionAccountLabel(row) }}</template>
        </el-table-column>
        <el-table-column label="提交进度" min-width="350">
          <template #default="{ row }">
            <div class="submission-status-strip">
              <span>执行 <el-tag :type="submissionStatusType(row.submit_status)" size="small">{{ submissionStatusLabel(row.submit_status) }}</el-tag></span>
              <span>审核 <el-tag :type="submissionStatusType(row.review_status)" size="small">{{ submissionStatusLabel(row.review_status) }}</el-tag></span>
              <span>收录 <el-tag :type="submissionStatusType(row.collection_status)" size="small">{{ submissionStatusLabel(row.collection_status) }}</el-tag></span>
              <span>拉黑 <el-tag :type="submissionStatusType(row.block_status)" size="small">{{ submissionStatusLabel(row.block_status) }}</el-tag></span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="Telegram 实际权限" min-width="205" show-overflow-tooltip>
          <template #default="{ row }">
            <div class="submission-permission-cell">
              <el-tag :type="permissionVerificationType(row.permission_status)" size="small">{{ permissionVerificationLabel(row.permission_status) }}</el-tag>
              <span>{{ submissionPermissionSummary(effectiveSubmissionRights(row)) }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="190" fixed="right" align="center">
          <template #default="{ row }">
            <div class="row-actions">
              <request-button size="small" type="primary" plain @click="openChannelSubmissionEdit(row)">更新状态</request-button>
              <request-button size="small" @click="openChannelPermissionEdit(row)">调整权限</request-button>
            </div>
          </template>
        </el-table-column>
        <template #empty>
          <el-empty
            :description="submissionKeyword.trim() ? '没有匹配的提交记录，请调整或清空搜索。' : submissionStatusChannel?.group_name
              ? '该频道还没有搜索机器人提交记录'
              : '该频道未设置分组，完善分组后才能提交到搜索机器人'"
          >
            <request-button
              type="primary"
              :disabled="submissionStatusChannel?.status === 'disabled'"
              @click="submitFromStatusDialog"
            >
              {{ submissionStatusChannel?.group_name ? "提交到搜索机器人" : "先设置频道分组" }}
            </request-button>
          </el-empty>
        </template>
      </el-table>
      </template>

      <template #footer>
        <request-button type="primary" @click="submissionStatusDialogVisible = false">关闭</request-button>
      </template>
    </el-dialog>

    <el-dialog v-model="dialogVisible" :title="editing?.id ? '编辑频道' : '新增频道'" width="min(720px, calc(100vw - 24px))" top="5vh" class="channel-edit-dialog">
      <el-descriptions :column="isNarrow ? 1 : 2" border>
        <el-descriptions-item label="频道名称">
          <el-input v-model="form.title" class="description-field" placeholder="可留空，保存后自动读取频道名称" />
        </el-descriptions-item>
        <el-descriptions-item label="状态">
          <el-select v-model="form.status" class="description-field">
            <el-option label="正常" value="enabled" />
            <el-option label="已停用" value="disabled" />
            <el-option label="异常" value="error" />
          </el-select>
        </el-descriptions-item>
        <el-descriptions-item label="username">
          <el-input
            v-model="form.username"
            class="description-field"
            placeholder="@channel_username 或 https://t.me/channel_username"
            @blur="normalizeChannelUsername"
          />
        </el-descriptions-item>
        <el-descriptions-item label="chat_id">
          <el-input v-model="form.chat_id" class="description-field" placeholder="-100xxxxxxxxxx；留空将自动读取" />
        </el-descriptions-item>
        <el-descriptions-item label="频道类型">
          <el-input v-model="form.channel_type" class="description-field" placeholder="可留空，保存后自动识别" />
        </el-descriptions-item>
        <el-descriptions-item label="分组">
          <el-input v-model="form.group_name" class="description-field" placeholder="例如：北京" />
        </el-descriptions-item>
        <el-descriptions-item label="绑定 Bot">
          <BotSelect v-model="form.bot_id" :bots="props.bots" class="description-field" placeholder="选择用于分发和检测的 Bot" />
        </el-descriptions-item>
        <el-descriptions-item label="最后检测">{{ formatDateTime(editing?.last_check_at) }}</el-descriptions-item>
        <el-descriptions-item label="投放状态">
          <el-input v-model="form.delivery_status" class="description-field" placeholder="例如：投放中 / 暂停 / 待投放" />
        </el-descriptions-item>
        <el-descriptions-item label="收录状态">
          <div class="readonly-field">
            <el-input v-model="form.collection_status" class="description-field" disabled />
          </div>
        </el-descriptions-item>
        <el-descriptions-item v-if="editing?.id" label="更新状态">
          <StatusTag :status="editing.update_status || 'unknown'" />
        </el-descriptions-item>
        <el-descriptions-item v-if="editing?.id" label="频道上次更新时间">
          {{ editing.last_content_at ? formatDateTime(editing.last_content_at) : '未知，尚未获取内容时间' }}
        </el-descriptions-item>
        <el-descriptions-item v-if="editing?.id" label="收录审核信息" :span="2">
          <p class="activity-help">以下为只读信息，展示各次提交记录的当前审核结果。</p>
          <div v-if="editReviewLoading && !editReviewError" role="status">正在加载收录审核信息…</div>
          <div v-else-if="editReviewError" role="alert">
            <el-alert :title="editReviewError" type="error" :closable="false" show-icon />
            <request-button text type="primary" @click="loadEditReviews(editing.id)">重新加载</request-button>
          </div>
          <dl v-else class="review-details">
            <template v-for="group in reviewGroups" :key="group.status">
              <dt>{{ group.label }}（{{ group.rows.length }}）</dt>
              <dd v-if="!group.rows.length">暂无{{ group.label }}记录</dd>
              <dd v-for="record in group.rows" :key="record.id">
                <strong>{{ record.search_bot_name || '搜索机器人' }} {{ record.search_bot_username }}</strong>
                <span>提交时间：{{ formatUtcDateTime(record.submitted_at) }}</span>
                <span>结果更新时间：{{ formatUtcDateTime(record.last_checked_at || record.updated_at) }}</span>
                <span>提交账号：{{ submissionAccountLabel(record) }}</span>
                <span v-if="record.last_error">记录信息：{{ record.last_error }}</span>
                <span v-else-if="group.status === 'rejected'">未记录拒绝原因</span>
              </dd>
            </template>
          </dl>
        </el-descriptions-item>
        <el-descriptions-item label="克隆状态" :span="2">{{ editing?.clone_status || "-" }}</el-descriptions-item>
        <el-descriptions-item label="成员数">{{ formatMemberCount(editing) }}</el-descriptions-item>
        <el-descriptions-item label="频道创建者">{{ formatCreator(editing) }}</el-descriptions-item>
        <el-descriptions-item label="权限" :span="2">
          <div class="detail-tags">
            <el-tag size="small" :type="editing?.bot_is_member ? 'success' : 'danger'">在频道 {{ yesNo(editing?.bot_is_member) }}</el-tag>
            <el-tag size="small" :type="editing?.bot_is_admin ? 'success' : 'info'">管理员 {{ yesNo(editing?.bot_is_admin) }}</el-tag>
            <el-tag size="small" :type="editing?.can_post_messages ? 'success' : 'warning'">发帖 {{ yesNo(editing?.can_post_messages) }}</el-tag>
            <el-tag size="small" :type="editing?.can_edit_messages ? 'success' : 'info'">编辑 {{ yesNo(editing?.can_edit_messages) }}</el-tag>
            <el-tag size="small" :type="editing?.can_delete_messages ? 'success' : 'info'">删除 {{ yesNo(editing?.can_delete_messages) }}</el-tag>
            <el-tag size="small" :type="editing?.can_manage_topics ? 'success' : 'info'">话题 {{ yesNo(editing?.can_manage_topics) }}</el-tag>
          </div>
        </el-descriptions-item>
        <el-descriptions-item label="查看能力" :span="2">
          <div class="detail-tags">
            <el-tag size="small" :type="editing?.can_view_member_count ? 'success' : 'warning'">频道人数 {{ editing?.can_view_member_count ? "可查看" : "不可查看" }}</el-tag>
            <el-tag size="small" :type="editing?.can_view_creator ? 'success' : 'warning'">频道创建者 {{ editing?.can_view_creator ? "可查看" : "不可查看" }}</el-tag>
          </div>
        </el-descriptions-item>
        <el-descriptions-item label="备注" :span="2">
          <el-input v-model="form.remark" class="description-field" type="textarea" :rows="3" placeholder="运营备注，可选" />
        </el-descriptions-item>
        <el-descriptions-item label="最近错误" :span="2">{{ editing?.last_error || "-" }}</el-descriptions-item>
      </el-descriptions>
      <template #footer>
        <request-button @click="dialogVisible = false">取消</request-button>
        <request-button type="primary" :loading="saving" @click="save">保存并检测</request-button>
      </template>
    </el-dialog>

    <el-dialog v-model="cloneDialogVisible" :title="cloneEditing?.id ? '编辑克隆频道' : '新增克隆频道'" width="620px">
      <el-form label-width="110px">
        <el-form-item label="频道名">
          <el-input v-model="cloneForm.title" placeholder="例如：上海新闻源" />
        </el-form-item>
        <el-form-item label="频道链接" required>
          <el-input v-model="cloneForm.channel_link" placeholder="@source_channel / https://t.me/source_channel" />
        </el-form-item>
        <el-form-item label="分组">
          <el-input v-model="cloneForm.group_name" placeholder="例如：上海" />
        </el-form-item>
        <el-form-item label="频道类型">
          <el-input v-model="cloneForm.channel_type" placeholder="例如：新闻 / 房产 / 招聘" />
        </el-form-item>
        <el-form-item label="备注">
          <el-input v-model="cloneForm.remark" type="textarea" :rows="3" placeholder="源频道备注，可选" />
        </el-form-item>
      </el-form>
      <template #footer>
        <request-button @click="cloneDialogVisible = false">取消</request-button>
        <request-button type="primary" :loading="cloneSaving" @click="saveClone">保存</request-button>
      </template>
    </el-dialog>

    <el-dialog v-model="checkDialogVisible" title="频道检测信息" width="720px">
      <el-descriptions v-if="checkInfo" :column="2" border>
        <el-descriptions-item label="频道名称">{{ checkInfo.title || "-" }}</el-descriptions-item>
        <el-descriptions-item label="状态">
          <StatusTag :status="checkInfo.status" />
        </el-descriptions-item>
        <el-descriptions-item label="username">{{ checkInfo.username || "-" }}</el-descriptions-item>
        <el-descriptions-item label="chat_id">{{ checkInfo.chat_id || "-" }}</el-descriptions-item>
        <el-descriptions-item label="频道类型">{{ checkInfo.channel_type || "-" }}</el-descriptions-item>
        <el-descriptions-item label="分组">{{ checkInfo.group_name || "-" }}</el-descriptions-item>
        <el-descriptions-item label="绑定 Bot">{{ botUsername(checkInfo) || "-" }}</el-descriptions-item>
        <el-descriptions-item label="最后检测">{{ formatDateTime(checkInfo.last_check_at) }}</el-descriptions-item>
        <el-descriptions-item label="投放状态">{{ checkInfo.delivery_status || "-" }}</el-descriptions-item>
        <el-descriptions-item label="收录状态">{{ checkInfo.collection_status || "-" }}</el-descriptions-item>
        <el-descriptions-item label="克隆状态" :span="2">{{ checkInfo.clone_status || "-" }}</el-descriptions-item>
        <el-descriptions-item label="成员数">{{ formatMemberCount(checkInfo) }}</el-descriptions-item>
        <el-descriptions-item label="频道创建者">{{ formatCreator(checkInfo) }}</el-descriptions-item>
        <el-descriptions-item label="权限" :span="2">
          <div class="detail-tags">
            <el-tag size="small" :type="checkInfo.bot_is_member ? 'success' : 'danger'">在频道 {{ yesNo(checkInfo.bot_is_member) }}</el-tag>
            <el-tag size="small" :type="checkInfo.bot_is_admin ? 'success' : 'info'">管理员 {{ yesNo(checkInfo.bot_is_admin) }}</el-tag>
            <el-tag size="small" :type="checkInfo.can_post_messages ? 'success' : 'warning'">发帖 {{ yesNo(checkInfo.can_post_messages) }}</el-tag>
            <el-tag size="small" :type="checkInfo.can_edit_messages ? 'success' : 'info'">编辑 {{ yesNo(checkInfo.can_edit_messages) }}</el-tag>
            <el-tag size="small" :type="checkInfo.can_delete_messages ? 'success' : 'info'">删除 {{ yesNo(checkInfo.can_delete_messages) }}</el-tag>
            <el-tag size="small" :type="checkInfo.can_manage_topics ? 'success' : 'info'">话题 {{ yesNo(checkInfo.can_manage_topics) }}</el-tag>
          </div>
        </el-descriptions-item>
        <el-descriptions-item label="查看能力" :span="2">
          <div class="detail-tags">
            <el-tag size="small" :type="checkInfo.can_view_member_count ? 'success' : 'warning'">频道人数 {{ checkInfo.can_view_member_count ? "可查看" : "不可查看" }}</el-tag>
            <el-tag size="small" :type="checkInfo.can_view_creator ? 'success' : 'warning'">频道创建者 {{ checkInfo.can_view_creator ? "可查看" : "不可查看" }}</el-tag>
          </div>
        </el-descriptions-item>
        <el-descriptions-item label="最近错误" :span="2">{{ checkInfo.last_error || "-" }}</el-descriptions-item>
      </el-descriptions>
      <template #footer>
        <request-button type="primary" @click="checkDialogVisible = false">关闭</request-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { useRequestEmit } from '../../../frontend-shared/requestActions.mjs'
import { activityLabels, botIdentifier, channelLabels, channelsForTab, collectionSearchValues, memberCountText, missingSubmitterLabel, runningChannelTasks, submitterIdentifier, taskRoleText } from '../../../frontend-shared/channelCard.mjs'
import ChannelTaskLink from '../../../frontend-shared/ChannelTaskLink.vue'

import { computed, onMounted, onUnmounted, reactive, ref } from "vue"
import { ElMessage, ElMessageBox } from "element-plus"
import {
  Connection,
  Delete,
  Edit,
  Plus,
  Refresh,
  Search,
} from "@element-plus/icons-vue"
import {
  batchCheckMyChannels,
  checkMyChannel,
  createCloneChannel,
  createMyChannel,
  deleteCloneChannel,
  deleteMyChannel,
  getCloneChannels,
  getMyChannels,
  getChannelOverview,
  getManagedChannelDiscovery,
  getSearchBotSubmissions,
  updateCloneChannel,
  updateMyChannel,
} from "../api/myChannels"
import BotSelect from "./BotSelect.vue"
import ChannelAccountRoles from "./ChannelAccountRoles.vue"
import ManagedChannelSyncDialog from "./ManagedChannelSyncDialog.vue"
import CopyText from "./CopyText.vue"
import StatusTag from "./StatusTag.vue"
import SearchBotPanel from "./SearchBotPanel.vue"
import SearchBotCollectionTable from "./SearchBotCollectionTable.vue"
import { searchRows } from "../utils/search"

const props = defineProps({
  initialChannelId: Number,
  requestActions: { type: Object, default: () => ({}) },
  bots: {
    type: Array,
    default: () => [],
  },
  accounts: {
    type: Array,
    default: () => [],
  },
  accountsLoading: {
    type: Boolean,
    default: false,
  },
  activeTab: {
    type: String,
    default: "targets",
  },
})

const rawEmit = defineEmits(["update:active-tab", "create-task", "open-task"])
const emit = useRequestEmit(rawEmit, props)
const currentTab = computed({
  get: () => props.activeTab,
  set: (value) => emit("update:active-tab", value),
})
const channels = ref([])
const managedAccounts = ref([])
const managedSyncVisible = ref(false)
const managedSync = ref(null)
function openManagedSync() {
  managedSyncVisible.value = true
  return managedSync.value.open()
}
const cloneChannels = ref([])
const dialogVisible = ref(false)
const cloneDialogVisible = ref(false)
const editing = ref(null)
const cloneEditing = ref(null)
const loading = ref(false)
const loadError = ref("")
const isNarrow = ref(window.innerWidth < 768)
const editReviewLoading = ref(false)
const editReviewError = ref("")
const editReviewRows = ref([])
let editReviewRequest = 0
const reviewGroups = computed(() => [
  { status: "approved", label: "收录通过信息" },
  { status: "rejected", label: "收录被拒信息" },
].map((group) => ({ ...group, rows: editReviewRows.value.filter((row) => row.review_status === group.status) })))
function updateViewport() { isNarrow.value = window.innerWidth < 768 }
onMounted(() => window.addEventListener("resize", updateViewport))
onUnmounted(() => window.removeEventListener("resize", updateViewport))
const cloneLoading = ref(false)
const saving = ref(false)
const cloneSaving = ref(false)
const checkingId = ref(null)
const collectionRef = ref(null)
const searchBotPanelRef = ref(null)
const checkDialogVisible = ref(false)
const checkInfo = ref(null)
const submissionStatusDialogVisible = ref(false)
const submissionStatusLoading = ref(false)
const submissionStatusChannel = ref(null)
const channelSubmissionRows = ref([])
const channelTabs = [
  { name: "targets", label: "我的频道" },
  { name: "disabled", label: "已停用" },
]
const disabledTab = computed(() => currentTab.value === "disabled")
const tabChannels = computed(() => channelsForTab(channels.value, disabledTab.value))
const filteredChannels = computed(() => {
  const { keyword, group_name, status, collection_status, managed_account_id, managed_role } = filters.value
  const matches = tabChannels.value.filter(row =>
    (!group_name || row.group_name?.trim() === group_name) &&
    (!status || row.status === status) &&
    (!collection_status || row.collection_status === collection_status) &&
    ((!managed_account_id && !managed_role) || row.managed_accounts?.some(member =>
      (!managed_account_id || member.account_id === managed_account_id) &&
      (!managed_role || member.role === managed_role),
    )),
  )
  return searchRows(matches, keyword, "channels", row => [botUsername(row), ...collectionSearchValues(row)])
})
const emptyChannelText = computed(() => {
  if (Object.values(filters.value).some(Boolean)) return "没有匹配的频道，请调整或重置筛选。"
  return disabledTab.value ? "暂无已停用频道" : "暂无频道，请点击“新增频道”添加你的目标频道。"
})
const filteredCloneChannels = computed(() => searchRows(cloneChannels.value, cloneFilters.keyword, ['id', 'title', 'username', 'channel_link', 'group_name', 'channel_type', 'remark']))
const detailTab = ref("submissions")
const overview = ref(null)
const taskLoadError = ref("")
const submissionLoadError = ref("")
const taskLoading = ref(false)
const taskScope = ref("all")
let detailRequest = 0
const taskKeyword = ref("")
const runningTasks = computed(() => runningChannelTasks(overview.value))
const scopedTasks = computed(() => taskScope.value === "running" ? runningTasks.value : overview.value?.tasks || [])
const filteredRelatedTasks = computed(() => searchRows(scopedTasks.value, taskKeyword.value, "tasks", row => [row.bot_name, row.runtime_label]))
const taskEmptyText = computed(() => taskKeyword.value.trim() ? "没有匹配的关联任务"
  : taskScope.value === "running" ? "该频道暂无运行中的任务" : "暂无可查看的关联任务")
function taskLabels(row) {
  return row.runtime_label ? { [row.runtime_status]: row.runtime_label } : {}
}
const submissionKeyword = ref("")
const filteredChannelSubmissions = computed(() => searchRows(channelSubmissionRows.value, submissionKeyword.value, "submissions"))
const emptyFilters = () => ({
  managed_account_id: null,
  managed_role: "",
  keyword: "",
  group_name: "",
  status: "",
  collection_status: "",
})
const tabFilters = reactive({ targets: emptyFilters(), disabled: emptyFilters() })
const filters = computed(() => disabledTab.value ? tabFilters.disabled : tabFilters.targets)
const cloneFilters = reactive({
  keyword: "",
  group_name: "",
})
const form = reactive(emptyForm())
const cloneForm = reactive(emptyCloneForm())

const groupOptions = computed(() => uniqueGroups(tabChannels.value))
const cloneGroupOptions = computed(() => uniqueGroups(cloneChannels.value))

onMounted(async () => {
  await Promise.all([refreshManagedChannels(), loadCloneChannels()])
  if (!props.initialChannelId || loadError.value && !channels.value.length) return
  const row = channels.value.find(channel => channel.id === props.initialChannelId)
  if (!row) return ElMessage.warning("频道不存在或已无权查看")
  await openEdit(row)
})

async function refreshManagedChannels() {
  await load()
  try {
    const { data } = await getManagedChannelDiscovery()
    managedAccounts.value = data.accounts || []
  } catch (error) {
    loadError.value ||= readError(error, "管理账号加载失败，请重试")
  }
}

function resetFilters() {
  Object.assign(filters.value, emptyFilters())
}

function emptyForm() {
  return {
    title: "",
    username: "",
    chat_id: "",
    channel_type: "",
    group_name: "",
    bot_id: null,
    status: "enabled",
    delivery_status: "",
    collection_status: "",
    remark: "",
    tags: "[]",
  }
}

function emptyCloneForm() {
  return {
    title: "",
    channel_link: "",
    group_name: "",
    channel_type: "",
    remark: "",
  }
}

function uniqueGroups(list) {
  return Array.from(new Set(
    list
      .map((item) => String(item.group_name || "").trim())
      .filter(Boolean),
  )).sort((a, b) => a.localeCompare(b, "zh-Hans-CN"))
}

let channelRequest = 0
async function load() {
  const request = ++channelRequest
  loading.value = true
  loadError.value = ""
  try {
    const res = await getMyChannels()
    if (request !== channelRequest) return
    channels.value = res.data.items || []
  } catch (error) {
    if (request !== channelRequest) return
    if (error.response?.status === 403) channels.value = []
    loadError.value = readError(error, "加载频道失败，请点击刷新重试")
  } finally {
    if (request === channelRequest) loading.value = false
  }
}

async function loadCloneChannels() {
  cloneLoading.value = true
  try {
    const res = await getCloneChannels({ ...cloneFilters, keyword: "" })
    cloneChannels.value = res.data.items || []
  } finally {
    cloneLoading.value = false
  }
}

function openChannelSubmit(row, bot = null) {
  if (!searchBotPanelRef.value) {
    ElMessage.error("提交功能初始化失败，请刷新页面后重试")
    return
  }

  return searchBotPanelRef.value.openSubmitForChannel(row, bot)
}

function openChannelSubmissionStatus(row, scope = "all") {
  taskLoadError.value = submissionLoadError.value = ""
  taskKeyword.value = ""
  taskScope.value = scope
  detailTab.value = scope === "running" ? "tasks" : "submissions"
  overview.value = null
  submissionKeyword.value = ""
  submissionStatusChannel.value = row
  channelSubmissionRows.value = []
  submissionStatusDialogVisible.value = true
  return loadDetailTab(detailTab.value)
}

async function loadDetailTab(tab) {
  const request = ++detailRequest
  const row = submissionStatusChannel.value
  const tasks = tab === "tasks"
  taskLoading.value = tasks
  submissionStatusLoading.value = !tasks
  try {
    const { data } = tasks ? await getChannelOverview(row.id) : await getSearchBotSubmissions({ my_channel_id: row.id })
    if (request !== detailRequest) return
    if (tasks) {
      taskLoadError.value = ""
      overview.value = data
      row.running_task_count = data.permissions.listener_tasks || data.permissions.clone_tasks ? runningTasks.value.length : null
    } else {
      submissionLoadError.value = ""
      channelSubmissionRows.value = data.items || []
    }
  } catch (error) {
    if (request !== detailRequest) return
    if (tasks) taskLoadError.value = readError(error, "加载关联任务失败")
    else submissionLoadError.value = readError(error, "加载频道提交状态失败")
  } finally {
    if (request === detailRequest) taskLoading.value = submissionStatusLoading.value = false
  }
}

function createForChannel(type) {
  const row = submissionStatusChannel.value
  const target = row.username || row.chat_id
  if (!target) return ElMessage.warning("请先完善频道用户名或 chat_id")
  submissionStatusDialogVisible.value = false
  return emit("create-task", type, target)
}

function submitFromStatusDialog() {
  const channel = submissionStatusChannel.value
  submissionStatusDialogVisible.value = false
  if (!channel) return
  if (!channel.group_name) {
    ElMessage.warning("请先设置频道分组，再提交到搜索机器人")
    return openEdit(channel)
  }
  return openChannelSubmit(channel)
}

function openChannelSubmissionEdit(row) {
  if (!searchBotPanelRef.value) {
    ElMessage.error("状态更新功能初始化失败，请刷新页面后重试")
    return
  }
  submissionStatusDialogVisible.value = false
  searchBotPanelRef.value.openSubmissionEdit(row)
}

function openChannelPermissionEdit(row) {
  if (!searchBotPanelRef.value) {
    ElMessage.error("权限调整功能初始化失败，请刷新页面后重试")
    return
  }
  submissionStatusDialogVisible.value = false
  searchBotPanelRef.value.openPermissionEdit(row)
}

async function handleSubmissionChanged() {
  await Promise.all([load(), collectionRef.value?.loadAll()])
}

function submissionPermissionSummary(rights) {
  const labels = {
    post_messages: "发布消息",
    edit_messages: "编辑消息",
    delete_messages: "删除消息",
    pin_messages: "置顶消息",
    change_info: "修改频道信息",
    invite_users: "邀请用户",
    ban_users: "管理用户",
    manage_call: "管理视频聊天",
    manage_topics: "管理话题",
    add_admins: "添加管理员",
    anonymous: "匿名管理",
    post_stories: "发布动态",
    edit_stories: "编辑动态",
    delete_stories: "删除动态",
    manage_direct_messages: "管理频道私信",
    manage_ranks: "管理管理员头衔",
  }
  const selected = Object.entries(rights || {})
    .filter(([, enabled]) => enabled)
    .map(([key]) => labels[key] || key)
  return selected.length ? selected.join("、") : "最小权限"
}

function submissionAccountLabel(row) {
  if (row.account_name) return `${row.account_name}（系统账号）`
  if (row.account_id) return `系统账号 #${row.account_id}`
  if (row.manual_account_id) return `账号 ID ${row.manual_account_id}`
  return "-"
}

function effectiveSubmissionRights(row) {
  const actual = row?.applied_admin_rights
  return actual && Object.keys(actual).length ? actual : (row?.admin_rights || {})
}

function permissionVerificationLabel(status) {
  return ({
    pending: "待应用",
    applying: "应用中",
    applied: "已验证",
    mismatch: "不一致",
    failed: "应用失败",
    unverified: "人工登记",
  })[status] || "未验证"
}

function permissionVerificationType(status) {
  if (status === "applied") return "success"
  if (["mismatch", "failed"].includes(status)) return "danger"
  if (["pending", "applying"].includes(status)) return "warning"
  return "info"
}

function submissionOverallState(row) {
  if (row.block_status === "blocked") return { label: "已拉黑", type: "danger" }
  if (row.collection_status === "collected") return { label: "已收录", type: "success" }
  if (row.submit_status === "failed") return { label: "提交失败", type: "danger" }
  if (row.review_status === "reviewing") return { label: "审核中", type: "warning" }
  if (row.review_status === "pending") return { label: "待审核", type: "warning" }
  if (row.review_status === "rejected") return { label: "已拒绝", type: "danger" }
  if (row.collection_status === "not_collected") return { label: "未收录", type: "info" }
  if (row.review_status === "approved") return { label: "已通过", type: "success" }
  if (row.submit_status === "submitting") return { label: "提交中", type: "warning" }
  if (row.submit_status === "success") return { label: "已提交", type: "info" }
  if (row.submit_status === "manual") return { label: "手动登记", type: "info" }
  return { label: "状态未知", type: "info" }
}

function collectionStatusType(status) {
  if (status === "已收录") return "success"
  if (status === "审核中") return "warning"
  return "info"
}

function submissionStatusLabel(status) {
  return ({
    queued: "排队中",
    submitting: "提交中",
    success: "已提交",
    manual: "手动登记",
    failed: "提交失败",
    unknown: "未知",
    pending: "待审核",
    reviewing: "审核中",
    approved: "已通过",
    rejected: "已拒绝",
    collected: "已收录",
    not_collected: "未收录",
    normal: "正常",
    blocked: "已拉黑",
  })[status] || status || "未知"
}

function submissionStatusType(status) {
  if (["success", "approved", "collected", "normal"].includes(status)) return "success"
  if (["failed", "rejected", "blocked"].includes(status)) return "danger"
  if (["queued", "submitting", "pending", "reviewing"].includes(status)) return "warning"
  return "info"
}

function openCreate() {
  editReviewRequest += 1
  editing.value = null
  Object.assign(form, emptyForm())
  dialogVisible.value = true
}

function openEdit(row) {
  editing.value = row
  editReviewError.value = ""
  Object.assign(form, {
    title: row.title || "",
    username: row.username || "",
    chat_id: row.chat_id || "",
    channel_type: row.channel_type || "",
    group_name: row.group_name || "",
    bot_id: row.bot_id || null,
    status: row.status || "enabled",
    delivery_status: row.delivery_status || "",
    collection_status: row.collection_status || "",
    remark: row.remark || "",
    tags: row.tags || "[]",
  })
  dialogVisible.value = true
  return loadEditReviews(row.id)
}

async function loadEditReviews(channelId) {
  const request = ++editReviewRequest
  editReviewRows.value = []
  editReviewLoading.value = true
  try {
    const res = await getSearchBotSubmissions({ my_channel_id: channelId })
    if (request !== editReviewRequest) return
    editReviewRows.value = res.data.items || []
    editReviewError.value = ""
  } catch (error) {
    if (request === editReviewRequest) editReviewError.value = readError(error, "加载收录审核信息失败")
  } finally {
    if (request === editReviewRequest) editReviewLoading.value = false
  }
}

function activityDescription(row) {
  if (!row.last_content_at) return "尚未获取内容时间，请使用可访问频道的在线用户号进行检测"
  return `${row.update_status === 'error' ? '超过 5 天未更新；' : ''}上次更新：${formatDateTime(row.last_content_at)}`
}

function formatUtcDateTime(value) {
  if (!value) return "-"
  const text = String(value).trim().replace(" ", "T")
  return formatDateTime(/(?:Z|[+-]\d{2}:\d{2})$/i.test(text) ? text : `${text}Z`)
}

function openCloneCreate() {
  cloneEditing.value = null
  Object.assign(cloneForm, emptyCloneForm())
  cloneDialogVisible.value = true
}

function openCloneEdit(row) {
  cloneEditing.value = row
  Object.assign(cloneForm, {
    title: row.title || "",
    channel_link: row.channel_link || "",
    group_name: row.group_name || "",
    channel_type: row.channel_type || "",
    remark: row.remark || "",
  })
  cloneDialogVisible.value = true
}

async function save() {
  normalizeChannelUsername()

  if (!form.username && !form.chat_id) {
    ElMessage.error("username 和 chat_id 至少填写一个")
    return
  }

  if (editing.value && editing.value.status !== "disabled" && form.status === "disabled") {
    if (!await confirmDisable(editing.value)) return
  }
  saving.value = true
  try {
    let res
    if (editing.value?.id) {
      res = await updateMyChannel(editing.value.id, form)
    } else {
      res = await createMyChannel(form)
    }

    dialogVisible.value = false
    await load()
    if (res?.data?.auto_check_ok) {
      ElMessage.success("频道已保存并完成检测，空白信息已自动补全")
    } else {
      ElMessage.warning(`频道已保存，但自动检测失败：${res?.data?.auto_check_message || "请检查 Bot 和频道权限"}`)
    }
  } catch (error) {
    ElMessage.error(readError(error, "保存频道失败"))
  } finally {
    saving.value = false
  }
}

function normalizeChannelUsername() {
  const value = String(form.username || "").trim()
  if (!value) return

  const linkMatch = value.match(/^(?:https?:\/\/)?t\.me\/([^/?#]+)/i)
  const username = linkMatch?.[1] || value.replace(/^@/, "")
  if (!username || username.startsWith("+") || ["c", "joinchat"].includes(username.toLowerCase())) return

  form.username = `@${username.toLowerCase()}`
}

async function saveClone() {
  if (!cloneForm.channel_link.trim()) {
    ElMessage.error("频道链接不能为空")
    return
  }

  cloneSaving.value = true
  try {
    if (cloneEditing.value?.id) {
      await updateCloneChannel(cloneEditing.value.id, cloneForm)
      ElMessage.success("克隆频道已保存")
    } else {
      await createCloneChannel(cloneForm)
      ElMessage.success("克隆频道已添加")
    }

    cloneDialogVisible.value = false
    await loadCloneChannels()
  } catch (error) {
    ElMessage.error(readError(error, "保存克隆频道失败"))
  } finally {
    cloneSaving.value = false
  }
}

async function check(row) {
  checkingId.value = row.id
  try {
    const res = await checkMyChannel(row.id)
    checkInfo.value = res.data.item || row
    checkDialogVisible.value = true
    if (res.data.ok) {
      ElMessage.success("检测完成")
    } else {
      ElMessage.warning(res.data.message || "检测失败")
    }
    await load()
  } finally {
    checkingId.value = null
  }
}

async function batchCheck() {
  const ids = filteredChannels.value.map(item => item.id)
  if (!ids.length) return
  const { data } = await batchCheckMyChannels(ids)
  const failed = data.items.filter(item => item.status === "error").length
  if (failed) ElMessage.warning("已检测 " + data.items.length + " 个频道，异常 " + failed + " 个")
  else ElMessage.success("已检测 " + data.items.length + " 个频道")
  await load()
}

async function toggle(row) {
  const enabling = row.status === "disabled"
  if (!enabling && !await confirmDisable(row)) return
  const { data } = await updateMyChannel(row.id, { status: enabling ? "enabled" : "disabled" })
  if (data.ok === false) throw new Error(data.message || "频道状态更新失败")
  if (enabling && data.auto_check_ok === false) {
    ElMessage.warning(`已移回我的频道，但检测失败：${data.auto_check_message || "请检查 Bot 权限"}`)
  } else {
    ElMessage.success(enabling ? "频道已启用，已移回我的频道" : "频道已移至已停用")
  }
  await load()
}

function confirmDisable(row) {
  return ElMessageBox.confirm(
    `确定停用“${row.title || row.username || row.chat_id}”？后续分发会跳过此目标，其他目标不受影响。`,
    "停用频道",
    { type: "warning", confirmButtonText: "停用", cancelButtonText: "取消" },
  ).then(() => true, () => false)
}

async function remove(row) {
  await ElMessageBox.confirm(
    "确定删除这个频道？删除后无法恢复。",
    "确认删除",
    { type: "warning" },
  )
  const { data } = await deleteMyChannel(row.id)
  if (!data.ok) throw new Error(data.message || "频道删除失败")
  ElMessage.success("频道已删除")
  await load()
}

async function removeClone(row) {
  await ElMessageBox.confirm(
    "确定删除这个克隆频道？已有克隆任务里的源频道字段不会被删除。",
    "确认删除",
    { type: "warning" },
  )
  await deleteCloneChannel(row.id)
  ElMessage.success("克隆频道已删除")
  await loadCloneChannels()
}

function botUsername(rowOrBotId) {
  const row = typeof rowOrBotId === "object"
    ? rowOrBotId
    : channels.value.find((channel) => Number(channel.bot_id) === Number(rowOrBotId))
  const botId = typeof rowOrBotId === "object" ? rowOrBotId?.bot_id : rowOrBotId

  if (row?.bot_username) {
    const username = String(row.bot_username).trim()
    return username.startsWith("@") ? username : `@${username}`
  }

  if (row?.bot_link) {
    const match = String(row.bot_link).trim().match(/t\.me\/([^/?#]+)/i)
    if (match) return `@${match[1]}`
  }

  const bot = props.bots.find((item) => Number(item.id) === Number(botId))

  if (!bot) {
    return row?.bot_name || (botId ? `#${botId}` : "")
  }

  const username = String(bot.username || "").trim()

  if (username) {
    return username.startsWith("@") ? username : `@${username}`
  }

  const link = String(bot.bot_link || "").trim()
  const match = link.match(/t\.me\/([^/?#]+)/i)

  return match ? `@${match[1]}` : ""
}

function formatDateTime(value) {
  if (!value) {
    return "-"
  }

  const text = String(value).trim()
  const normalized = text.includes("T") ? text : text.replace(" ", "T")
  const date = new Date(normalized)

  if (Number.isNaN(date.getTime())) {
    return text.replace("T", " ").slice(0, 19)
  }

  const pad = (number) => String(number).padStart(2, "0")
  return [
    date.getFullYear(),
    pad(date.getMonth() + 1),
    pad(date.getDate()),
  ].join("-") + " " + [
    pad(date.getHours()),
    pad(date.getMinutes()),
    pad(date.getSeconds()),
  ].join(":")
}

function yesNo(value) {
  return value ? "是" : "否"
}

function formatMemberCount(row) {
  if (!row || !row.can_view_member_count) {
    return "不可查看"
  }

  return row.member_count === null || row.member_count === undefined
    ? "不可查看"
    : String(row.member_count)
}

function formatCreator(row) {
  if (!row || !row.can_view_creator) {
    return "不可查看"
  }

  const username = row.creator_username || ""
  const name = row.creator_name || ""
  const userId = row.creator_user_id || ""
  const parts = [name, username, userId ? `ID：${userId}` : ""].filter(Boolean)

  return parts.length ? parts.join(" / ") : "不可查看"
}

function readError(error, fallback) {
  return error?.response?.data?.detail
    || error?.response?.data?.message
    || error?.message
    || fallback
}
</script>

<style scoped>
.task-entry { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-bottom: 12px; }
.task-entry .el-segmented { margin-right: auto; }
.task-entry :deep(.el-button) { margin: 0; }
.task-permissions, .task-compact > span { color: var(--el-text-color-regular); font-size: 12px; }
.task-compact { display: grid; grid-template-columns: minmax(0, 1fr); justify-items: start; gap: 4px; overflow-wrap: anywhere; white-space: normal; }
.task-compact > span { max-width: 100%; }
.submission-dialog-heading strong { overflow-wrap: anywhere; }
.channel-card__summary :deep(.channel-task-link) { margin-left: auto; }
.page {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}

.channel-tabs {
  padding: 0 2px;
}

.actions {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  justify-content: flex-end;
  flex-wrap: wrap;
}

.actions .el-input {
  width: 320px;
}

.status-filter {
  width: 150px;
}

.table-card {
  margin-top: 12px;
  border-radius: 8px;
  border: 1px solid #e5e7eb;
}

.channel-results { margin-top: 14px; }
.channel-card-list { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 480px), 1fr)); gap: 12px; min-height: 120px; }
.channel-card-list > .el-empty { grid-column: 1 / -1; }
.channel-card { display: flex; flex-direction: column; min-width: 0; padding: 16px; border: 1px solid var(--el-border-color-light); border-radius: 8px; background: var(--el-bg-color); }
.channel-card__header { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.channel-card__header > .el-tag { flex: none; }
.channel-card__identity { display: grid; grid-template-columns: minmax(0, 1fr); gap: 6px; min-width: 0; }
.channel-card__identity h3 { margin: 0; color: var(--el-text-color-primary); font-size: 16px; line-height: 1.45; overflow-wrap: anywhere; }
.channel-card :deep(.copy-text) { justify-self: start; min-width: 0; font-size: 14px; line-height: 1.45; padding: 2px 0; border: 0; border-radius: 3px; }
.channel-card :deep(.copy-text--primary) { color: var(--el-color-primary-dark-2); }
.channel-card :deep(.copy-text span) { white-space: normal; overflow-wrap: anywhere; }
.channel-card__summary { display: flex; flex-wrap: wrap; align-items: baseline; gap: 6px 18px; margin-top: 10px; padding-bottom: 12px; border-bottom: 1px solid var(--el-border-color-lighter); font-size: 13px; color: var(--el-text-color-regular); }
.channel-card__summary strong { margin-left: 4px; font-size: 15px; color: var(--el-text-color-primary); font-variant-numeric: tabular-nums; }
.channel-state::before { content: ""; display: inline-block; width: 6px; height: 6px; margin: 0 6px 2px 0; background: var(--el-color-info); border-radius: 50%; }
.channel-state.enabled::before { background: var(--el-color-success); }
.channel-state.error::before { background: var(--el-color-danger); }
.channel-state.error, .stale-content { color: var(--el-color-danger-dark-2); }
.channel-card__collections { display: grid; gap: 4px; padding: 12px 0; border-bottom: 1px solid var(--el-border-color-lighter); }
.channel-card__pair, .channel-card__details { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); column-gap: 16px; }
.channel-card__pair { align-items: center; }
.channel-card__details { row-gap: 10px; padding: 12px 0; }
.channel-card__field { display: grid; grid-template-columns: minmax(0, 1fr); align-content: start; gap: 4px; min-width: 0; overflow-wrap: anywhere; font-size: 14px; }
.channel-card__label { color: var(--el-text-color-regular); font-size: 13px; }
.channel-card__accounts { grid-column: 1 / -1; }
.channel-card__remark { grid-column: 1 / -1; }
.muted { color: var(--el-text-color-placeholder); }
.channel-card__actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: auto; padding-top: 12px; border-top: 1px solid var(--el-border-color-lighter); }
.channel-card__actions :deep(.el-button) { margin: 0; min-height: 28px; }
.channel-card__actions :deep(.el-button--danger) { margin-left: auto; }

.row-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: nowrap;
  white-space: nowrap;
}

.row-actions .el-button {
  margin-left: 0;
}

.submission-dialog-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 14px;
}

.submission-dialog-heading > div,
.submission-bot-cell,
.readonly-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.submission-dialog-heading span,
.readonly-field > span {
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 1.5;
}

.submission-bot-cell {
  gap: 2px;
}

.submission-bot-cell small {
  color: var(--el-text-color-secondary);
  font-size: 12px;
}

.submission-status-strip {
  display: flex;
  align-items: center;
  gap: 8px;
  white-space: nowrap;
}

.submission-status-strip > span {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
}

.submission-permission-cell {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  white-space: nowrap;
}

.submission-permission-cell > span {
  overflow: hidden;
  text-overflow: ellipsis;
}

.detail-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.description-field {
  width: 100%;
}

.channel-feedback { margin-bottom: 12px; }
.review-details { margin: 0; overflow-wrap: anywhere; }
.review-details dt { font-weight: 600; margin: 12px 0 6px; }
.review-details dd { margin: 0 0 10px; }
.review-details dd span { display: block; color: var(--el-text-color-regular); }
.channel-edit-dialog :deep(.el-descriptions__table) { table-layout: fixed; }
.channel-edit-dialog :deep(.el-descriptions__label) { width: 112px; }
.channel-edit-dialog :deep(.el-descriptions__content) { overflow-wrap: anywhere; }
:global(.channel-edit-dialog .el-dialog__body) { max-height: min(70vh, 720px); overflow: auto; }

@media (max-width: 900px) {
  .toolbar {
    align-items: stretch;
    flex-direction: column;
  }

  .actions {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    justify-content: stretch;
  }

  .actions .el-input,
  .status-filter {
    width: 100%;
  }
  .actions > .el-input { grid-column: 1 / -1; }
  .actions :deep(.el-button) { margin: 0; padding: 0 6px; }
  .channel-card__actions :deep(.el-button) { min-height: 40px; }
}

@media (min-width: 521px) and (max-width: 900px) {
  .actions > .el-button:last-child { grid-column: 1 / -1; }
}

@media (max-width: 900px) {
  .channel-task-table :deep(.el-button) { min-height: 40px; }
}
@media (max-width: 520px) {
  .task-entry .el-segmented { width: 100%; min-height: 40px; }
  .task-entry :deep(.el-button) { flex: 1; min-height: 40px; }
  .actions { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .channel-card { padding: 12px; }
  .channel-card__summary { column-gap: 10px; }
  .channel-card__summary :deep(.channel-task-link) { margin-left: 0; }
  .channel-card__pair, .channel-card__details { column-gap: 10px; }
  .channel-card__details { grid-template-columns: minmax(0, 2fr) minmax(0, 1fr); }
  .channel-card__actions { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .channel-card__actions :deep(.el-button) { margin: 0; }
  .detail-tags {
    gap: 4px;
  }
}
</style>
