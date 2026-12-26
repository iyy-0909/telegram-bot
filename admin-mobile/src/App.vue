<template>
  <div v-if="!authReady" class="auth-bootstrap" role="status" aria-live="polite">
    <el-icon class="is-loading"><Loading /></el-icon>
    <span>正在确认账号权限…</span>
  </div>

  <section
    v-else-if="authenticated && !currentUser"
    class="auth-bootstrap auth-bootstrap--error"
    aria-live="polite"
  >
    <el-alert
      type="error"
      show-icon
      :closable="false"
      title="暂时无法读取账号权限"
      :description="authLoadError || '请检查网络后重试。你的登录状态仍已保留。'"
    />
    <div class="auth-bootstrap__actions">
      <request-button type="primary" :loading="permissionRefreshing" @click="retryAuthBootstrap">重新加载</request-button>
      <request-button @click="logoutCurrentUser">退出登录</request-button>
    </div>
  </section>

  <AuthPanel v-else-if="!authenticated" :request-actions="{ 'authenticated': handleAuthSuccess }" />

  <MobileLayout
    v-else
    :active="isTaskPage ? 'tasks' : activeTab"
    :nav-keys="availableTaskTabs.length ? [...mobileNavKeys, 'tasks'] : mobileNavKeys"
    :preview-channel="previewChannel"
    :section-title="activeTab === 'more' ? moreTitle : ''"
    :user="currentUser"
    :refresh-disabled="!canRefreshActive"
    :detail-title="activeTab === 'channels' && selectedChannelId ? '频道详情' : activeTab === 'inbox' ? inboxHeader.title : ''"
    :detail-subtitle="activeTab === 'inbox' ? inboxHeader.subtitle : ''"
    :request-actions="{ 'change': changeTab, 'refresh': loadActive, 'logout': logoutCurrentUser, 'back': handleLayoutBack }"


  >
    <TaskTypePicker v-if="pickerRequested && availableTaskTabs.length" ref="taskPicker" :key="currentUser.id"
      :tabs="availableTaskTabs" :create="createByType" mobile />
    <div v-if="activeTab === 'home'" class="page">
      <OperationsOverview class="section" mobile :dashboard="dashboard" :error="dashboardError"
        :health="hasFeature(currentUser, 'dashboard') ? getDistributionHealth : null"
        :loading="loading.home" :refresh="loadActive" :reload="loadHome" :open="openDashboardSection" />
      <OperationsInbox class="section" :can-create-task="!!availableTaskTabs.length" :api="operationsApi" :open="openOperation" :revision="operationsRevision" />
    </div>

    <TaskWorkspace v-else-if="isTaskPage" :active="activeTab" :tabs="availableTaskTabs"
      :select="openTaskList" mobile>
      <div v-if="activeTab === 'listeners'" class="task-section">
        <TaskListToolbar v-model="listenerView" label="监听任务" :create="() => createByType('listeners')"
          mobile @change="changeTaskView('listener', $event)" />
        <ListPage
          v-if="listenerView === 'tasks'"
          title="监听任务"
          placeholder="搜索任务或频道"
          empty-title="暂无监听任务"
          :keyword="keyword.listeners"
          :items="filteredListeners"
          :loading="loading.listeners"
          @update:keyword="keyword.listeners = $event"
        >
          <template #default="{ item }">
            <TaskCard
              :key="item.id"
              :title="item.name || `监听任务 #${item.id}`"
              :subtitle="'目标频道 · ' + channelLine(item.target_channels)"
              :summary="item.last_received_at ? '最近监听 ' + formatListenerTime(item.last_received_at) : ''"
              :status="item.runtime_status || item.status"
              :status-label="item.runtime_label"
              :enabled="item.enabled"
              :meta="[
                ['任务 ID', item.id],
                ['源频道', item.source_channel],
                ['启用状态', enabledLabel(item.enabled)],
                ['最近动作', compactText(item.latest_event?.message || item.last_action || item.recent_action)],
                ['账号 / Bot', `${compactText(item.account_name || item.account_id)} / ${compactText(item.bot_name || item.bot_id || '按频道绑定')}`],
                ['只监听内容', channelLine(item.listen_required_keywords)],
                ['过滤词', channelLine(item.blocked_keywords)],
                ['删除联系方式', item.remove_contact_lines ? '是' : '否'],
                ['移除二维码图片', item.filter_qr_code ? '是' : '否'],
                ['移除聊天记录图片', item.filter_chat_screenshot ? '是' : '否'],
                ['视频去水印', item.video_watermark?.enabled ? (item.video_watermark.mode === 'manual' ? '手动框选' : '自动识别') : '关闭'],
                ['最后错误', compactText(item.last_error)],
              ]"
            >
              <template #quick>
                <request-button text @click="openEdit('listener', item)">编辑</request-button>
                <request-button text :type="item.enabled ? 'danger' : 'primary'" :disabled="item.runtime_status === 'waiting_clone'" @click="toggleListener(item)">
                  {{ item.enabled ? "停止" : "启动" }}
                </request-button>
              </template>
              <request-button size="small" plain :loading="catchupCheckingId === item.id" :disabled="!item.enabled || item.runtime_status === 'account_error' || catchupBusy" @click="openCatchup(item.id)">补齐</request-button>
              <request-button size="small" type="danger" plain @click="removeItem('listener', item)">删除</request-button>
            </TaskCard>
          </template>
        </ListPage>
        <div v-else class="page task-log-page">
          <TaskHistoryQuery type="listener" :tasks="listeners" :fetch-events="getListenerSendEvents" v-slot="{ rows }">
            <div class="card-list log-list">
              <LogCard v-for="item in rows" :key="item.id" :item="item" type="listener" />
            </div>
          </TaskHistoryQuery>
        </div>
      </div>

      <div v-else-if="activeTab === 'clones'" class="task-section">
        <TaskListToolbar v-model="cloneView" label="多条克隆" :create="() => createByType('clones')"
          mobile @change="changeTaskView('clone', $event)" />
        <ListPage
          v-if="cloneView === 'tasks'"
          title="多条克隆"
          placeholder="搜索任务或频道"
          empty-title="暂无多条克隆"
          :keyword="keyword.clones"
          :items="filteredClones"
          :loading="loading.clones"
          @update:keyword="keyword.clones = $event"
        >
          <template #default="{ item }">
            <TaskCard
              :key="item.id"
              :title="item.name || `多条克隆 #${item.id}`"
              :subtitle="'目标频道 · ' + channelLine(item.target_channels)"
              :summary="[item.enabled === false && '已停用，编辑启用后可启动', item.last_message_id && '处理至源消息 #' + item.last_message_id].filter(Boolean).join(' · ')"
              :status="item.status"
              :status-label="cloneStateLabels[item.status] || item.status"
              :enabled="item.enabled"
              :meta="[
                ['任务 ID', item.id],
                ['源频道', item.source_channel],
                ['启用状态', enabledLabel(item.enabled)],
                ['完成后监听', item.handoff ? [item.handoff.id && '#' + item.handoff.id, item.handoff.label, item.handoff.detail !== item.handoff.label && item.handoff.detail].filter(Boolean).join(' · ') : item.enable_listener ? '已设置' : '关闭'],
                ['日期与节日', item.filter_dates_holidays ? '跳过整条' : '不过滤'],
                ['最近动作', compactText(item.last_action || item.recent_action)],
                ['账号 / Bot', `${compactText(item.account_name || item.account_id)} / ${compactText(item.bot_name || item.bot_id || '按频道绑定')}`],
                ['过滤词', channelLine(item.blocked_keywords)],
                ['删除联系方式', item.remove_contact_lines ? '是' : '否'],
                ['移除二维码图片', item.filter_qr_code ? '是' : '否'],
                ['移除聊天记录图片', item.filter_chat_screenshot ? '是' : '否'],
                ['视频去水印', item.video_watermark?.enabled ? (item.video_watermark.mode === 'manual' ? '手动框选' : '自动识别') : '关闭'],
                ['最后错误', compactText(item.last_error)],
              ]"
            >
              <template #quick>
                <request-button text @click="openEdit('clone', item)">编辑</request-button>
                <request-button v-if="!item.worker_running" text type="primary" :disabled="item.enabled === false"
                  @click="runAction(() => item.status === 'paused' ? resumeCloneTask(item.id) : startCloneTask(item.id), '已启动多条克隆', loadClones)">
                  {{ cloneStartLabel(item.status) }}
                </request-button>
                <template v-else>
                  <request-button text type="primary" @click="runAction(() => pauseCloneTask(item.id), '已请求暂停', loadClones)">暂停</request-button>
                  <request-button text type="danger" @click="runAction(() => stopCloneTask(item.id), '已请求停止', loadClones)">停止</request-button>
                </template>
              </template>
              <request-button size="small" type="danger" plain :disabled="item.worker_running" @click="removeItem('clone', item)">删除</request-button>
            </TaskCard>
          </template>
        </ListPage>
        <div v-else class="page task-log-page">
          <TaskHistoryQuery type="clone" :tasks="clones" :fetch-events="getCloneSendEvents"
            :review-receipt="reviewCloneReceipt" v-slot="{ rows }">
            <div class="card-list log-list">
              <LogCard v-for="item in rows" :key="item.id" :item="item" type="clone" />
            </div>
          </TaskHistoryQuery>
        </div>
      </div>

      <ScheduledTasks v-else-if="activeTab === 'schedules'" ref="scheduledPage" :key="currentUser.id"
        :api="scheduledTasks" :can-clone="hasFeature(currentUser, 'clone_tasks')"
        :douyin-api="hasFeature(currentUser, 'ai_settings') ? aiPromptsApi : null" class="page" mobile />
    </TaskWorkspace>

    <div v-else-if="activeTab === 'channels'" class="channel-section">
      <el-tabs v-if="!selectedChannelId" v-model="channelView" stretch class="channel-view-tabs">
        <el-tab-pane label="我的频道" name="channels" />
        <el-tab-pane label="已停用" name="disabled" />
        <el-tab-pane label="机器人收录" name="collections" />
        <el-tab-pane label="搜索机器人" name="search-bots" />
      </el-tabs>
      <MobileChannelExplorer
        v-if="selectedChannelId || channelView === 'channels' || channelView === 'disabled'"
        :key="channelView"
        :disabled-tab="channelView === 'disabled'"
        :can-create-task="!!availableTaskTabs.length"
        :toggle-status="toggleChannelStatus"
        :channels="channels"
        :total="channelPaging.total"
        :has-more="hasMoreChannels"
        :load-more="loadMoreChannels"
        :filter="channelFilters[channelView]"
        @update:filter="channelFilters[channelView] = $event"
        :keyword="keyword[channelView]"
        :loading="channelLoading"
        :list-error="channelListError"
        :selected-id="selectedChannelId"
        :overview="channelOverview"
        :overview-loading="channelOverviewLoading"
        :overview-error="channelOverviewError"
        @update:keyword="keyword[channelView] = $event"
        :request-actions="{
          'retry-list': () => loadChannels(),
          open: openChannel,
          retry: loadChannelOverview,
          create: () => openCreate('channel'),
          'batch-check': batchCheckChannels,
          edit: channel => openEdit('channel', channel),
          check: checkChannel,
          submit: openChannelSubmit,
          submissions: openChannelSubmissionStatus,
          delete: channel => removeItem('channel', channel),
          'open-task': openChannelTask,
          'create-task': openTaskPicker,
        }"
      />
      <MobileSearchBots
        ref="searchBotPanelRef"
        :key="currentUser.id + ':' + searchPanelRevision"
        :page-visible="channelView === 'search-bots'"
        :request-actions="{ 'submission-changed': refreshChannelData }"
      />
      <MobileSearchBotCollections ref="collectionPanel" v-if="channelView === 'collections'" />
    </div>

    <MobileAccountInbox
      v-else-if="activeTab === 'inbox'"
      ref="accountInboxRef"
      :accounts="accounts"
      :drafts="inboxDrafts"
      :initial-account-id="inboxAccountId"
      :accounts-loading="loading.accounts"
      :request-actions="{ 'reload-accounts': () => loadAccounts() }"
      @account-change="inboxAccountId = $event"
      @conversation-change="onInboxConversation"
    />

    <UsageGuide v-else-if="morePage === 'guide'" class="page" mobile
      :admin="currentUser.role === 'admin'" :allowed-menus="Object.keys(guideRoutes)"
      :content-processing-enabled="currentUser.role === 'admin' || currentUser.plan_tier === 'paid'"
      :can-notify="hasFeature(currentUser, 'notifications')"
      :request-actions="{ navigate: navigateFromGuide }" />

    <template v-else-if="morePage === 'access' && currentUser.role === 'user'">
      <div v-if="currentUser.available === false || !featureKeys.length" class="page">
        <request-button plain @click="selectMorePage('guide')">查看使用教程</request-button>
      </div>
      <MyPlan
        ref="planPage" :key="currentUser.id" :user="currentUser" :api="myPlan"
        v-model:focus-feature="planFocus"
        mobile @updated="syncPlan"
      />
    </template>
    <MobileAccessOverview
      v-else-if="morePage === 'access'"
      :user="currentUser"
      :refreshing="permissionRefreshing"
      :request-actions="{ 'refresh': refreshAccessAndData, 'logout': logoutCurrentUser }"

    />

    <MobileBotBindings v-else-if="morePage === 'bindings' && hasFeature(currentUser, 'bots') && !hasFeature(currentUser, 'channels')"
      :key="currentUser.id" ref="bindingsPage" />

    <MobileControlAlerts
      v-else-if="morePage === 'alerts'"
      :request-actions="{ 'back': ($event) => (morePage = 'menu'), 'open-task': openTaskFromAlert }"

    />

    <MorePage
      v-else
      :page="morePage"
      :settings-panel="initialSettingsPanel"
      :bots="filteredBots"
      :support-bots="filteredSupportBots"
      :templates="filteredTemplates"
      :accounts="accounts"
      :can-notify="hasFeature(currentUser, 'notifications')"
      :default-account-setting-id="defaultAccountSettingId"
      :settings="sendSettings"
      :ai-settings="aiSettings"
      :loading="loading"
      :keyword="keyword"
      :allowed-features="featureKeys"
      :previews="previews"
      :is-admin="currentUser?.role === 'admin'"
      :request-actions="{ 'select': selectMorePage, 'update-keyword': updateKeyword, 'edit': openEdit, 'delete': removeItem, 'test-bot': testBotAction, 'manage-profile': openBotProfile, 'test-support': testSupportAction, 'toggle-account': toggleAccount, 'set-default-account': setDefaultAccount, 'toggle-bot': toggleBot, 'toggle-support': toggleSupportBot, 'toggle-template': toggleTemplate, 'save-settings': saveMobileSendSettings, 'save-ai-settings': saveMobileAiSettings, 'create': openCreate, 'login-account': openAccountLogin }"















    />

    <el-drawer
      v-model="editVisible"
      class="form-sheet"
      direction="btt"
      size="88%"
      :title="editTitle"
      :before-close="closeEditor"
      :class="{ 'task-sheet': editingTask }"
      destroy-on-close
    >
      <MobileTaskEditor
        v-if="editingTask"
        ref="taskEditor"
        :preloaded="taskPreload"
        :key="editType + ':' + (editForm.id || 'create')"
        :type="editType" :form="editForm" :initial="initialTask" :original-seconds="originalSeconds"
        :sections="formSections(editType, !editForm.id, editForm)"
        :has-default="accounts.some(item => item.enabled && item.is_default)"
        :can-pick-channels="hasFeature(currentUser, 'channels')"
        :save="saveEdit" :cancel="closeEditor" :saving="saving" :dirty="taskDirty" :save-error="taskSaveError"
      >
        <template #default="{ field }"><TaskField :field="field" /></template>
        <template #summary="{ prompts }"><TaskSummary :prompts="prompts" /></template>
      </MobileTaskEditor>
      <EditForm
        v-else
        :type="editType"
        :form="editForm"
        :saving="saving"
        :bots="bots"
        :accounts="accounts"
        :templates="templates"
        :uploading="uploadingMedia"
        :request-actions="{ 'cancel': ($event) => (editVisible = false), 'save': saveEdit, 'upload-media': uploadWelcomeMedia, 'clear-media': welcomeUpload.clear }"



      />
    </el-drawer>

    <el-drawer
      v-model="accountLoginVisible"
      class="form-sheet"
      direction="btt"
      size="88%"
      title="账号登录"
      destroy-on-close
    >
      <AccountLoginForm
        :account="accountLoginTarget"
        :request-actions="{ 'cancel': () => (accountLoginVisible = false), 'success': handleAccountLoginSuccess }"
      />
    </el-drawer>

    <el-drawer
      v-model="botProfileVisible"
      class="form-sheet"
      direction="btt"
      size="90%"
      :title="`Telegram 公开资料${botProfileTarget?.name ? ` · ${botProfileTarget.name}` : ''}`"
      destroy-on-close
    >
      <MobileBotProfileEditor :bot="botProfileTarget" :visible="botProfileVisible" />
    </el-drawer>

    <el-drawer
      v-model="detailVisible"
      class="form-sheet"
      direction="btt"
      size="72%"
      title="详情"
    >
      <pre class="detail-text">{{ detailText }}</pre>
    </el-drawer>

    <ListenerCatchupDialog v-if="catchupRequested && activeTab === 'listeners'" ref="catchupDialog" :check="checkListenerCatchup" :enqueue="catchupListenerTask" />

  </MobileLayout>
</template>

<script setup>
import { lazyView, prefetchEditor, prepareEditor, useLazyPage } from "../../frontend-shared/lazyView.mjs"
import { createSupportUpload } from "../../frontend-shared/supportUpload.mjs"
import { autoUsesProvider, promptLabel, providerProfiles, selectedProfile } from "../../frontend-shared/aiProviders.mjs"
const PostLinkOptions = lazyView(() => import("../../frontend-shared/PostLinkOptions.vue"))
import { linkFallback, linkSummary, postLinkConfig } from '../../frontend-shared/linkRules.mjs'
import { searchAccounts } from "../../frontend-shared/accountNotifications.mjs"
import { confirmAccountChange } from "../../frontend-shared/accountImpact.mjs"
import { paidPreviews } from "../../frontend-shared/paidFeatures.mjs"
import { preloadOptions, taskName, needsSubscriptionCheck, listenerChanges, listenerDraftChanges, reviewListenerEdit, cloneStartLabel, taskChannels, normalizeChannelInput, findListenerChannelConflict } from "../../frontend-shared/taskSetup.mjs"
import { taskAiValues, taskConfig } from "./utils/taskEdit.mjs"
import { ruleEntries, templateItems } from "./utils/templateItems.mjs"
import { requireSavedItem, requireDeletedItem } from "../../frontend-shared/formResult.mjs"
import { receptionLabels, supportBotLabel, supportIdentityDraft, supportIdentityError, supportPayload, supportReception, supportSwitchNotice } from "../../frontend-shared/supportIdentity.mjs"
const loadTaskEditor = () => import("./components/MobileTaskEditor.vue")
const loadControls = () => import("./editControls.mjs")
const MobileTaskEditor = lazyView(loadTaskEditor)
import { useAccountLogin } from "../../frontend-shared/useAccountLogin.mjs"
import { useRequestEmit } from '../../frontend-shared/requestActions.mjs'
const TelegramEditor = lazyView(() => import("../../frontend-shared/TelegramEditor.vue"))

import { computed, defineComponent, h, nextTick, onMounted, onUnmounted, provide, reactive, ref, resolveComponent, watch } from "vue"
import { ElAlert, ElIcon, ElInput, ElMessage, ElMessageBox, ElSkeleton, ElTag } from "element-plus"
import { ArrowDownBold, ArrowUpBold, Loading } from "@element-plus/icons-vue"
import MobileLayout from "./components/MobileLayout.vue"
import TaskListToolbar from "../../frontend-shared/TaskListToolbar.vue"
const TaskHistoryQuery = lazyView(() => import("../../frontend-shared/TaskHistoryQuery.vue"))
import OperationsOverview from "../../frontend-shared/OperationsOverview.vue"
import OperationsInbox from "../../frontend-shared/OperationsInbox.vue"
const MobileChannelExplorer = lazyView(() => import("./components/MobileChannelExplorer.vue"))
import StatusPill from "./components/StatusPill.vue"
import EmptyState from "./components/EmptyState.vue"
const MobileSearchBotCollections = lazyView(() => import("./components/MobileSearchBotCollections.vue"))
const MobileSettingsPage = lazyView(() => import("./components/MobileSettingsPage.vue"))
const MobileBotBindings = lazyView(() => import("./components/MobileBotBindings.vue"))
const MobileControlAlerts = lazyView(() => import("./components/MobileControlAlerts.vue"))
const NotificationPanel = lazyView(() => import("../../frontend-shared/NotificationPanel.vue"))
const [TaskTypePicker, pickerReady] = useLazyPage(() => import("../../frontend-shared/TaskTypePicker.vue"))
const pickerRequested = ref(false)
import TaskWorkspace from "../../frontend-shared/TaskWorkspace.vue"
import { normalizeTaskKey, taskTabs } from "../../frontend-shared/taskWorkspace.mjs"
const GreetingEditor = lazyView(() => import("../../frontend-shared/GreetingEditor.vue"))
import { greetingDrafts, greetingPayload } from "../../frontend-shared/greetings.mjs"
const MobileBotProfileEditor = lazyView(() => import("./components/MobileBotProfileEditor.vue"))
const UsageGuide = lazyView(() => import("../../frontend-shared/UsageGuide.vue"))
const MobileAccessOverview = lazyView(() => import("./components/MobileAccessOverview.vue"))
const MyPlan = lazyView(() => import("../../frontend-shared/MyPlan.vue"))
import { myPlan } from "./api"
import { disconnectPushDevice } from "./utils/inboxPush"
const AuthPanel = lazyView(() => import("./components/AuthPanel.vue"))
import {
  getErrorMessage,
  getSessionGeneration,
  getToken,
  isCanceledRequest,
  isCurrentSession,
  SESSION_INVALIDATED_EVENT,
  SESSION_STORAGE_CHANGED_EVENT,
  setToken,
} from "./api/client"
import {
  notifications,
  aiPromptsApi,
  scheduledTasks,
  catchupListenerTask,
  checkListenerCatchup,
  checkListenerSourceSubscription,
  checkMyChannel,
  batchCheckMyChannels,
  createAccount,
  createBot,
  createCloneTask,
  createContentTemplate,
  createContentTemplateRule,
  createListenerTask,
  createMyChannel,
  createSupportBot,
  deleteAccount,
  deleteBot,
  deleteCloneTask,
  deleteContentTemplate,
  deleteContentTemplateRule,
  deleteListenerTask,
  deleteMyChannel,
  deleteSupportBot,
  getAccountOptions,
  getAccountImpact,
  getAccounts,
  getBots,
  getBotOptions,
  getCloneTasks,
  getCloneSendEvents,
  reviewCloneReceipt,
  getContentTemplates,
  getContentTemplateRules,
  getCurrentUser,
  getListenerTasks,
  getListenerSendEvents,
  getChannelPage,
  getChannelOptions,
  getAiPrompts,
  getMyChannelOverview,
  getRuntimeDashboard, getDistributionHealth, getOperations, checkTaskDelivery,
  getAiSettings,
  getSendSettings,
  getSupportBots,
  logoutUser,
  pauseCloneTask,
  resumeCloneTask,
  startCloneTask,
  startAccountLogin,
  startListenerTask,
  stopCloneTask,
  stopListenerTask,
  testBot,
  testSupportBotItem,
  uploadSupportMedia,
  uploadPhraseMedia,
  updateAccount,
  updateBot,
  updateCloneTask,
  updateContentTemplate,
  updateContentTemplateRule,
  updateSendSettings,
  updateAiSettings,
  updateListenerTask,
  updateMyChannel,
  updateSupportBot,
  verifyAccountLogin,
} from "./api"
import {
  compactText,
  enabledLabel,
  formatDate,
  formatListenerTime,
} from "./utils/format"
import { searchLabel, searchRows } from "./utils/search"
import { useChannelPages } from "../../frontend-shared/useChannelPages.mjs"
import { runningChannelTasks } from "../../frontend-shared/channelCard.mjs"
import { hasAnyFeature, hasFeature, userFeatureKeys } from "./utils/access"

const authenticated = ref(Boolean(getToken()))
const authReady = ref(false)
const authLoadError = ref("")
const currentUser = ref(null)
const planPage = ref(null)
const scheduledPage = ref(null)
const bindingsPage = ref(null)
const planFocus = ref("")
const previews = computed(() => paidPreviews(currentUser.value))
const previewChannel = computed(() => previews.value.some(feature => feature.key === "channels"))
const permissionRefreshing = ref(false)
const featureKeys = computed(() => currentUser.value?.available === false ? [] : userFeatureKeys(currentUser.value))
const mobileNavKeys = computed(() => {
  const items = []
  if (hasFeature(currentUser.value, "dashboard")) items.push("home")
  if (hasFeature(currentUser.value, "scheduled_tasks")) items.push("schedules")
  if (hasFeature(currentUser.value, "clone_tasks")) items.push("clones")
  if (hasFeature(currentUser.value, "listener_tasks")) items.push("listeners")
  if (hasFeature(currentUser.value, "channels")) items.push("channels")
  if (hasFeature(currentUser.value, "accounts")) items.push("inbox")
  items.push("more")
  return items
})

const MORE_PAGE_FEATURES = {
  alerts: ["alerts"],
  bindings: ["bots"],
  bots: ["bots"],
  support: ["support"],
  settings: ["system_settings", "ai_settings"],
  accounts: ["accounts"],
}
const initialQuery = new URLSearchParams(window.location.search)
const initialChannelId = Number(initialQuery.get("channel")) || null
const openLegacyNotifications = initialQuery.get("menu") === "notifications" && !initialChannelId && !notificationTarget()
function notificationTarget() {
  const match = /^#inbox\/(\d+)\/(\d+)$/.exec(location.hash)
  return match ? { account: Number(match[1]), peer: Number(match[2]) } : null
}
function initialTab() {
  if (openLegacyNotifications) return "more"
  if (notificationTarget()) return "inbox"
  if (initialChannelId) return "channels"
  const requested = normalizeTaskKey(initialQuery.get("menu") || initialQuery.get("tab"), true)
  if (requested === "schedules") return requested
  const saved = window.localStorage.getItem("mobile_active_tab")
  const tab = normalizeTaskKey(saved, true)
  if (tab !== saved) window.localStorage.setItem("mobile_active_tab", tab)
  return tab || "home"
}
const activeTab = ref(initialTab())
const [ScheduledTasks, scheduleReady] = useLazyPage(
  () => import("../../frontend-shared/ScheduledTasks.vue"),
  () => activeTab.value === "schedules" && mobileNavKeys.value.includes("schedules"),
)
const [MobileAccountInbox, inboxReady] = useLazyPage(
  () => import("./components/MobileAccountInbox.vue"),
  () => activeTab.value === "inbox" && mobileNavKeys.value.includes("inbox"),
)
const [MobileSearchBots, searchBotsReady] = useLazyPage(
  () => import("./components/MobileSearchBots.vue"),
  () => activeTab.value === "channels" && mobileNavKeys.value.includes("channels"),
)
const [ListenerCatchupDialog, catchupReady] = useLazyPage(() => import("../../frontend-shared/ListenerCatchupDialog.vue"))
const catchupRequested = ref(false)
const availableTaskTabs = computed(() => taskTabs(mobileNavKeys.value, true))
const isTaskPage = computed(() => availableTaskTabs.value.some(tab => tab.key === activeTab.value))
const taskPicker = ref(null)
const channelView = ref("channels")
const collectionPanel = ref(null)
const selectedChannelId = ref(initialChannelId)
const channelOverview = ref(null)
const channelOverviewLoading = ref(false)
const channelOverviewError = ref("")
let channelOverviewRequest = 0
let channelOpenedInApp = false
let channelFromHome = false
let channelListScrollY = 0
const selectedChannel = computed(() => channelOverview.value?.channel || channels.value.find(item => Number(item.id) === selectedChannelId.value))
const listenerView = ref("tasks")
const cloneView = ref("tasks")
const morePage = ref(openLegacyNotifications ? "accounts" : "menu")
const initialSettingsPanel = ref("send")
const moreTitle = computed(() => ({
  guide: "使用教程",
  accounts: "账号管理",
  bindings: "目标频道绑定",
  bots: "Bot 管理",
  support: "客服机器人",
  settings: "设置",
})[morePage.value] || "")
const canRefreshActive = computed(() => {
  if (activeTab.value === "home" && loading.home) return false
  if (activeTab.value === "listeners" && listenerView.value === "logs") return false
  if (activeTab.value === "clones" && cloneView.value === "logs") return false
  if (activeTab.value === "channels" && !selectedChannelId.value) {
    if (channelView.value === "collections") return !!collectionPanel.value?.loadAll
    if (channelView.value === "search-bots") return !!searchBotPanelRef.value?.loadAll
  }
  if (activeTab.value !== "more") return true
  if (morePage.value === "access") return currentUser.value?.role !== "user" || !!planPage.value?.load
  if (morePage.value === "bindings") return !!bindingsPage.value?.refresh
  return ["bots", "support", "settings", "accounts"].includes(morePage.value)
})
const editVisible = ref(false)
const detailVisible = ref(false)
const detailText = ref("")
const editType = ref("")
const editForm = reactive({})
const editingTask = computed(() => ["listener", "clone"].includes(editType.value))
const taskEditor = ref(null)
const taskPreload = ref(null)
const initialTask = ref({})
const originalSeconds = ref()
const taskSaveError = ref("")
const taskDirty = computed(() => editingTask.value && JSON.stringify(editForm) !== JSON.stringify(initialTask.value))
const taskFields = () => ({ type: editType.value, form: editForm, accounts: accounts.value, bots: bots.value, templates: templates.value })
const TaskField = ({ field }) => fieldRender(taskFields(), null, field)
TaskField.props = ["field"]
const TaskSummary = ({ prompts }) => renderConfirmSummary({ ...taskFields(), prompts })
TaskSummary.props = ["prompts"]
let confirmingClose = false
let returningFromTask = false

function confirmPageLeave(event) {
  if (!editVisible.value || !taskDirty.value) return
  event.preventDefault()
  event.returnValue = true
}

async function closeEditor(done) {
  if (editingTask.value && (saving.value || confirmingClose)) return
  if (taskDirty.value) {
    confirmingClose = true
    try {
      await ElMessageBox.confirm("离开后，本次修改将丢失。", "有未保存的修改", {
        confirmButtonText: "放弃修改", cancelButtonText: "继续编辑", type: "warning",
        distinguishCancelAndClose: true, customClass: "task-discard-confirm",
      })
    } catch {
      return
    } finally {
      confirmingClose = false
    }
  }
  if (editType.value === "support") welcomeUpload.reset()
  if (typeof done === "function") done()
  else editVisible.value = false
}

function showEditor() {
  if (editType.value === "support") uploadWelcomeMedia.value = welcomeUpload.open()
  else welcomeUpload.reset()
  if (editingTask.value) {
    taskSaveError.value = ""
    originalSeconds.value = editType.value === "clone" && editForm.id ? Number(editForm.single_delay) : undefined
    if (editType.value === "clone") editForm.clone_limit ??= editForm.id ? 0 : 100
    if (originalSeconds.value != null) editForm.single_delay = Math.max(1, Math.ceil(originalSeconds.value / 60) || 1)
    if (typeof editForm.replace_words !== "string") editForm.replace_words = normalizeJsonObject(editForm.replace_words)
    Object.assign(editForm, taskAiValues(editForm, aiSettings.value?.default_provider))
    initialTask.value = JSON.parse(JSON.stringify(editForm))
  }
  editVisible.value = true
}

watch(editVisible, visible => {
  if (visible && editingTask.value) {
    window.history.pushState({ ...window.history.state, taskEditor: true }, "")
    window.addEventListener("beforeunload", confirmPageLeave)
  } else if (!visible) {
    taskPreload.value = null
    initialTask.value = {}
    window.removeEventListener("beforeunload", confirmPageLeave)
    if (window.history.state?.taskEditor) {
      returningFromTask = true
      window.history.back()
    }
  }
})
const saving = ref(false)
const uploadingMedia = ref(false)
const uploadWelcomeMedia = ref(null)
const welcomeUpload = createSupportUpload({
  form: editForm, active: () => editVisible.value && editType.value === "support" && !saving.value,
  upload: uploadSupportMedia, setBusy: busy => { uploadingMedia.value = busy },
  notify: (type, message) => ElMessage({ type, message }),
})
watch(editVisible, visible => { if (!visible) welcomeUpload.reset() }, { flush: "sync" })
onUnmounted(welcomeUpload.reset)
const accountLoginVisible = ref(false)
const accountLoginTarget = ref(null)
const defaultAccountSettingId = ref(null)
const searchBotPanelRef = ref(null)
const searchPanelRevision = ref(0)
let formLoadSequence = 0
let openingSubmission = false
function invalidateFormRequest() {
  formLoadSequence++
  // The search component may still be awaiting its option reads before
  // showing the form. Detach only that pending instance on navigation.
  if (openingSubmission) {
    openingSubmission = false
    searchPanelRevision.value++
  }
}
watch([activeTab, morePage, channelView, selectedChannelId, () => currentUser.value?.id],
  invalidateFormRequest, { flush: "sync" })

function beginFormRequest() {
  invalidateFormRequest()
  const sequence = formLoadSequence
  const generation = getSessionGeneration()
  return () => sequence === formLoadSequence && isCurrentSession(generation)
}

const dashboard = ref(null)
const dashboardError = ref("")
const operationsApi = { getOperations, checkTaskDelivery, checkMyChannel }
const operationsRevision = ref(0)
const sendSettings = ref({
  global_send_delay: 3,
  send_retry_count: 2,
  send_retry_delay: 5,
})
const listeners = ref([])
const clones = ref([])
const bots = ref([])
const supportBots = ref([])
const templates = ref([])
const accounts = ref([])
const accountInboxRef = ref(null)
const inboxDrafts = reactive(new Map())
const inboxAccountId = ref(null)
const inboxPeer = ref(null)
const inboxHeader = computed(() => {
  const peer = inboxPeer.value
  if (!peer) return { title: "", subtitle: "" }

  const sender = accounts.value.find(account => account.id === inboxAccountId.value)
  const from = sender ? `发送账号 · ${sender.name || sender.username || "#" + sender.id}` : ""
  const username = (peer.username || "").trim().replace(/^@+/, "")
  const handle = username ? `@${username}` : ""
  const fullName = [peer.first_name, peer.last_name].filter(Boolean).join(" ").trim()
  const name = fullName || (peer.display_name || "").trim()
  if (name && !/^\d+$/.test(name) && name.replace(/^@/, "").toLowerCase() !== username.toLowerCase()) {
    return { title: name, subtitle: [from, handle].filter(Boolean).join(" · ") }
  }
  return { title: handle || "私信", subtitle: from }
})
const botProfileVisible = ref(false)
const botProfileTarget = ref(null)

const loading = reactive({
  home: false,
  listeners: false,
  clones: false,
  channels: false,
  bots: false,
  support: false,
  templates: false,
  settings: false,
  aiSettings: false,
  accounts: false,
})
const loadingOwners = new Map()
let permissionRefreshOwner = null

const keyword = reactive({
  listeners: "",
  clones: "",
  channels: "",
  disabled: "",
  bots: "",
  support: "",
  templates: "",
  settings: "",
  accounts: "",
})

const editTitle = computed(() => {
  const map = {
    listener: "监听任务",
    clone: "多条克隆",
    channel: "频道",
    bot: "Bot",
    support: "客服机器人",
    template: "内容模板",
    account: "账号",
  }
  const action = editForm.id ? "编辑" : "新增"
  const title = map[editType.value] ? `${action}${map[editType.value]}` : action
  const identity = editingTask.value && editForm.id && (initialTask.value.name || initialTask.value.source_channel)
  return identity ? `${title} · ${identity}` : title
})
const aiSettings = ref({ providers: {} })
provide("aiSettings", aiSettings)

const filteredListeners = computed(() => searchRows(listeners.value, keyword.listeners, "tasks"))
const filteredClones = computed(() => searchRows(clones.value, keyword.clones, "tasks"))
const channelFilters = reactive({ channels: "all", disabled: "all" })
const { rows: channels, loading: channelLoading, paging: channelPaging, hasMore: hasMoreChannels, loadMore: loadMoreChannels,
  refresh: loadChannels, error: channelListError, clear: clearChannelPages } = useChannelPages({
  continuous: true,
  view: () => activeTab.value === "channels" && !selectedChannelId.value &&
    ["channels", "disabled"].includes(channelView.value) ? channelView.value : null,
  scope: () => currentUser.value?.id && hasFeature(currentUser.value, "channels")
    ? currentUser.value.id + ":" + getSessionGeneration() : null,
  filters: () => {
    const filter = channelFilters[channelView.value]
    return {
      order: "recent", keyword: keyword[channelView.value], problem: filter === "problem",
      collection_status: { collected: "已收录", reviewing: "审核中" }[filter],
    }
  },
  fetchPage: getChannelPage,
  describeError: error => getErrorMessage(error, "频道加载失败，请重试"),
})
const filteredBots = computed(() => searchRows(bots.value, keyword.bots, "bots"))
const filteredSupportBots = computed(() => searchRows(supportBots.value, keyword.support, "support"))
const templateGroups = computed(() => templates.value
  .filter((template) => !template.parent_id)
  .map((group) => ({
    ...group,
    items: ruleEntries(group, templates.value),
  }))
  .sort((a, b) => (b.id || 0) - (a.id || 0)))
const filteredTemplates = computed(() => searchRows(templateGroups.value, keyword.templates, "templates"))

function pickList(data) {
  if (Array.isArray(data)) return data
  if (Array.isArray(data?.items)) return data.items
  if (Array.isArray(data?.data)) return data.data
  return []
}

function channelLine(value) {
  if (!value) return "-"
  if (Array.isArray(value)) return value.join("、")
  try {
    const parsed = JSON.parse(value)
    if (Array.isArray(parsed)) return parsed.join("、")
  } catch {
    return String(value)
  }
  return String(value)
}

function cloneProgress(row) {
  const done = row.sent_count ?? row.current_count ?? row.done_count
  const total = row.total_count ?? row.message_count
  if (done !== undefined && total !== undefined) return `${done}/${total}`
  return compactText(row.progress)
}

function updateKeyword(key, value) {
  keyword[key] = value
}

async function handleAuthSuccess(token, mode) {
  clearAuthorizedData()
  setToken(token)
  const authGeneration = getSessionGeneration()
  authReady.value = false
  authLoadError.value = ""
  const ready = await refreshCurrentUser({ silent: true })
  if (!isCurrentSession(authGeneration)) return
  if (!ready) {
    ElMessage.error("登录成功，但账号权限读取失败，请重新登录。")
    return
  }
  ElMessage.success(mode === "register" ? "注册成功" : "登录成功")
  await loadInitial()
  if (!isCurrentSession(authGeneration)) return
  if (mode === "register" && ["pending", "waiting"].includes(currentUser.value?.access_state)) {
    ElMessage.info("账号已创建，请等待管理员分配功能和使用时间。")
  }
}

async function openDashboardSection(key) {
  if (key === "accounts") {
    await changeTab("more")
    return selectMorePage("accounts")
  }
  return openTaskList(key === "listener" ? "listeners" : "clones")
}

function openTaskList(tab) {
  if (tab === "listeners") listenerView.value = "tasks"
  if (tab === "clones") cloneView.value = "tasks"
  return changeTab(tab)
}

async function openTaskPicker(channel) {
  const current = beginFormRequest()
  pickerRequested.value = true
  if (!await pickerReady() || !current() || !availableTaskTabs.value.length) return
  const target = channel ? selectedChannel.value : null
  if (channel && (Number(channel.id) !== selectedChannelId.value ||
    Number(target?.id) !== selectedChannelId.value || target.status === "disabled")) return
  taskPicker.value?.open?.(target)
}

async function createByType(tab, channel) {
  const generation = getSessionGeneration()
  if (!mobileNavKeys.value.includes(tab)) return
  if (activeTab.value !== tab) await openTaskList(tab)
  else if (tab === "listeners") listenerView.value = "tasks"
  else if (tab === "clones") cloneView.value = "tasks"
  await nextTick()
  if (activeTab.value !== tab || !isTaskPage.value) return
  if (tab === "schedules") {
    if (!await scheduleReady() || !isCurrentSession(generation)) return
    return scheduledPage.value?.createTask(channel?.id)
  }
  return openCreate(tab === "listeners" ? "listener" : "clone", "", channel)
}

function changeTab(tab) {
  tab = normalizeTaskKey(tab, true)
  if (tab === "tasks") tab = isTaskPage.value ? activeTab.value : availableTaskTabs.value[0]?.key
  const showChannels = tab === "channels" && previewChannel.value
  if (showChannels) tab = "more"
  if (!mobileNavKeys.value.includes(tab)) {
    ElMessage.warning("当前账号尚未开通该功能")
    ensureAccessibleRoute()
    return
  }
  if (tab !== "channels" && selectedChannelId.value) clearChannelSelection()
  if (tab !== "inbox" && inboxPeer.value) accountInboxRef.value?.closePeer?.(false)
  if (activeTab.value !== tab) window.scrollTo(0, 0)
  activeTab.value = tab
  window.localStorage.setItem("mobile_active_tab", tab)
  if (showChannels) return selectMorePage("channels")
  planFocus.value = ""
  if (tab === "more") morePage.value = "menu"
  if (tab === "channels") return
  if (tab === "inbox" && accountInboxRef.value?.selectLatestAccount && accounts.value.length && !inboxPeer.value) {
    return accountInboxRef.value.selectLatestAccount()
  }
  return loadActive()
}

function canOpenMorePage(page) {
  if (page === "bindings" && hasFeature(currentUser.value, "channels")) return false
  if (["menu", "access", "guide"].includes(page)) return true
  const required = MORE_PAGE_FEATURES[page]
  return Array.isArray(required) && hasAnyFeature(currentUser.value, required)
}

// Translate tutorial links using the same permissions and tabs as the mobile shell.
const guideRoutes = computed(() => {
  const user = currentUser.value
  const routes = Object.fromEntries(availableTaskTabs.value.map(tab => [tab.desktop, tab.mobile]))
  for (const key of ["home", "inbox"]) {
    if (mobileNavKeys.value.includes(key)) routes[key] = key
  }
  if (mobileNavKeys.value.includes("channels")) routes["my-channels"] = "channels"
  for (const key of ["accounts", "bots", "bindings", "support", "alerts"]) {
    if (canOpenMorePage(key)) routes[key] = key
  }
  if (hasFeature(user, "system_settings")) {
    routes.settings = "settings"
    routes["content-settings"] = "settings"
  }
  if (hasFeature(user, "ai_settings")) routes["ai-settings"] = "settings"
  if (user?.role === "user") routes.plan = "access"
  return routes
})

function navigateFromGuide(key) {
  const dest = guideRoutes.value[key]
  if (!dest) return
  if (dest === "channels") channelView.value = "channels"
  if (dest === "settings") {
    const panel = { "ai-settings": "ai", "content-settings": "rules" }[key]
    return selectMorePage(dest, panel)
  }
  if (availableTaskTabs.value.some(tab => tab.key === dest)) return openTaskList(dest)
  if (mobileNavKeys.value.includes(dest)) return changeTab(dest)
  return selectMorePage(dest)
}

function ensureAccessibleRoute() {
  if (selectedChannelId.value && !mobileNavKeys.value.includes("channels")) clearChannelSelection()
  if (!mobileNavKeys.value.includes(activeTab.value)) {
    activeTab.value = "more"
    window.localStorage.setItem("mobile_active_tab", "more")
  }
  if (activeTab.value !== "inbox" && inboxPeer.value) {
    accountInboxRef.value?.closePeer?.(false)
    inboxPeer.value = null
  }
  if (activeTab.value === "more" && !canOpenMorePage(morePage.value)) {
    morePage.value = "access"
  }
  if (
    activeTab.value === "more"
    && morePage.value !== "guide"
    && currentUser.value?.role !== "admin"
    && (currentUser.value?.available === false || featureKeys.value.length === 0)
  ) {
    morePage.value = "access"
  }
}

async function refreshCurrentUser(options = {}) {
  const generation = getSessionGeneration()
  const refreshOwner = Symbol("permission-refresh")
  permissionRefreshOwner = refreshOwner
  permissionRefreshing.value = true
  authLoadError.value = ""
  try {
    const response = await getCurrentUser()
    if (!isCurrentSession(generation)) return false
    currentUser.value = response.data?.user || null
    if (!currentUser.value) throw new Error("未返回账号信息")
    authenticated.value = true
    ensureAccessibleRoute()
    return true
  } catch (error) {
    if (isCanceledRequest(error) || !isCurrentSession(generation)) return false
    const message = getErrorMessage(error, "账号权限读取失败，请检查网络后重试")
    if (error?.response?.status === 401) {
      clearAuthorizedData()
      setToken("")
      currentUser.value = null
      authenticated.value = false
      permissionRefreshOwner = null
      permissionRefreshing.value = false
      authReady.value = true
    } else {
      authenticated.value = Boolean(getToken())
      authLoadError.value = message
    }
    if (!options.silent) ElMessage.error(message)
    return false
  } finally {
    if (permissionRefreshOwner === refreshOwner && isCurrentSession(generation)) {
      permissionRefreshOwner = null
      permissionRefreshing.value = false
      authReady.value = true
    }
  }
}

async function retryAuthBootstrap() {
  const ready = await refreshCurrentUser()
  if (ready) await loadInitial()
}

async function logoutCurrentUser() {
  const generation = getSessionGeneration()
  inboxPeer.value = null
  void disconnectPushDevice().catch(() => {})
  try {
    if (getToken()) await logoutUser()
  } catch (error) {
    if (isCanceledRequest(error) || !isCurrentSession(generation)) return
    // 本地退出不应被网络错误阻塞。
  }
  if (!isCurrentSession(generation)) return
  if (selectedChannelId.value) clearChannelSelection()
  clearAuthorizedData()
  setToken("")
  currentUser.value = null
  authenticated.value = false
  authLoadError.value = ""
  activeTab.value = "more"
  morePage.value = "access"
  ElMessage.success("已退出登录")
}

function syncPlan(user) {
  if (user.id !== currentUser.value?.id) return
  if (currentUser.value.available !== user.available || currentUser.value.plan_tier !== user.plan_tier) {
    clearAuthorizedData()
  }
  currentUser.value = user
  ensureAccessibleRoute()
}

async function refreshAccessAndData() {
  const ready = await refreshCurrentUser()
  if (!ready) return
  await loadInitial()
  ElMessage.success("授权状态已刷新")
}

async function selectMorePage(page, settingsPanel = "send") {
  window.scrollTo(0, 0)
  planFocus.value = previews.value.some(feature => feature.key === page) ? page : ""
  if (planFocus.value) {
    page = "access"
  }
  if (!canOpenMorePage(page)) {
    ElMessage.warning("当前账号尚未开通该功能")
    morePage.value = "access"
    return
  }
  if (page === "settings") initialSettingsPanel.value = settingsPanel
  morePage.value = page
  if (page === "guide" || (page === "access" && currentUser.value?.role === "user")) return
  await loadActive()
}

async function loadInitial() {
  ensureAccessibleRoute()
  if (activeTab.value === "more" && morePage.value === "access") return
  if (notificationTarget()) return openNotificationTarget()
  if (activeTab.value === "home") return loadHome()
  if (activeTab.value === "channels" && !selectedChannelId.value) return
  return loadActive()
}

async function openOperation(row) {
  if (row.kind === "channel") {
    channelView.value = "channels"
    await openChannel(row.id)
    return
  }
  if (row.kind === "alerts" || row.kind === "account") {
    const page = row.kind === "alerts" ? "alerts" : "accounts"
    const generation = getSessionGeneration()
    await changeTab("more")
    if (!isCurrentSession(generation) || activeTab.value !== "more" || morePage.value !== "menu") return
    await selectMorePage(page)
    if (row.kind !== "account" || !isCurrentSession(generation) || activeTab.value !== "more" || morePage.value !== page) return
    const account = accounts.value.find(item => item.id === row.id)
    if (!account?.enabled) return ElMessage.warning("账号已停用或不存在")
    return openAccountLogin(account)
  }
  if (row.kind === "create") return openTaskPicker()
  if (row.id) return openTaskFromAlert({ alert: { task_id: row.id }, taskType: row.kind })
}

async function openTaskFromAlert({ alert, taskType }) {
  const taskId = Number(alert?.task_id)
  if (!taskId || !["listener", "clone"].includes(taskType)) {
    ElMessage.warning("该告警没有可打开的任务")
    return
  }

  const isListener = taskType === "listener"
  const requiredFeature = isListener ? "listener_tasks" : "clone_tasks"
  if (!hasFeature(currentUser.value, requiredFeature)) {
    ElMessage.warning("当前账号没有查看该任务的权限")
    return
  }
  const originTab = activeTab.value
  const originPage = morePage.value
  const channelId = selectedChannelId.value
  const loaded = isListener ? await loadListeners() : await loadClones()
  if (!loaded || activeTab.value !== originTab || morePage.value !== originPage || selectedChannelId.value !== channelId) return
  const tasks = isListener ? listeners.value : clones.value
  const task = tasks.find((item) => Number(item.id) === taskId)
  if (!task) {
    ElMessage.warning(`${isListener ? "监听" : "克隆"}任务 #${taskId} 已不存在或无权查看`)
    return
  }
  return openEdit(taskType, task)
}

async function loadActive() {
  ensureAccessibleRoute()
  if (activeTab.value === "home" && hasFeature(currentUser.value, "dashboard")) {
    operationsRevision.value++
    return loadHome()
  }
  if (activeTab.value === "listeners" && hasFeature(currentUser.value, "listener_tasks")) {
    return listenerView.value === "logs" ? undefined : loadListeners()
  }
  if (activeTab.value === "clones" && hasFeature(currentUser.value, "clone_tasks")) {
    return cloneView.value === "logs" ? undefined : loadClones()
  }
  if (activeTab.value === "schedules") {
    const jobs = [scheduledPage.value?.refresh?.()]
    if (hasFeature(currentUser.value, "clone_tasks") || hasFeature(currentUser.value, "ai_settings")) jobs.push(loadAiSettings())
    return Promise.all(jobs)
  }
  if (activeTab.value === "channels" && hasFeature(currentUser.value, "channels")) {
    // These panels load on mount or on becoming visible. Do not replay
    // that read for a refresh pressed while their scripts are still loading.
    if (!selectedChannelId.value && channelView.value === "collections") return collectionPanel.value?.loadAll?.()
    if (!selectedChannelId.value && channelView.value === "search-bots") return searchBotPanelRef.value?.loadAll?.()
    return refreshChannelData()
  }
  if (activeTab.value === "inbox" && hasFeature(currentUser.value, "accounts")) {
    if (!accounts.value.length) return loadAccounts()
    return inboxPeer.value
      ? accountInboxRef.value?.loadMessages?.()
      : accountInboxRef.value?.loadChats?.()
  }
  if (activeTab.value !== "more") return
  if (morePage.value === "access") return currentUser.value?.role === "user" ? planPage.value?.load?.(true) : refreshAccessAndData()
  if (morePage.value === "bindings") return bindingsPage.value?.refresh?.()
  if (morePage.value === "bots" && hasFeature(currentUser.value, "bots")) return loadBots()
  if (morePage.value === "support" && hasFeature(currentUser.value, "support")) return loadSupportBots()
  if (morePage.value === "settings") {
    const jobs = []
    if (hasFeature(currentUser.value, "system_settings")) jobs.push(loadSendSettings(), loadTemplates())
    if (hasFeature(currentUser.value, "ai_settings")) jobs.push(loadAiSettings())
    return Promise.allSettled(jobs)
  }
  if (morePage.value === "accounts" && hasFeature(currentUser.value, "accounts")) return loadAccounts()
}

async function withLoading(key, fn, options = {}) {
  const generation = getSessionGeneration()
  const owner = Symbol(`loading-${key}`)
  const isActive = () => isCurrentSession(generation) && loadingOwners.get(key) === owner
  loadingOwners.set(key, owner)
  loading[key] = true
  try {
    await fn(isActive)
    if (!isActive()) return false
    return true
  } catch (error) {
    if (isCanceledRequest(error) || !isActive()) return false
    if (!options.silent) {
      ElMessage.error(getErrorMessage(error))
    }
    return false
  } finally {
    if (loadingOwners.get(key) === owner && isCurrentSession(generation)) {
      loadingOwners.delete(key)
      loading[key] = false
    }
  }
}

function loadHome() {
  return withLoading("home", async (isActive) => {
    try {
      const { data } = await getRuntimeDashboard()
      if (!isActive()) return
      if (!data?.checked_at) throw new Error("首页统计暂不可用，请稍后重试")
      dashboard.value = data
      dashboardError.value = ""
    } catch (error) {
      if (!isActive() || isCanceledRequest(error)) return
      if ([401, 403].includes(error?.response?.status)) dashboard.value = null
      dashboardError.value = getErrorMessage(error)
      throw error
    }
  }, { silent: true })
}

function loadListeners(options) {
  return withLoading("listeners", async (isActive) => {
    const response = await getListenerTasks()
    if (!isActive()) return
    listeners.value = pickList(response.data)
    if (listeners.value.length && activeTab.value === "listeners" && listenerView.value === "tasks") {
      prefetchEditor(loadTaskEditor, loadControls)
    }
  }, options)
}

function loadClones(options) {
  return withLoading("clones", async (isActive) => {
    const response = await getCloneTasks()
    if (!isActive()) return
    clones.value = pickList(response.data)
    if (clones.value.length && activeTab.value === "clones" && cloneView.value === "tasks") {
      prefetchEditor(loadTaskEditor, loadControls)
    }
  }, options)
}

function loadBots(options) {
  return withLoading("bots", async (isActive) => {
    const request = hasFeature(currentUser.value, "bots") ? getBots() : getBotOptions()
    const response = await request
    if (isActive()) bots.value = pickList(response.data)
  }, options)
}

function loadSupportBots(options) {
  return withLoading("support", async (isActive) => {
    const response = await getSupportBots()
    if (isActive()) supportBots.value = pickList(response.data)
  }, options)
}

function loadTemplates(options) {
  return withLoading("templates", async (isActive) => {
    const response = await getContentTemplates()
    if (isActive()) templates.value = pickList(response.data)
  }, options)
}

function loadSendSettings(options) {
  return withLoading("settings", async (isActive) => {
    const response = await getSendSettings()
    if (isActive()) sendSettings.value = response.data || sendSettings.value
  }, options)
}

function loadAiSettings(options) {
  return withLoading("aiSettings", async (isActive) => {
    const response = await getAiSettings()
    if (isActive()) aiSettings.value = response.data || aiSettings.value
  }, options)
}

function loadAccounts(options) {
  return withLoading("accounts", async (isActive) => {
    const request = hasFeature(currentUser.value, "accounts") ? getAccounts() : getAccountOptions()
    const response = await request
    if (isActive()) accounts.value = pickList(response.data)
  }, options)
}

// Only fetch selectable resources for a form that actually uses them.
async function prepareForm(type) {
  const current = beginFormRequest()
  const jobs = [prepareEditor(loadEditControls)]
  const options = {}
  if (["listener", "clone", "channel", "support"].includes(type)) jobs.push(loadBots())
  if (type === "listener" || type === "clone") {
    jobs.push(loadAccounts(), prepareEditor(loadTaskEditor))
    if (hasFeature(currentUser.value, "channels")) {
      options.channels = preloadOptions(getChannelOptions)
      options.loadedAt = performance.now()
    }
    if (currentUser.value?.role === "admin" || currentUser.value?.plan_tier === "paid") {
      options.prompts = preloadOptions(getAiPrompts)
      jobs.push(loadTemplates(), loadAiSettings())
    }
  }
  const ready = await Promise.all(jobs)
  if (!ready.every(Boolean) || !current()) return false
  taskPreload.value = options
  return true
}

async function openEdit(type, row) {
  if (!await prepareForm(type)) return
  editType.value = type
  Object.keys(editForm).forEach((key) => delete editForm[key])
  Object.assign(editForm, JSON.parse(JSON.stringify(row || {})))
  if (type === "bot") {
    editForm.token = ""
  }
  if (type === "support") {
    Object.assign(editForm, supportIdentityDraft(row))
    editForm.business_start_hour = Number(row.business_start_hour ?? 9)
    editForm.business_end_hour = Number(row.business_end_hour ?? 22)
    editForm.off_hours_is_html = !!row.off_hours_is_html
  }
  if (type === "account") {
    editForm.greeting_messages = greetingDrafts(editForm)
    editForm.away_is_html = !!row.away_is_html
    editForm.session_path = ""
    editForm.proxy = ""
    editForm.clear_proxy = false
  }
  if (type === "channel" && !editForm.username && editForm.chat_id) {
    editForm.username = String(editForm.chat_id)
  }
  if (type === "channel") editForm.enabled = editForm.status !== "disabled"
  if (type === "template") {
    if (!editForm.items?.length) editForm.items = [{ content: row.content || "" }]
    if (row.type === "link") {
      editForm.unmatched_action = linkFallback(row.items?.[0]?.content || row.content)
    }
    if (row.type === "contact") {
      Object.assign(editForm, parseContactConfig((row.items || [])[0]?.content || row.content || ""))
    }
  }
  showEditor()
}

async function openCreate(type, templateType = "", channel = null) {
  if (!await prepareForm(type)) return
  if (["listener", "clone"].includes(type)) {
    const hasAccount = accounts.value.some((account) => account.enabled !== false)
    const hasBot = bots.value.some((bot) => bot.enabled !== false)
    if (!hasAccount || !hasBot) {
      const taskName = type === "listener" ? "监听任务" : "多条克隆"
      const missing = [!hasAccount ? "可用 Telegram 账号" : "", !hasBot ? "已启用 Bot" : ""].filter(Boolean)
      ElMessage.warning(`新增${taskName}前，请先配置：${missing.join("、")}`)
      return
    }
  }
  editType.value = type
  Object.keys(editForm).forEach((key) => delete editForm[key])
  Object.assign(editForm, defaultForm(type))
  if (type === "support") Object.assign(editForm, supportIdentityDraft(editForm))
  if (channel) editForm.target_channels = JSON.stringify([channel.username || channel.chat_id])
  if (type === "template" && templateType) editForm.type = templateType
  showEditor()
}

function openBotProfile(row) {
  botProfileTarget.value = row ? { ...row } : null
  botProfileVisible.value = Boolean(row?.id)
}

function defaultForm(type) {
  const defaultAccount = accounts.value.find(account => account.enabled && account.is_default)
  const firstBot = bots.value.find(bot => bot.enabled !== false) || {}
  const map = {
    listener: {
      name: "",
      source_channel: "",
      target_channels: "[]",
      account_id: defaultAccount?.id || null,
      bot_id: null,
      enabled: true,
      status: "running",
      blocked_keywords: "[]",
      listen_required_keywords: "[]",
      replace_words: "{}",
      remove_contact_lines: true,
      selected_contact_template_group_id: null,
      selected_filter_template_group_id: defaultFilterTemplateGroupId(),
      filter_qr_code: true,
      filter_chat_screenshot: false,
      video_watermark: null,
      album_wait_seconds: 3,
    },
    clone: {
      name: "",
      source_channel: "",
      start_message_url: "",
      end_message_url: "",
      target_channels: "[]",
      account_id: null,
      bot_id: null,
      single_delay: 3,
      target_delay: 2,
      clone_limit: 100,
      album_delay: 8,
      enabled: true,
      enable_listener: false,
      filter_dates_holidays: false,
      blocked_keywords: "[]",
      replace_words: "{}",
      remove_contact_lines: true,
      selected_contact_template_group_id: null,
      selected_filter_template_group_id: defaultFilterTemplateGroupId(),
      filter_qr_code: true,
      filter_chat_screenshot: false,
      video_watermark: null,
      status: "idle",
    },
    channel: {
      title: "",
      username: "",
      chat_id: "",
      channel_type: "channel",
      group_name: "",
      bot_id: null,
      delivery_status: "",
      collection_status: "",
      remark: "",
      enabled: true,
      status: "enabled",
    },
    bot: {
      name: "",
      username: "",
      token: "",
      remark: "",
      enabled: true,
    },
    support: {
      name: "",
      bot_id: firstBot.id || null,
      bot_token: "",
      price: "",
      support_group_chat_id: "",
      polling_enabled: true,
      backend_base_url: "",
      welcome_message: "您好，欢迎咨询，请直接发送您的问题，客服会尽快回复您。",
      welcome_text_type: "plain",
      welcome_media_type: "text",
      welcome_media_file_id: "",
      off_hours_message: "",
      off_hours_is_html: false,
      business_hours_enabled: false,
      business_start_hour: 9,
      business_end_hour: 22,
      status: "enabled",
    },
    template: {
      name: "",
      type: "footer",
      enabled: true,
      items: [{ content: "" }],
      remark: "",
      unmatched_action: "keep",
    },
    account: {
      name: "",
      username: "",
      phone: "",
      greeting_enabled: false,
      greeting_messages: greetingDrafts(),
      away_enabled: false,
      away_message: "",
      business_start_time: "09:00",
      business_end_time: "18:00",
      away_repeat_hours: 12,
      away_is_html: false,
      session_path: "data/sessions/collector_new",
      proxy: "",
      remark: "",
      enabled: true,
    },
  }
  return map[type] || {}
}

function channelLocation(id) {
  const url = new URL(window.location.href)
  if (id) url.searchParams.set("channel", String(id))
  else url.searchParams.delete("channel")
  return `${url.pathname}${url.search}${url.hash}`
}

function clearChannelSelection() {
  channelOverviewRequest += 1
  selectedChannelId.value = null
  channelOverview.value = null
  channelOverviewLoading.value = false
  channelOverviewError.value = ""
  channelOpenedInApp = false
  channelFromHome = false
  window.history.replaceState({}, "", channelLocation(null))
}

function openChannel(id) {
  const channelId = Number(id)
  if (!channelId || !hasFeature(currentUser.value, "channels")) return
  channelFromHome = activeTab.value === "home"
  channelListScrollY = window.scrollY
  selectedChannelId.value = channelId
  channelOverview.value = null
  channelOverviewError.value = ""
  activeTab.value = "channels"
  window.history.pushState({ channelId }, "", channelLocation(channelId))
  channelOpenedInApp = true
  window.scrollTo(0, 0)
  return loadChannelOverview()
}

function closeChannel() {
  if (channelOpenedInApp) {
    channelOpenedInApp = false
    window.history.back()
    return
  }
  clearChannelSelection()
  nextTick(() => window.scrollTo(0, channelListScrollY))
}

function onInboxConversation(peer) {
  if (peer && !inboxPeer.value && !window.history.state?.inbox) {
    window.history.pushState({ inbox: true }, "")
  }
  inboxPeer.value = peer
}

function handleLayoutBack() {
  if (activeTab.value === "more") return selectMorePage("menu")
  if (activeTab.value === "inbox" && inboxPeer.value) {
    if (window.history.state?.inbox) window.history.back()
    else accountInboxRef.value?.closePeer?.()
    return
  }
  closeChannel()
}

function handleChannelPopState() {
  if (returningFromTask) {
    returningFromTask = false
    return
  }
  if (editVisible.value && editingTask.value) {
    // Keep the current navigation entry while the user decides whether to discard edits.
    window.history.pushState({ ...window.history.state, taskEditor: true }, "")
    if (!taskEditor.value?.closePicker?.()) closeEditor()
    return
  }
  if (window.history.state?.taskEditor) {
    const { taskEditor, ...previous } = window.history.state
    window.history.replaceState(previous, "")
    return
  }
  if (activeTab.value === "inbox" && inboxPeer.value && !window.history.state?.inbox) {
    accountInboxRef.value?.closePeer?.()
    return
  }
  if (window.history.state?.inbox) return
  const id = Number(new URL(window.location.href).searchParams.get("channel")) || null
  channelOverviewRequest += 1
  selectedChannelId.value = id && hasFeature(currentUser.value, "channels") ? id : null
  channelOverview.value = null
  channelOverviewError.value = ""
  channelOverviewLoading.value = false
  channelOpenedInApp = false
  if (!selectedChannelId.value && channelFromHome && mobileNavKeys.value.includes("home")) {
    channelFromHome = false
    changeTab("home")
    nextTick(() => window.scrollTo(0, channelListScrollY))
    return
  }
  if (selectedChannelId.value) {
    channelFromHome = activeTab.value === "home"
    activeTab.value = "channels"
    channelView.value = channels.value.find(item => item.id === id)?.status === "disabled" ? "disabled" : "channels"
    window.scrollTo(0, 0)
    loadChannelOverview()
  } else {
    nextTick(() => window.scrollTo(0, channelListScrollY))
  }
}

async function loadChannelOverview() {
  const id = selectedChannelId.value
  if (!id || !hasFeature(currentUser.value, "channels")) return false
  const requestId = ++channelOverviewRequest
  const generation = getSessionGeneration()
  channelOverviewLoading.value = true
  try {
    const response = await getMyChannelOverview(id)
    if (requestId !== channelOverviewRequest || !isCurrentSession(generation) || selectedChannelId.value !== id) return false
    channelOverviewError.value = ""
    channelOverview.value = response.data || null
    if (channelOverview.value?.channel) {
      const item = channels.value.find(row => Number(row.id) === id)
      const permissions = channelOverview.value.permissions
      if (item) item.running_task_count = permissions?.listener_tasks || permissions?.clone_tasks
        ? runningChannelTasks(channelOverview.value).length : null
      channelView.value = channelOverview.value.channel.status === "disabled" ? "disabled" : "channels"
    }
    return true
  } catch (error) {
    if (requestId !== channelOverviewRequest || isCanceledRequest(error) || !isCurrentSession(generation)) return false
    channelOverviewError.value = getErrorMessage(error, "频道详情加载失败，请重试")
    return false
  } finally {
    if (requestId === channelOverviewRequest && isCurrentSession(generation)) channelOverviewLoading.value = false
  }
}

async function refreshChannelData() {
  await loadChannels()
  if (selectedChannelId.value) await loadChannelOverview()
}

async function openChannelTask(task) {
  const type = task?.type
  const required = type === "listener" ? "listener_tasks" : "clone_tasks"
  if (!["listener", "clone"].includes(type) || !hasFeature(currentUser.value, required)) {
    ElMessage.warning("当前账号无权查看该任务")
    return
  }
  return openTaskFromAlert({ alert: { task_id: task.id }, taskType: type })
}

function defaultFilterTemplateGroupId() {
  const candidates = templates.value.filter(
    (template) => template.type === "filter" && template.enabled && !template.parent_id,
  )
  const preferred = candidates.find((template) =>
    String(template.name || "").includes("通用过滤"),
  )
  return preferred?.id || candidates[0]?.id || null
}

function payloadFor(type, form = editForm) {
  const data = { ...form }
  if (type === "channel") {
    data.status = data.enabled ? "enabled" : "disabled"
    delete data.enabled
    const identifier = String(data.username || data.chat_id || "").trim()
    if (/^-100\d+$/.test(identifier)) {
      data.username = ""
      data.chat_id = identifier
      editForm.username = identifier
    } else {
      data.username = normalizeTelegramUsername(identifier)
      editForm.username = data.username
    }
  }
  if (["listener", "clone"].includes(type)) {
    data.source_channel = normalizeChannelInput(data.source_channel)
    data.name = taskName(type, data.name, data.source_channel)
    if (data.id) data.bot_id = data.bot_id || null
    else delete data.bot_id
    if (type === "listener") data.status = data.enabled ? "running" : "stopped"
    data.target_channels = JSON.stringify(taskChannels(data.target_channels))
    data.blocked_keywords = normalizeJsonList(data.blocked_keywords)
    data.replace_words = normalizeJsonObject(data.replace_words)
    if (currentUser.value?.role !== "admin" && currentUser.value?.plan_tier !== "paid") {
      if (type === "clone") data.filter_dates_holidays = false
      Object.assign(data, {
        blocked_keywords: "[]",
        replace_words: "{}",
        footer: "",
        remove_contact_lines: false,
        filter_qr_code: false,
        filter_chat_screenshot: false,
        video_watermark: null,
        ai_rewrite_enabled: false,
        ai_rewrite_model: "",
        ai_rewrite_prompt: "",
        ai_prompt_template_id: null,
        ai_prompt_mode: "fixed",
        ai_rewrite_ratio: 0,
        use_random_head: false,
        use_random_body: false,
        use_random_footer: false,
        footer_leading_blank_line: false,
        selected_head_template_group_id: null,
        selected_body_template_group_id: null,
        selected_footer_template_group_id: null,
        selected_filter_template_group_id: null,
        selected_link_template_group_id: null,
        selected_contact_template_group_id: null,
        selected_head_template_id: null,
        selected_body_template_id: null,
        selected_footer_template_id: null,
      })
    }
  }
  if (type === "listener") {
    data.listen_required_keywords = normalizeJsonList(data.listen_required_keywords)
    if (currentUser.value?.role !== "admin" && currentUser.value?.plan_tier !== "paid") {
      data.listen_required_keywords = "[]"
    }
  }
  if (type === "template") {
    if (data.type === "link") {
      data.items = [{
        id: Array.isArray(data.items) && data.items[0]?.id ? data.items[0].id : null,
        name: data.name || "链接配置",
        content: JSON.stringify(postLinkConfig(data.unmatched_action)),
        enabled: data.enabled ?? true,
        weight: 1,
      }]
      delete data.unmatched_action
      delete data.content
      delete data.contents
      delete data.remark
      return data
    }
    if (data.type === "contact") {
      data.items = [{
        id: Array.isArray(data.items) && data.items[0]?.id ? data.items[0].id : null,
        name: data.name || "联系方式删除配置",
        content: JSON.stringify(buildContactConfig(data)),
        enabled: data.enabled ?? true,
        weight: 1,
      }]
      cleanupContactFields(data)
      delete data.content
      delete data.contents
      delete data.remark
      return data
    }
    if (["head", "body", "footer"].includes(data.type) && data.items?.some(item => !item.content?.trim())) {
      throw new Error("请填写每条模板内容，不能留空")
    }
    data.items = templateItems(data)
    delete data.content
    delete data.contents
    delete data.remark
  }
  if (type === "bot" && !String(data.token || "").trim()) {
    delete data.token
  }
  if (type === "support") return supportPayload(data)
  if (type === "account") {
    data.greeting_messages = greetingPayload(data)
    delete data.greeting_message
    for (const key of ["phone", "phone_masked", "has_phone", "has_session_path", "has_proxy"]) {
      delete data[key]
    }
    if (data.id) {
      if (!String(data.session_path || "").trim()) delete data.session_path
      if (!String(data.proxy || "").trim()) delete data.proxy
    }
  }
  return ["listener", "clone"].includes(type) ? taskConfig(type, data, initialTask.value) : data
}

function normalizeTelegramUsername(value) {
  const text = String(value || "").trim()
  if (!text) return ""

  const linkMatch = text.match(/^(?:https?:\/\/)?t\.me\/([^/?#]+)/i)
  const username = linkMatch?.[1] || text.replace(/^@/, "")
  if (!username || username.startsWith("+") || ["c", "joinchat"].includes(username.toLowerCase())) return text

  return `@${username.toLowerCase()}`
}

function buildMobileSubscriptionWarning(results) {
  return [
    "检测到源频道订阅风险：",
    "",
    ...results.map((item) => `${item.normalized_source || item.source_channel || "-"}：${item.message || "监听账号未订阅源频道，实时监听可能不稳定。"}`),
    "",
    "公开频道可能能读取历史，但不一定能稳定收到实时更新。是否继续保存？",
  ].join("\n")
}

async function confirmMobileListenerSourceSubscription(payload) {
  try {
    const res = await checkListenerSourceSubscription({
      account_id: Number(payload.account_id),
      source_channels: [payload.source_channel],
    })
    const warnings = (res.data?.results || []).filter((item) => item.warning)

    if (!warnings.length) {
      return true
    }

    await ElMessageBox.confirm(
      buildMobileSubscriptionWarning(warnings),
      "源频道订阅提醒",
      {
        confirmButtonText: "继续保存",
        cancelButtonText: "返回修改",
        type: "warning",
      },
    )
    return true
  } catch (error) {
    if (error === "cancel" || error === "close") {
      return false
    }

    try {
      await ElMessageBox.confirm(
        `源频道订阅状态检测失败：${getErrorMessage(error, "检测失败")}\n\n继续保存后，若监听账号未订阅源频道，实时监听可能不稳定。是否继续保存？`,
        "源频道订阅检测失败",
        {
          confirmButtonText: "继续保存",
          cancelButtonText: "返回修改",
          type: "warning",
        },
      )
      return true
    } catch {
      return false
    }
  }
}

async function saveEdit() {
  if (saving.value || (editType.value === "support" && uploadingMedia.value)) return
  taskSaveError.value = ""
  saving.value = true
  try {
    const payload = payloadFor(editType.value)
    if (editType.value === "listener") {
      const conflict = findListenerChannelConflict(payload.source_channel, payload.target_channels)
      if (conflict) {
        throw new Error(`监听任务的源频道不能同时作为目标频道：${conflict}`)
      }
    }
    if (editType.value === "account") {
      if (!String(payload.name || "").trim() || (!editForm.id && !String(payload.session_path || "").trim())) {
        throw new Error(editForm.id ? "账号名称不能为空" : "账号名称和 Session 路径不能为空")
      }
      if (payload.away_enabled && !String(payload.away_message || "").trim()) {
        throw new Error("启用离线消息后必须填写离线内容")
      }
      if (![payload.business_start_time, payload.business_end_time].every((value) => /^([01]\d|2[0-3]):[0-5]\d$/.test(String(value || "")))) {
        throw new Error("营业时间请使用 HH:mm 格式，例如 09:00")
      }
    }
    const isEdit = Boolean(editForm.id)
    let result = null
    if (editType.value === "listener") {
      const original = isEdit ? initialTask.value : null
      if (needsSubscriptionCheck(original, payload.account_id, [payload.source_channel], editForm.enabled)
        && !await confirmMobileListenerSourceSubscription(payload)) return
      result = isEdit
        ? await updateListenerTask(editForm.id, listenerChanges(payloadFor("listener", original), payload))
        : await createListenerTask(payload)
    }
    if (editType.value === "clone") {
      result = isEdit ? await updateCloneTask(editForm.id, payload) : await createCloneTask(payload)
    }
    if (editType.value === "channel") {
      if (isEdit && editForm.status !== "disabled" && payload.status === "disabled" && !await confirmDisableChannel(editForm)) return
      result = isEdit ? await updateMyChannel(editForm.id, payload) : await createMyChannel(payload)
    }
    if (editType.value === "bot") {
      result = isEdit ? await updateBot(editForm.id, payload) : await createBot(payload)
    }
    if (editType.value === "support") {
      const notice = supportSwitchNotice(editForm, payload)
      if (notice && !await ElMessageBox.confirm(notice, "确认更换客服 Bot", { type: "warning" }).then(() => true, () => false)) return
      result = isEdit ? await updateSupportBot(editForm.id, payload) : await createSupportBot(payload)
      requireSavedItem(result, editForm.id, "客服 Bot")
    }
    if (editType.value === "template") {
      if (payload.type === "filter" && !payload.items.length) {
        if (!isEdit) throw new Error("请填写过滤关键词")
        if (!await ElMessageBox.confirm("保存后本规则不再拦截任何关键词。确定清空吗？", "清空过滤关键词", {
          type: "warning", confirmButtonText: "清空并保存", cancelButtonText: "继续编辑",
        }).then(() => true, () => false)) return
      }
      result = isEdit ? await updateContentTemplateRule(editForm.id, payload) : await createContentTemplateRule(payload)
      requireSavedItem(result, editForm.id, "模板规则")
    }
    if (editType.value === "account") {
      if (isEdit && !payload.enabled && accounts.value.find(item => item.id === editForm.id)?.enabled
        && !await confirmAccountChange(getAccountImpact, editForm.id)) return
      result = isEdit ? await updateAccount(editForm.id, payload) : await createAccount(payload)
    }
    if (editingTask.value && (!result?.data?.id || result.data.ok === false)) {
      const reason = result?.data?.message
      throw new Error(/task not found/i.test(reason) ? "任务已不存在，请刷新列表后重试" : reason || "服务器未确认保存，请重试")
    }
    if (editType.value === "channel") {
      const checked = result?.data || {}
      if (checked.auto_check_ok) {
        ElMessage.success("频道已保存并完成检测，空白信息已自动补全")
      } else {
        ElMessage.warning(`频道已保存，但自动检测失败：${checked.auto_check_message || "请检查 Bot 和频道权限"}`)
      }
    } else if (result?.data?.listener_sync?.ok === false) {
      ElMessage.warning("已保存，监听未同步：" + result.data.listener_sync.message)
    } else if (editType.value === "clone" && (result?.data?.enabled ?? editForm.enabled) === false) {
      ElMessage.success("已保存为停用任务，编辑启用后可启动")
    } else if (editType.value === "clone" && initialTask.value.enabled === false && editForm.enabled) {
      ElMessage.success("任务已启用，可在列表中启动")
    } else {
      ElMessage.success("保存成功")
    }
    editVisible.value = false
    await reloadType(editType.value)
    if (["listener", "clone"].includes(editType.value)) {
      if (activeTab.value === "channels" && selectedChannelId.value) await loadChannelOverview()
      if (activeTab.value === "home") await loadActive()
    }
  } catch (error) {
    if (editType.value === "listener" && editForm.id && error.response?.status === 409) {
      const original = initialTask.value
      taskSaveError.value = getErrorMessage(error, "监听任务已变更，请先核对")
      try {
        const latest = await reviewListenerEdit(editForm.id, ElMessageBox.confirm, getListenerTasks)
        if (!latest || !editVisible.value || initialTask.value !== original || editForm.id !== latest.id) return
        const edits = listenerDraftChanges(original, editForm)
        Object.keys(editForm).forEach(key => delete editForm[key])
        Object.assign(editForm, JSON.parse(JSON.stringify(latest)))
        showEditor()
        Object.assign(editForm, edits)
        ElMessage.warning("已载入最新启停状态，请核对后再保存")
      } catch (e) {
        if (!isCanceledRequest(e)) taskSaveError.value = getErrorMessage(e, "读取失败，修改内容已保留")
      }
    } else if (editingTask.value) taskSaveError.value = getErrorMessage(error, "保存失败，请重试")
    else ElMessage.error(getErrorMessage(error, "保存失败"))
  } finally {
    saving.value = false
  }
}

async function reloadType(type) {
  if (type === "listener") return loadListeners()
  if (type === "clone") return loadClones()
  if (type === "channel") return refreshChannelData()
  if (type === "bot") return loadBots()
  if (type === "support") return loadSupportBots()
  if (type === "template") return loadTemplates()
  if (type === "account") return loadAccounts()
}

async function runAction(fn, successText, refreshFn) {
  const generation = getSessionGeneration()
  try {
    const response = await fn()
    if (!isCurrentSession(generation)) return false
    if (response?.data?.ok === false) throw new Error(response.data.message || "操作失败")
    if (response?.data?.in_flight) ElMessage.warning(response.data.message || "操作已受理，仍有消息正在发送，请先核对回执")
    else ElMessage.success(successText)
    if (refreshFn) await refreshFn()
    return isCurrentSession(generation)
  } catch (error) {
    if (isCanceledRequest(error) || !isCurrentSession(generation)) return false
    ElMessage.error(getErrorMessage(error))
    return false
  }
}

async function toggleListener(item) {
  const fn = item.enabled ? stopListenerTask : startListenerTask
  await runAction(() => fn(item.id), item.enabled ? "已停止监听任务" : "已启动监听任务", loadListeners)
}

const catchupDialog = ref(null)
const catchupCheckingId = computed(() => catchupDialog.value?.checkingId ?? null)
const catchupBusy = computed(() => catchupDialog.value?.busy ?? false)
async function openCatchup(id) {
  const generation = getSessionGeneration()
  catchupRequested.value = true
  if (!await catchupReady() || !isCurrentSession(generation) || activeTab.value !== "listeners") return
  return catchupDialog.value?.open(id)
}

function confirmDisableChannel(item) {
  return ElMessageBox.confirm(
    `确定停用“${item.title || item.username || item.chat_id}”？已有任务不会自动停止。`,
    "停用频道",
    { type: "warning", confirmButtonText: "停用", cancelButtonText: "取消" },
  ).then(() => true, () => false)
}

async function toggleChannelStatus(item) {
  const enabling = item.status === "disabled"
  if (!enabling && !await confirmDisableChannel(item)) return
  try {
    const { data } = await updateMyChannel(item.id, { status: enabling ? "enabled" : "disabled" })
    if (data.ok === false) throw new Error(data.message || "频道状态更新失败")
    if (enabling && data.auto_check_ok === false) {
      ElMessage.warning(`已移回我的频道，但检测失败：${data.auto_check_message || "请检查 Bot 权限"}`)
    } else {
      ElMessage.success(enabling ? "频道已启用，已移回我的频道" : "频道已移至已停用")
    }
    await refreshChannelData()
  } catch (error) {
    if (!isCanceledRequest(error)) ElMessage.error(getErrorMessage(error, "频道状态更新失败"))
  }
}

async function checkChannel(item) {
  try {
    const res = await checkMyChannel(item.id)
    detailText.value = JSON.stringify(res.data || {}, null, 2)
    detailVisible.value = true
    await refreshChannelData()
  } catch (error) {
    ElMessage.error(getErrorMessage(error, "检测失败"))
  }
}

async function openCollectionPanel(item, submitForm) {
  const current = beginFormRequest()
  if (!await searchBotsReady() || !current() || Number(item.id) !== selectedChannelId.value) return
  const channel = selectedChannel.value
  if (!channel || Number(channel.id) !== selectedChannelId.value) return
  if (!submitForm) return searchBotPanelRef.value?.openChannelStatus?.(channel)
  if (channel.status === "disabled") return
  if (!channel.group_name) {
    ElMessage.warning("请先编辑频道并设置分组，再提交到搜索机器人")
    return
  }
  openingSubmission = true
  try {
    await searchBotPanelRef.value?.openSubmitForChannel?.(channel)
  } finally {
    if (current()) openingSubmission = false
  }
}

const openChannelSubmit = item => openCollectionPanel(item, true)
const openChannelSubmissionStatus = item => openCollectionPanel(item, false)

async function batchCheckChannels(rows) {
  await runAction(async () => {
    const ids = rows.filter(item => item.status !== "disabled").map(item => item.id)
    if (!ids.length) return
    const res = await batchCheckMyChannels(ids)
    detailText.value = JSON.stringify(res.data || {}, null, 2)
    detailVisible.value = true
  }, "批量检测已完成", loadChannels)
}

function changeTaskView(type, name) {
  window.scrollTo(0, 0)
  if (name === "logs") return
  return type === "clone" ? loadClones() : loadListeners()
}

async function openAccountLogin(account = null) {
  const current = beginFormRequest()
  if (!await prepareEditor(loadEditControls) || !current() || !hasFeature(currentUser.value, "accounts")) return
  accountLoginTarget.value = account || null
  accountLoginVisible.value = true
}

async function handleAccountLoginSuccess() {
  accountLoginVisible.value = false
  await loadAccounts()
}

async function removeItem(type, item) {
  try {
    if (type === "account") {
      if (!await confirmAccountChange(getAccountImpact, item.id, true)) return
    } else await ElMessageBox.confirm(`确认删除“${item.name || item.title || item.username || item.id}”？${type === "clone" ? "直接关联的监听任务也会被删除。" : ""}`, "删除确认", {
      confirmButtonText: "删除",
      cancelButtonText: "取消",
      type: "warning",
    })
    if (type === "listener") requireDeletedItem(await deleteListenerTask(item.id), "监听任务")
    if (type === "clone") {
      const { data } = await deleteCloneTask(item.id)
      if (!data.ok) throw new Error(data.message || "多条克隆删除失败")
    }
    if (type === "channel") await deleteMyChannel(item.id)
    if (type === "bot") await deleteBot(item.id)
    if (type === "support") requireDeletedItem(await deleteSupportBot(item.id), "客服 Bot")
    if (type === "template") requireDeletedItem(await deleteContentTemplateRule(item.id), "模板规则")
    if (type === "account") await deleteAccount(item.id)
    ElMessage.success("删除成功")
    if (type === "channel" && selectedChannelId.value === Number(item.id)) clearChannelSelection()
    await reloadType(type)
  } catch (error) {
    if (error === "cancel") return
    ElMessage.error(getErrorMessage(error, "删除失败"))
  }
}

function testBotAction(item) {
  return runAction(() => testBot(item.id), "Bot 测试完成", loadBots)
}

function testSupportAction(item) {
  return runAction(() => testSupportBotItem(item.id), "客服机器人测试完成", loadSupportBots)
}

async function toggleAccount(item) {
  if (item.enabled && !await confirmAccountChange(getAccountImpact, item.id)) return
  return runAction(
    () => updateAccount(item.id, accountUpdatePayload(item, { enabled: !item.enabled })),
    item.enabled ? "已停用账号" : "已启用账号",
    loadAccounts,
  )
}

function accountUpdatePayload(item, overrides = {}) {
  return {
    name: item.name || "",
    username: item.username || "",
    enabled: item.enabled !== false,
    remark: item.remark || "",
    ...overrides,
  }
}

async function setDefaultAccount(item) {
  try {
    await ElMessageBox.confirm(
      `确定将“${item.name || `账号 #${item.id}`}”设为全局默认采集账号？`,
      "设置默认账号",
      {
        confirmButtonText: "设为默认",
        cancelButtonText: "取消",
        type: "info",
      },
    )
  } catch (error) {
    if (error === "cancel" || error === "close") return
    throw error
  }

  defaultAccountSettingId.value = item.id
  try {
    await updateAccount(item.id, {
      ...accountUpdatePayload(item, { enabled: true }),
      is_default: true,
    })
    ElMessage.success("全局默认账号已更新")
    await loadAccounts()
  } catch (error) {
    ElMessage.error(getErrorMessage(error, "设置默认账号失败"))
  } finally {
    defaultAccountSettingId.value = null
  }
}

function toggleBot(item) {
  return runAction(() => updateBot(item.id, { enabled: !item.enabled }), item.enabled ? "已停用 Bot" : "已启用 Bot", loadBots)
}

function toggleSupportBot(item) {
  const next = !item.polling_enabled
  return runAction(() => updateSupportBot(item.id, { polling_enabled: next }), next ? "已启用客服机器人" : "已停用客服机器人", loadSupportBots)
}

function toggleTemplate(item) {
  return runAction(() => updateContentTemplateRule(item.id, { enabled: !item.enabled }), item.enabled ? "已停用模板" : "已启用模板", loadTemplates)
}

async function saveMobileSendSettings(payload) {
  const generation = getSessionGeneration()
  const owner = Symbol("loading-settings-save")
  loadingOwners.set("settings", owner)
  loading.settings = true
  try {
    await runAction(
      async () => {
        const res = await updateSendSettings({
          global_send_delay: Math.max(Number(payload.global_send_delay) || 0, 0),
          send_retry_count: Math.max(Number(payload.send_retry_count) || 0, 0),
          send_retry_delay: Math.max(Number(payload.send_retry_delay) || 0, 0),
        })
        sendSettings.value = res.data || sendSettings.value
      },
      "系统设置已保存",
      loadSendSettings,
    )
  } finally {
    if (loadingOwners.get("settings") === owner && isCurrentSession(generation)) {
      loadingOwners.delete("settings")
      loading.settings = false
    }
  }
}

async function saveMobileAiSettings(payload) {
  const generation = getSessionGeneration()
  const owner = Symbol("loading-settings-save")
  loadingOwners.set("settings", owner)
  loading.settings = true
  try {
    const { data } = await updateAiSettings(payload)
    if (!isCurrentSession(generation)) return false
    aiSettings.value = data
    ElMessage.success("AI 配置已保存")
    return true
  } catch (error) {
    if (isCanceledRequest(error) || !isCurrentSession(generation)) return false
    throw error
  } finally {
    if (loadingOwners.get("settings") === owner && isCurrentSession(generation)) {
      loadingOwners.delete("settings")
      loading.settings = false
    }
  }
}

function normalizeJsonList(value) {
  if (Array.isArray(value)) return JSON.stringify(value)
  const text = String(value || "").trim()
  if (!text) return "[]"
  try {
    const parsed = JSON.parse(text)
    return JSON.stringify(Array.isArray(parsed) ? parsed : [parsed])
  } catch {
    return JSON.stringify(text.split(/[\n,，]/).map((item) => item.trim()).filter(Boolean))
  }
}

function normalizeJsonObject(value) {
  if (value && typeof value === "object" && !Array.isArray(value)) return JSON.stringify(value)
  const text = String(value || "").trim()
  if (!text) return "{}"
  try {
    return JSON.stringify(JSON.parse(text))
  } catch {
    return "{}"
  }
}

let handlingAccessRestriction = false

function closeRestrictedOverlays() {
  catchupDialog.value?.reset?.()
  editVisible.value = false
  detailVisible.value = false
  accountLoginVisible.value = false
  botProfileVisible.value = false
  detailText.value = ""
  accountLoginTarget.value = null
  botProfileTarget.value = null
  editType.value = ""
  Object.keys(editForm).forEach((key) => delete editForm[key])
}

function clearAuthorizedData() {
  inboxDrafts.clear()
  inboxAccountId.value = null
  inboxPeer.value = null
  listenerView.value = "tasks"
  cloneView.value = "tasks"
  planFocus.value = ""
  closeRestrictedOverlays()
  channelOverviewRequest += 1
  channelOverview.value = null
  channelOverviewLoading.value = false
  channelOverviewError.value = ""
  loadingOwners.clear()
  dashboard.value = null
  dashboardError.value = ""
  listeners.value = []
  clones.value = []
  bots.value = []
  clearChannelPages()
  Object.assign(channelFilters, { channels: "all", disabled: "all" })
  keyword.channels = keyword.disabled = ""
  channelView.value = "channels"
  supportBots.value = []
  templates.value = []
  accounts.value = []
  sendSettings.value = {
    global_send_delay: 3,
    send_retry_count: 2,
    send_retry_delay: 5,
  }
  aiSettings.value = { providers: {} }
  defaultAccountSettingId.value = null
  Object.keys(loading).forEach((key) => { loading[key] = false })
  Object.keys(keyword).forEach((key) => { keyword[key] = "" })
}

function handleSessionChanged(event) {
  clearAuthorizedData()
  ElMessage.closeAll()
  currentUser.value = null
  authLoadError.value = ""
  permissionRefreshOwner = null
  permissionRefreshing.value = false
  authenticated.value = Boolean(event?.detail?.authenticated)
  authReady.value = !authenticated.value
  handlingAccessRestriction = false
}

async function handleAccessRestricted(event) {
  if (!authenticated.value || handlingAccessRestriction) return
  const code = event?.detail?.code
  if (!["ACCESS_PENDING", "ACCESS_EXPIRED", "FEATURE_FORBIDDEN"].includes(code)) return
  clearAuthorizedData()

  if (["ACCESS_PENDING", "ACCESS_EXPIRED"].includes(code)) {
    handlingAccessRestriction = true
    try {
      const ready = await refreshCurrentUser({ silent: true })
      if (!ready && currentUser.value) {
        currentUser.value = {
          ...currentUser.value,
          access_state: code === "ACCESS_EXPIRED" ? "expired" : "pending",
          available: false,
        }
      }
      activeTab.value = "more"
      morePage.value = "access"
      window.localStorage.setItem("mobile_active_tab", "more")
    } finally {
      handlingAccessRestriction = false
    }
    return
  }
  handlingAccessRestriction = true
  try {
    const ready = await refreshCurrentUser({ silent: true })
    if (ready) {
      ensureAccessibleRoute()
      await loadInitial()
    }
  } finally {
    handlingAccessRestriction = false
  }
}

async function openNotificationTarget() {
  const generation = getSessionGeneration()
  const target = notificationTarget()
  if (!target || !currentUser.value) return
  history.replaceState(history.state, "", location.pathname + location.search)
  if (!mobileNavKeys.value.includes("inbox")) {
    ElMessage.warning("当前账号没有私信权限")
    return
  }
  activeTab.value = "inbox"
  if (!accounts.value.length && !await loadAccounts()) return
  if (!await inboxReady() || !isCurrentSession(generation)) return
  await accountInboxRef.value?.openNotification(target.account, target.peer)
}

onMounted(async () => {
  window.addEventListener("hashchange", openNotificationTarget)
  window.addEventListener("popstate", handleChannelPopState)
  window.addEventListener("mobile-access-restricted", handleAccessRestricted)
  window.addEventListener(SESSION_STORAGE_CHANGED_EVENT, handleSessionChanged)
  window.addEventListener(SESSION_INVALIDATED_EVENT, handleSessionChanged)
  if (!getToken()) {
    authenticated.value = false
    authReady.value = true
    return
  }

  const ready = await refreshCurrentUser({ silent: true })
  if (ready) await loadInitial()
})

onUnmounted(() => {
  window.removeEventListener("beforeunload", confirmPageLeave)
  window.removeEventListener("hashchange", openNotificationTarget)
  window.removeEventListener("popstate", handleChannelPopState)
  window.removeEventListener("mobile-access-restricted", handleAccessRestricted)
  window.removeEventListener(SESSION_STORAGE_CHANGED_EVENT, handleSessionChanged)
  window.removeEventListener(SESSION_INVALIDATED_EVENT, handleSessionChanged)
})

const cloneStateLabels = {
  running: "运行中", paused: "已暂停", stopped: "已停止",
  idle: "待启动", done: "已完成", error: "异常",
}

const ListPage = defineComponent({
  props: {
    requestActions: { type: Object, default: () => ({}) },
    title: String,
    placeholder: String,
    emptyTitle: String,
    keyword: String,
    items: Array,
    loading: Boolean,
  },
  emits: ["update:keyword"],
  setup(props, { emit: rawEmit, slots }) {
    const emit = useRequestEmit(rawEmit, props)
    return () => h("div", { class: "task-list" }, [
      h("div", { class: "search-bar" }, [
        h(resolve("el-input"), {
          modelValue: props.keyword,
          "onUpdate:modelValue": (value) => emit("update:keyword", value),
          placeholder: props.placeholder,
          "aria-label": `搜索${props.title}`,
          clearable: true,
        }),
        slots.actions?.(),
      ]),
      h("div", { class: "page" }, [
        props.loading && !props.items?.length
          ? h(resolve("el-skeleton"), { rows: 6, animated: true })
          : props.items?.length
            ? h("div", { class: "card-list" }, props.items.flatMap((item) => slots.default({ item })))
            : h(EmptyState, { title: props.keyword?.trim() ? "没有匹配记录，请调整搜索内容" : props.emptyTitle }),
      ]),
    ])
  },
})

const TaskCard = defineComponent({
  props: {
    statusLabel: String,
    title: String,
    subtitle: String,
    summary: String,
    status: [String, Boolean],
    enabled: Boolean,
    meta: Array,
  },
  setup(props, { slots }) {
    const expanded = ref(false)
    const visibleMeta = computed(() => expanded.value ? props.meta || [] : (props.meta || []).slice(0, 2))
    const toggle = () => { expanded.value = !expanded.value }

    return () => h("article", {
      class: ["data-card", "expandable-card", { expanded: expanded.value, "task-item": !!slots.quick }],
      onClick: toggle,
    }, [
      h("div", { class: "card-main" }, [
        h("div", { style: "min-width:0" }, [
          h("div", { class: "card-title" }, props.title || "-"),
          h("div", { class: "card-subtitle" }, props.subtitle || "-"),
          props.summary && h("div", { class: "task-summary" }, props.summary),
        ]),
        h("div", { class: "card-side" }, [
          h(StatusPill, {
            status: props.status,
            label: props.statusLabel || (typeof props.enabled === "boolean" ? enabledLabel(props.enabled) : ""),
          }),
          !slots.quick && h("span", {
            class: "card-toggle",
            "aria-label": expanded.value ? "收起" : "展开",
          }, [
            h(resolve("el-icon"), null, () => h(expanded.value ? ArrowUpBold : ArrowDownBold)),
          ]),
        ]),
      ]),
      slots.quick && h("div", { class: "task-quick", onClick: (event) => event.stopPropagation() }, [
        h("button", {
          type: "button",
          class: "task-details",
          "aria-expanded": expanded.value,
          onClick: toggle,
        }, [expanded.value ? "收起" : "详情", h(resolve("el-icon"), null, () => h(expanded.value ? ArrowUpBold : ArrowDownBold))]),
        slots.quick(),
      ]),
      (!slots.quick || expanded.value) && h("div", { class: "card-meta" }, visibleMeta.value.map(([label, value]) =>
        h("div", { class: "meta-item", key: label }, [
          h("span", { class: "meta-label" }, label),
          h("span", { class: "meta-value" }, compactText(value)),
        ]),
      )),
      slots.default && expanded.value
        ? h("div", { class: "card-actions", onClick: (event) => event.stopPropagation() }, slots.default())
        : null,
    ])
  },
})

const LogCard = defineComponent({
  props: {
    item: Object,
    type: String,
  },
  setup(props) {
    const expanded = ref(false)
    const primaryStatus = computed(() => props.item?.event_type || props.item?.result || props.item?.status || "unknown")
    const statusLabel = computed(() => searchLabel(primaryStatus.value).split(" ")[0] || primaryStatus.value)
    const title = computed(() => {
      const task = props.item?.task_name || (props.item?.task_id ? `任务 #${props.item.task_id}` : "")
      return task || (props.type === "clone" ? "克隆发送结果" : "监听执行记录")
    })
    const subtitle = computed(() => {
      const target = props.item?.target || props.item?.target_channel || ""
      const message = props.item?.message || props.item?.error || ""
      return compactText(target || message || props.item?.source_channel || "-")
    })
    const meta = computed(() => [
      ["时间", props.item?.time || formatDate(props.item?.created_at)],
      ["任务ID", props.item?.task_id],
      ["源频道", props.item?.source_channel],
      ["目标", props.item?.target || props.item?.target_channel],
      ["源消息", props.item?.source_message_id],
      ["目标消息", props.item?.target_message_id],
      ["相册ID", props.item?.grouped_id],
      ["Bot", props.item?.bot_name],
      ["消息", props.item?.message],
      ["错误", props.item?.error],
      ["源链接", props.item?.source_message_url],
      ["目标链接", props.item?.target_message_url],
    ])
    const visibleMeta = computed(() => expanded.value ? meta.value : meta.value.slice(0, 2))

    return () => h("article", {
      class: ["data-card", "log-card", { expanded: expanded.value }],
      onClick: () => { expanded.value = !expanded.value },
    }, [
      h("div", { class: "card-main" }, [
        h("div", { style: "min-width:0" }, [
          h("div", { class: "card-title" }, title.value),
          h("div", { class: "card-subtitle" }, subtitle.value),
        ]),
        h("div", { class: "card-side" }, [
          h(StatusPill, { status: primaryStatus.value, label: statusLabel.value }),
          h("span", { class: "card-toggle" }, [
            h(resolve("el-icon"), null, () => h(expanded.value ? ArrowUpBold : ArrowDownBold)),
          ]),
        ]),
      ]),
      h("div", { class: "card-meta" }, visibleMeta.value
        .filter(([, value]) => value !== undefined && value !== null && value !== "")
        .map(([label, value]) => h("div", { class: "meta-item", key: label }, [
          h("span", { class: "meta-label" }, label),
          h("span", { class: "meta-value" }, compactText(value)),
        ]))),
    ])
  },
})

const MorePage = defineComponent({
  props: {
    requestActions: { type: Object, default: () => ({}) },
    previews: { type: Array, default: () => [] },
    page: String,
    settingsPanel: String,
    bots: Array,
    supportBots: Array,
    templates: Array,
    accounts: Array,
    canNotify: Boolean,
    defaultAccountSettingId: Number,
    settings: Object,
    aiSettings: Object,
    loading: Object,
    keyword: Object,
    allowedFeatures: { type: Array, default: () => [] },
    isAdmin: Boolean,
  },
  emits: [
    "select",
    "update-keyword",
    "edit",
    "delete",
    "test-bot",
    "manage-profile",
    "test-support",
    "toggle-account",
    "set-default-account",
    "toggle-bot",
    "toggle-support",
    "toggle-template",
    "save-settings",
    "save-ai-settings",
    "create",
    "login-account",
  ],
  setup(props, { emit: rawEmit }) {
    const emit = useRequestEmit(rawEmit, props)
    const panel = ref(null)
    const filteredAccounts = computed(() =>
      searchAccounts(props.accounts, props.keyword.accounts, props.canNotify ? panel.value?.byId : null))
    return () => {
      if (props.page === "menu") {
        const allowed = new Set(props.allowedFeatures || [])
        const hasSystem = props.isAdmin || allowed.has("system_settings")
        const hasAi = props.isAdmin || allowed.has("ai_settings")
        const settingsTitle = hasSystem && hasAi ? "系统与 AI 设置" : hasAi ? "AI 配置" : "系统设置"
        const settingsText = hasSystem && hasAi
          ? "维护发送设置、AI 配置和内容规则"
          : hasAi
            ? "维护 AI 服务和内容改写配置"
            : "维护发送设置和内容规则"
        const entries = [
          ["access", props.isAdmin ? "授权信息" : "我的套餐", "查看使用期限、开通和续期记录", null],
          ["guide", "使用教程", "新建监听、克隆历史、处理内容和排查漏发", null],
          ["alerts", "系统告警", "查看错误、警告并在系统内确认", "alerts"],
          ["bots", "Bot 管理", "测试、启用和维护分发 Bot", "bots"],
          ...(!props.isAdmin && !allowed.has("channels")
            ? [["bindings", "目标频道绑定", "为每个目标频道绑定发送 Bot", "bots"]] : []),
          ["support", "客服机器人", "查看状态、测试和调整欢迎语", "support"],
          ["settings", settingsTitle, settingsText, ["system_settings", "ai_settings"]],
          ["accounts", "账号管理", props.canNotify ? "管理 Telegram 账号、自动回复和消息通知" : "管理 Telegram 账号和自动回复", "accounts"],
        ]
        const visibleEntries = entries.filter(([, , , feature]) => {
          if (!feature || props.isAdmin) return true
          const required = Array.isArray(feature) ? feature : [feature]
          return required.some((key) => allowed.has(key))
        })
        for (const feature of props.previews) {
          if (!["channels", "scheduled_tasks"].includes(feature.key)) visibleEntries.push([feature.key, feature.title, feature.headline, null, true])
        }
        return h("div", { class: "page card-list" }, visibleEntries.map(([key, title, text, , preview]) =>
          h(resolve("request-button"), { key, native: true, type: "button", class: "data-card more-entry", onClick: () => emit("select", key) }, () => [
            h("div", { class: "card-title" }, [
              h("span", title),
              preview && h(resolve("el-tag"), { type: "warning", size: "small", effect: "plain" }, () => "付费版"),
            ]),
            h("div", { class: "card-subtitle" }, text),
          ]),
        ))
      }
      if (props.page === "settings") {
        return h("div", [
          h("div", { class: "page" }, [
            h(MobileSettingsPage, {
              initialPanel: props.settingsPanel,
              settings: props.settings,
              aiSettings: props.aiSettings,
              templates: props.templates,
              saving: props.loading?.settings || props.loading?.aiSettings,
              showSystem: props.isAdmin || props.allowedFeatures?.includes("system_settings"),
              showAi: props.isAdmin || props.allowedFeatures?.includes("ai_settings"),
              requestActions: { 'save-settings': (payload) => emit("save-settings", payload), 'save-ai-settings': (payload) => emit("save-ai-settings", payload), 'create-template': (type) => emit("create", "template", type), 'edit-template': (item) => emit("edit", "template", item), 'delete-template': (item) => emit("delete", "template", item), 'toggle-template': (item) => emit("toggle-template", item) },





            }),
          ]),
        ])
      }
      const showNotifications = props.page === "accounts" && props.canNotify
      const config = {
        bots: ["Bot 管理", "搜索 Bot 名称 / username", "bots", props.bots, props.loading?.bots],
        support: ["客服机器人", "搜索名称 / 群 ID / 错误", "support", props.supportBots, props.loading?.support],
        settings: ["系统设置", "搜索模板名称 / 类型", "templates", props.templates, props.loading?.templates || props.loading?.settings],
        accounts: ["账号管理", showNotifications ? "搜索账号、手机号、渠道或主题" : "搜索账号、用户名或手机号", "accounts", filteredAccounts.value, props.loading?.accounts],
      }[props.page]
      if (!config) {
        return h("div", { class: "page" }, [
          h(EmptyState, {
            title: "当前页面不可用",
            text: "请返回功能菜单，或刷新账号授权后重试。",
          }),
          h(resolve("request-button"), { type: "primary", onClick: () => emit("select", "menu") }, () => "返回功能菜单"),
        ])
      }
      return h("div", [
        h("div", { class: "search-bar more-search" }, [
          h(resolve("el-input"), {
            modelValue: props.keyword[config[2]],
            "onUpdate:modelValue": (value) => emit("update-keyword", config[2], value),
            placeholder: config[1],
            "aria-label": `搜索${config[0]}`,
            clearable: true,
          }),
          props.page === "accounts"
            ? h(resolve("request-button"), { type: "primary", onClick: () => emit("login-account", null) }, () => "登录账号")
            : h(resolve("request-button"), { type: "primary", onClick: () => emit("create", props.page === "bots" ? "bot" : "support") }, () => "新增"),
        ]),
        h("div", { class: ["page", { "account-list": props.page === "accounts" }] }, [
          showNotifications && props.accounts.length > 0 && h(NotificationPanel, {
            ref: panel, api: notifications, mobile: true, accounts: props.accounts, accountsLoading: props.loading?.accounts,
          }),
          config[4]
            ? h(resolve("el-skeleton"), { rows: 6, animated: true })
            : config[3]?.length
              ? h("div", { class: "card-list" }, config[3].map((item) => moreCard(
                props.page,
                item,
                emit,
                props.defaultAccountSettingId,
                showNotifications ? panel.value : undefined,
              )))
              : h(EmptyState, {
                title: props.keyword[config[2]]?.trim() ? "没有匹配记录，请调整搜索内容" : props.page === "accounts" ? "暂无 Telegram 账号" : "暂无" + config[0],
                text: props.page === "accounts" && !props.keyword.accounts?.trim() ? "点击“登录账号”完成 Telegram 授权。" : undefined,
              }),
        ]),
      ])
    }
  },
})

function moreCard(type, item, emit, defaultAccountSettingId, panel) {
  if (type === "bots") {
    return h(TaskCard, {
      title: item.name || item.username || `Bot #${item.id}`,
      subtitle: item.username || item.bot_id || "-",
      status: item.last_error ? "error" : "enabled",
      enabled: item.enabled,
      meta: [
        ["ID", item.id],
        ["username", item.username],
        ["Bot ID", item.bot_id],
        ["启用状态", enabledLabel(item.enabled)],
        ["Token", item.has_token || item.token ? "已配置" : "-"],
        ["备注", item.remark],
        ["最后错误", item.last_error],
      ],
    }, () => [
      h(resolve("request-button"), { size: "small", type: "primary", plain: true, onClick: () => emit("edit", "bot", item) }, () => "编辑"),
      h(resolve("request-button"), { size: "small", plain: true, onClick: () => emit("manage-profile", item) }, () => "公开资料"),
      h(resolve("request-button"), { size: "small", plain: true, onClick: () => emit("test-bot", item) }, () => "测试"),
      h(resolve("request-button"), { size: "small", plain: true, onClick: () => emit("toggle-bot", item) }, () => item.enabled ? "停用" : "启用"),
      h(resolve("request-button"), { size: "small", type: "danger", plain: true, onClick: () => emit("delete", "bot", item) }, () => "删除"),
    ])
  }
  if (type === "support") {
    const reception = supportReception(item)
    return h(TaskCard, {
      title: item.name || `客服机器人 #${item.id}`,
      subtitle: [supportBotLabel(item), item.support_group_chat_id].filter(Boolean).join(" · "),
      status: reception,
      statusLabel: receptionLabels[reception],
      meta: [
        ["ID", item.id],
        ["价格", item.price],
        ["客服群", item.support_group_chat_id],
        ["Bot 来源", supportBotLabel(item)],
        ["接收消息", receptionLabels[reception]],
        ["欢迎语格式", item.welcome_text_type === "html" ? "HTML" : "纯文本"],
        ["欢迎语", item.welcome_message],
        ["最后错误", item.last_error],
      ],
    }, () => [
      h(resolve("request-button"), { size: "small", type: "primary", plain: true, onClick: () => emit("edit", "support", item) }, () => "编辑"),
      h(resolve("request-button"), { size: "small", plain: true, onClick: () => emit("test-support", item) }, () => "测试"),
      h(resolve("request-button"), { size: "small", plain: true, onClick: () => emit("toggle-support", item) }, () => item.polling_enabled ? "停用" : "启用"),
      h(resolve("request-button"), { size: "small", type: "danger", plain: true, onClick: () => emit("delete", "support", item) }, () => "删除"),
    ])
  }
  if (type === "settings") {
    return h(TaskCard, {
      title: item.name || `模板 #${item.id}`,
      subtitle: item.type || "-",
      status: item.enabled ? "enabled" : "disabled",
      enabled: item.enabled,
      meta: [
        ["ID", item.id],
        ["类型", item.type],
        ["启用状态", enabledLabel(item.enabled)],
        ["内容", item.content || item.contents],
        ["备注", item.remark],
      ],
    }, () => [
      h(resolve("request-button"), { size: "small", type: "primary", plain: true, onClick: () => emit("edit", "template", item) }, () => "编辑"),
      h(resolve("request-button"), { size: "small", plain: true, onClick: () => emit("toggle-template", item) }, () => item.enabled ? "停用" : "启用"),
      h(resolve("request-button"), { size: "small", type: "danger", plain: true, onClick: () => emit("delete", "template", item) }, () => "删除"),
    ])
  }
  const push = panel?.byId.get(item.id)
  const notification = push
    ? [push.configured && push.channel, push.state, push.last_test_status === "error" && "测试失败"].filter(Boolean).join(" · ")
    : !panel || panel.loading ? "加载中…" : "暂不可用"
  return h(TaskCard, {
    key: item.id,
    summary: panel !== undefined ? "消息通知 · " + notification : "",
    title: item.name || item.username || `账号 #${item.id}`,
    subtitle: item.username || item.phone_masked || "-",
    status: item.enabled ? "enabled" : "disabled",
    enabled: item.enabled,
    meta: [
      ["ID", item.id],
      ["username", item.username],
      ["手机号", item.phone_masked || (item.has_phone ? "已配置" : "-")],
      ["启用状态", enabledLabel(item.enabled)],
      ["默认账号", item.is_default ? "全局默认" : "否"],
      ...(push ? [
        [push.provider === "bark" ? "Bark 设备" : "ntfy 主题", push.destination + (push.provider === "bark" && push.bark_encrypted ? " · 已加密" : "")],
        ["通知内容", push.templateLabel],
        ["最近测试", push.testLabel],
        ...(push.last_test_status === "error" ? [["测试失败", push.last_test_message]] : []),
      ] : []),
      ["问候消息", item.greeting_enabled ? `已开启 · ${item.greeting_messages?.length || 1} 条` : "未开启"],
      ["离线消息", item.away_enabled ? "已开启" : "未开启"],
      ["Session", item.has_session_path ? "已配置" : "未配置"],
      ["代理", item.has_proxy ? "已配置" : "未配置"],
      ["备注", item.remark],
      ["最后错误", item.last_error],
    ],
  }, {
    quick: panel !== undefined ? () => [
      h(resolve("request-button"), {
        link: true, type: "primary", disabled: !push || panel.busy,
        "aria-label": "配置消息通知 · " + item.name,
        onClick: () => panel.edit(push),
      }, () => "配置通知"),
      h(resolve("request-button"), {
        link: true, type: "primary", loading: panel?.testing === item.id, disabled: !push?.canTest || panel.busy,
        "aria-label": "测试推送 · " + item.name,
        onClick: () => panel.test(push),
      }, () => "测试推送"),
    ] : undefined,
    default: () => [
      item.is_default
        ? h(resolve("el-tag"), { size: "small", type: "success" }, () => "全局默认")
        : h(resolve("request-button"), {
          size: "small",
          type: "primary",
          plain: true,
          disabled: !item.enabled,
          loading: defaultAccountSettingId === item.id,
          onClick: () => emit("set-default-account", item),
        }, () => "设为默认"),
      h(resolve("request-button"), { size: "small", type: "primary", plain: true, onClick: () => emit("edit", "account", item) }, () => "编辑"),
      h(resolve("request-button"), { size: "small", plain: true, onClick: () => emit("login-account", item) }, () => "重新登录"),
      h(resolve("request-button"), { size: "small", plain: true, onClick: () => emit("toggle-account", item) }, () => item.enabled ? "停用" : "启用"),
      h(resolve("request-button"), { size: "small", type: "danger", plain: true, onClick: () => emit("delete", "account", item) }, () => "删除"),
    ],
  })
}

const EditForm = defineComponent({
  props: {
    requestActions: { type: Object, default: () => ({}) },
    type: String,
    form: Object,
    saving: Boolean,
    bots: Array,
    accounts: Array,
    templates: Array,
    uploading: Boolean,
  },
  emits: ["cancel", "save", "upload-media", "clear-media"],
  setup(props, { emit: rawEmit }) {
    const emit = useRequestEmit(rawEmit, props)
    const activeStep = ref(0)
    const activePanels = ref(["basic"])
    const attempted = ref(false)
    const fieldErrors = computed(() => {
      if (props.type === "support") {
        const error = supportIdentityError(props.form)
        return error ? { [props.form.bot_mode === "bound" ? "bot_id" : "bot_token"]: error } : {}
      }
      if (props.type !== "template") return {}
      const { name, type, items } = props.form
      const errors = {}
      if (!name?.trim()) errors.name = "请填写规则名称"
      if (type === "filter" && !props.form.id && !templateItems(props.form).length) errors.contents = "请填写过滤关键词"
      if (["head", "body", "footer"].includes(type)) {
        const empty = items?.findIndex(item => !item.content?.trim()) ?? -1
        if (empty >= 0) errors.contents = "请填写内容 " + (empty + 1)
        else if (!templateContents(props.form).trim()) errors.contents = "请填写规则内容"
      }
      return errors
    })

    function setStep(index) {
      activeStep.value = index
      nextTick(() => document.querySelector(".form-sheet .el-drawer__body")?.scrollTo(0, 0))
    }

    function validateFields() {
      if (!["template", "support"].includes(props.type)) return true
      attempted.value = true
      const errors = fieldErrors.value
      if (!Object.keys(errors).length) return true
      setStep(0)
      const invalid = formSections(props.type, !props.form.id, props.form)
        .filter(section => section.fields.some(field => errors[field.key]))
      activePanels.value = [...new Set([...activePanels.value, ...invalid.map(section => section.key)])]
      ElMessage.warning(Object.values(errors)[0])
      nextTick(() => document.querySelector(".form-sheet .is-error")?.scrollIntoView({ block: "center" }))
      return false
    }

    function renderFields(fields) {
      return h(resolve("el-form"), { labelPosition: "top" }, () => fields.map(field => {
        const error = fieldErrors.value[field.key]
        return h(resolve("el-form-item"), {
          key: field.key,
          label: field.label,
          error: attempted.value ? error : "",
        }, () => fieldRender(props, emit, field))
      }))
    }

    function renderPanels(sections) {
      return h(resolve("el-collapse"), {
        modelValue: activePanels.value,
        "onUpdate:modelValue": (value) => { activePanels.value = value },
      }, () => sections.map((section) =>
        h(resolve("el-collapse-item"), {
          key: section.key,
          name: section.key,
          title: section.title,
        }, () => [
          section.tip ? h("div", { class: "section-subtitle form-tip" }, section.tip) : null,
          renderFields(section.fields),
        ]),
      ))
    }

    const greetingBusy = computed(() => props.type === "account" && props.form.greeting_messages?.some(item => item.uploading))
    const welcomeBusy = computed(() => props.type === "support" && props.uploading)
    function save() {
      if (!validateFields()) return
      if (props.type === "account" && props.form.greeting_enabled) {
        try {
          greetingPayload(props.form)
        } catch (error) {
          activePanels.value = ["auto-reply"]
          props.form.greeting_messages.forEach(item => { item.touched = true })
          ElMessage.error(error.message)
          return
        }
      }
      return emit("save")
    }

    return () => {
      const isCreate = !props.form?.id
      const all = formSections(props.type, isCreate, props.form)
      const sections = isCreate
        ? [
          ...all,
          {
            key: "confirm",
            title: "确认创建",
            tip: "",
            fields: [],
            confirm: true,
          },
        ]
        : all
      const step = Math.min(activeStep.value, Math.max(sections.length - 1, 0))
      const current = sections[step] || sections[0]

      if (isCreate) {
        return h("div", [
          h(resolve("el-steps"), {
            active: step,
            finishStatus: "success",
            simple: true,
            class: "mobile-steps",
          }, () => sections.map((section) => h(resolve("el-step"), {
            key: section.key,
            title: mobileStepTitle(section),
          }))),
          h("div", { class: "form-section-panel" }, [
            h("div", { class: "section-title" }, current?.title || "填写信息"),
            current?.tip ? h("div", { class: "section-subtitle" }, current.tip) : null,
            current?.confirm ? renderConfirmSummary(props) : renderFields(current?.fields || []),
          ]),
          h("div", { class: "form-actions" }, [
            h(resolve("request-button"), {
              disabled: props.saving || welcomeBusy.value,
              onClick: () => step > 0 ? setStep(step - 1) : emit("cancel"),
            }, () => step > 0 ? "上一步" : "取消"),
            step < sections.length - 1
              ? h(resolve("request-button"), {
                type: "primary",
                disabled: welcomeBusy.value,
                onClick: () => {
                  if (welcomeBusy.value || !validateFields() || !validateWizardStep(props.type, current, props.form)) return
                  setStep(step + 1)
                },
              }, () => "下一步")
              : h(resolve("request-button"), {
                type: "primary",
                loading: props.saving,
                disabled: welcomeBusy.value,
                onClick: save,
              }, () => "创建"),
          ]),
        ])
      }

      const panelKeys = sections.map((section) => section.key)
      if (!activePanels.value.some((key) => panelKeys.includes(key))) {
        activePanels.value = panelKeys.slice(0, 2)
      }

      return h("div", [
        renderPanels(sections),
        h("div", { class: ["form-actions", { "sticky-actions": props.type === "account" }] }, [
          h(resolve("request-button"), { disabled: props.saving, onClick: () => emit("cancel") }, () => "取消"),
          h(resolve("request-button"), { type: "primary", loading: props.saving, disabled: greetingBusy.value || welcomeBusy.value, onClick: save }, () => (
            props.type === "channel" ? "保存并检测" : "保存"
          )),
        ]),
      ])
    }
  },
})

function mobileStepTitle(section) {
  const labels = {
    channels: "频道",
    range: "范围",
    send: "发送",
    content: "内容",
    confirm: "确认",
    basic: "基础",
    delivery: "分发",
    "plan-notice": "原文",
    advanced: "高级",
  }
  return labels[section?.key] || section?.title || ""
}

const AccountLoginForm = defineComponent({
  props: {
    requestActions: { type: Object, default: () => ({}) },
    account: Object,
  },
  emits: ["cancel", "success"],
  setup(props, { emit: rawEmit }) {
    const emit = useRequestEmit(rawEmit, props)
    const { step, loading, needPassword, verifyForm, waiting, notice, submit } = useAccountLogin({
      startAccountLogin,
      verifyAccountLogin,
      onSuccess: () => emit("success"),
    })
    const form = reactive({
      account_id: props.account?.id || null,
      name: props.account?.name || "",
      phone: props.account?.phone || "",
      proxy: props.account?.proxy || "",
      remark: props.account?.remark || "",
      update_existing: Boolean(props.account?.id),
    })

    return () => h("div", [
      step.value === 0 ? h(resolve("el-form"), { labelPosition: "top" }, [
        loginInput(form, "name", "账号名称"),
        loginInput(
          form,
          "phone",
          "手机号",
          "text",
          props.account?.has_phone
            ? `已配置 ${props.account.phone_masked || ""}，留空继续使用`
            : undefined,
        ),
        loginInput(
          form,
          "proxy",
          "代理",
          "password",
          props.account?.has_proxy ? "代理已配置，留空继续使用" : undefined,
        ),
        loginInput(form, "remark", "备注", "textarea"),
      ]) : null,
      step.value === 1 ? h(resolve("el-form"), { labelPosition: "top" }, [
        loginInput(verifyForm, "code", "验证码"),
        needPassword.value ? loginInput(verifyForm, "password", "二步验证密码", "password") : null,
      ]) : null,
      notice.value ? h(resolve("el-alert"), {
        title: notice.value, type: waiting.value ? "warning" : "error", showIcon: true, closable: false,
      }) : null,
      h("div", { class: "form-actions" }, [
        h(resolve("request-button"), { onClick: () => emit("cancel") }, () => "关闭"),
        h(resolve("request-button"), {
          type: "primary",
          loading: loading.value,
          disabled: waiting.value || loading.value,
          onClick: () => submit(form),
        }, () => step.value === 0 ? "发送验证码" : needPassword.value ? "提交密码" : "登录"),
      ]),
    ])
  },
})

function loginInput(target, key, label, type = "text", placeholderOverride = "") {
  return h(resolve("el-form-item"), { label }, () => h(resolve("el-input"), {
    modelValue: target[key],
    type: type === "password" ? "password" : type === "textarea" ? "textarea" : "text",
    rows: type === "textarea" ? 3 : undefined,
    placeholder: placeholderOverride || loginPlaceholder(key),
    showPassword: type === "password",
    "onUpdate:modelValue": (value) => { target[key] = value },
  }))
}

function loginPlaceholder(key) {
  const map = {
    name: "例如：采集账号，方便后台识别",
    phone: "填写 Telegram 手机号，例如 +8613800000000",
    proxy: "可留空，例如 socks5://127.0.0.1:7890",
    remark: "可留空，填写这个账号的用途",
    code: "填写 Telegram 收到的验证码",
    password: "填写 Telegram 二步验证密码",
  }
  return map[key] || "请输入内容"
}

function validateWizardStep(type, section, form) {
  const requiredBySection = {
    channel: { basic: [] },
    bot: {
      basic: [
        ["name", "请填写 Bot 名称"],
      ],
    },
    support: {
      basic: [
        ["name", "请填写客服机器人名称"],
        ["support_group_chat_id", "请填写客服群 chat_id"],
      ],
    },
    template: {
      basic: [
        ["name", "请填写规则名称"],
        ["type", "请选择规则类型"],
      ],
    },
  }
  const rules = requiredBySection[type]?.[section?.key] || []
  if (type === "channel" && section?.key === "basic" && !String(form.username || "").trim() && !String(form.chat_id || "").trim()) {
    ElMessage.warning("请填写频道 username、链接或 chat_id")
    return false
  }
  for (const [key, message] of rules) {
    if (!String(form?.[key] || "").trim()) {
      ElMessage.warning(message)
      return false
    }
  }
  if (type === "bot" && section?.key === "basic" && !form.id && !String(form.token || "").trim()) {
    ElMessage.warning("请填写 Bot Token")
    return false
  }
  if (type === "template" && section?.key === "basic") {
    if (form.type === "link" || form.type === "contact") return true
    if (!templateContents(form).trim()) {
      ElMessage.warning("请填写至少一条规则内容")
      return false
    }
  }
  return true
}

function renderConfirmSummary(props) {
  const rows = formSummaryRows(props.type, props.form, props)
  return h("div", { class: "confirm-summary" }, [
    h("div", { class: "confirm-title" }, "创建摘要"),
    ...rows.map(([label, value]) => h("div", { class: "confirm-row", key: label }, [
      h("span", null, label),
      h("strong", null, compactText(value)),
    ])),
  ])
}

function formSummaryRows(type, form, props) {
  const botName = optionName(props.bots, form.bot_id)
  const accountName = optionName(props.accounts, form.account_id)
  const defaultAccountName = optionName(
    props.accounts,
    (props.accounts || []).find((item) => item.enabled && item.is_default)?.id,
  )
  const filterName = optionName(props.templates, form.selected_filter_template_group_id)
  const linkName = optionName(props.templates, form.selected_link_template_group_id)
  const contactName = optionName(props.templates, form.selected_contact_template_group_id)
  const source = normalizeChannelInput(form.source_channel)
  const targets = taskChannels(form.target_channels).join("\n")
  const provider = selectedProfile(providerProfiles(aiSettings.value), form.ai_rewrite_provider)
  const adaptive = form.ai_prompt_mode === "auto" && autoUsesProvider(provider)
  const prompt = form.ai_prompt_mode === "routed" ? "匹配分类模板，手动设定比例"
    : form.ai_prompt_mode === "auto" ? promptLabel(provider)
    : optionName(props.prompts, form.ai_prompt_template_id)
      || (form.ai_prompt_template_id ? "提示词 #" + form.ai_prompt_template_id : form.ai_rewrite_prompt ? "原自定义提示词" : "系统默认提示词")
  const commonContent = [
    ["AI 改写", form.ai_rewrite_enabled ? provider.name + (adaptive ? " · 自动" : " · " + form.ai_rewrite_ratio + "%") : "关闭"],
    ...(form.ai_rewrite_enabled ? [["改写提示词", prompt], ["输出限制", form.ai_rewrite_max_chars + " 字"], ["调用失败时", form.ai_rewrite_failure_mode === "skip" ? "跳过本条内容" : "发送清洗后的原文"]] : []),
    ["删除联系方式", form.remove_contact_lines ? "开启" : "关闭"],
    ["仅移除二维码图片", form.filter_qr_code ? "开启" : "关闭"],
    ["仅移除聊天记录图片", form.filter_chat_screenshot ? "开启" : "关闭"],
    ["视频去水印", form.video_watermark?.enabled ? (form.video_watermark.mode === "manual" ? "手动框选" : "自动识别") : "关闭"],
    ["过滤规则", filterName || "未选择"],
    ["链接规则", linkName || "未选择"],
    ["联系方式规则", contactName || "默认配置"],
  ]
  const map = {
    listener: [
      ["任务名称", taskName("listener", form.name, source)],
      ["源频道", source],
      ["目标频道", targets],
      ["监听账号", accountName],
      ["只监听内容", displayEditValue(form.listen_required_keywords, "textarea") || "全部监听"],
      ...(form.id ? [["分发 Bot", botName || "按目标频道绑定"]] : []),
      ...commonContent,
      ["创建后状态", form.enabled ? "启用" : "停用"],
    ],
    clone: [
      ["任务名称", taskName("clone", form.name, source)],
      [form.id ? "启用状态" : "创建后状态", form.enabled === false ? "已停用，编辑启用后可启动" : form.id ? "已启用" : "已启用，需手动启动"],
      ["源频道", source],
      ["目标频道", targets],
      ["开始链接", form.start_message_url || "从默认位置开始"],
      ["结束链接", form.end_message_url || "到当前最新内容"],
      ["克隆数量上限", form.clone_limit === 0 ? "不限" : form.clone_limit + " 组"],
      ["采集账号", accountName || `${defaultAccountName || "未设置"}（全局默认）`],
      ...(form.id ? [["分发 Bot", botName || "按目标频道绑定"]] : []),
      ["内容间隔", form.single_delay + " 分钟"],
      ["目标间隔", form.target_delay + " 秒"],
      ["完成后监听", form.enable_listener ? "开启" : "关闭"],
      ["日期与节日", form.filter_dates_holidays ? "跳过整条" : "不过滤"],
      ...commonContent,
    ],
    channel: [
      ["频道名称", form.title],
      ["频道链接", form.username],
      ["分组", form.group_name],
      ["绑定 Bot", botName || "未绑定"],
      ["投放状态", form.delivery_status || "-"],
      ["收录状态", form.collection_status || "-"],
    ],
    bot: [
      ["Bot 名称", form.name],
      ["Token", form.token ? "已填写" : "未填写"],
      ["启用状态", form.enabled ? "启用" : "停用"],
    ],
    support: [
      ["客服机器人", form.name],
      ["Bot 来源", form.bot_mode === "bound" ? `复用 ${botName}` : "独立 Bot"],
      ["价格", form.price],
      ["客服群", form.support_group_chat_id],
      ["欢迎语", form.welcome_message],
      ["媒体", form.welcome_media_file_id ? "已配置" : "无"],
      ["营业时间", form.business_hours_enabled
        ? String(form.business_start_hour ?? 9).padStart(2, "0") + ":00 至 " + String(form.business_end_hour ?? 22).padStart(2, "0") + ":00"
        : "未启用"],
      ["Polling", form.polling_enabled ? "开启" : "关闭"],
    ],
    template: [
      ["规则名称", form.name],
      ["类型", templateTypeLabel(form.type)],
      ["内容", form.type === "link" ? linkSummary(form) : templateContents(form)],
      ["启用状态", form.enabled ? "启用" : "停用"],
    ],
  }
  return map[type] || []
}

function optionName(items = [], id) {
  const item = (items || []).find((entry) => String(entry.id) === String(id))
  return item ? (item.name || item.title || item.username || `#${item.id}`) : ""
}

function templateTypeLabel(type) {
  const map = {
    head: "头部模板",
    body: "正文模板",
    footer: "底部模板",
    filter: "过滤规则",
    link: "链接规则",
    contact: "联系方式删除",
  }
  return map[type] || type || "-"
}

function formSections(type, isCreate, form) {
  const enabled = { key: "enabled", label: "启用", input: "switch" }
  const contentProcessingEnabled = currentUser.value?.role === "admin" || currentUser.value?.plan_tier === "paid"
  const freePlanNotice = {
    key: "plan-notice",
    title: "原文克隆",
    tip: "免费版不能配置内容处理、AI 改写和内容模板，系统将一比一直接克隆原内容。",
    fields: [],
  }
  const randomTemplateFields = [
    { key: "use_random_head", label: "随机头部", input: "switch" },
    { key: "selected_head_template_group_id", label: "头部模板", input: "template-head" },
    { key: "use_random_body", label: "随机正文", input: "switch" },
    { key: "selected_body_template_group_id", label: "正文模板", input: "template-body" },
    { key: "use_random_footer", label: "随机底部", input: "switch" },
    { key: "selected_footer_template_group_id", label: "底部模板", input: "template-footer" },
  ]
  const contentFields = [
    { key: "selected_filter_template_group_id", label: "通用过滤词", input: "template-filter" },
    { key: "selected_link_template_group_id", label: "链接配置", input: "template-link" },
    { key: "selected_contact_template_group_id", label: "联系方式配置", input: "template-contact" },
    ...(type === "listener" ? [{ key: "listen_required_keywords", label: "只监听内容", input: "lines" }] : []),
    { key: "blocked_keywords", label: "补充过滤词", input: "lines" },
    ...(type === "clone" ? [{ key: "filter_dates_holidays", label: "跳过含日期或节日的内容", input: "switch" }] : []),
    { key: "remove_contact_lines", label: "删除联系方式", input: "switch" },
    { key: "filter_qr_code", label: "仅移除二维码图片", input: "switch" },
    { key: "filter_chat_screenshot", label: "仅移除聊天记录图片", input: "switch",
      help: form.filter_chat_screenshot ? "本地识别聊天截图，保留文案和其他媒体。裁剪、打码或气泡较少时可能漏判。" : "" },
    { key: "video_watermark", label: "视频去水印", input: "watermark" },
  ]
  const aiRewrite = { key: "ai-rewrite", title: "AI 改写", fields: [{ key: "ai_rewrite_max_chars" }] }

  const listener = [
    {
      key: "basic",
      title: "基础信息",
      tip: "填写源频道和目标频道，频道支持 @username 或 t.me 链接。",
      fields: [
        { key: "name", label: "任务名称", placeholder: "留空按源频道自动命名" },
        { key: "source_channel", label: "源频道" },
        { key: "target_channels", label: "目标频道", input: "channels" },
      ],
    },
    {
      key: "delivery",
      title: "分发设置",
      fields: [
        { key: "account_id", label: "监听账号", input: "account" },
        ...(isCreate ? [] : [{ key: "bot_id", label: "分发 Bot", input: "bot", placeholder: "留空按目标频道绑定分发" }]),
      ],
    },
    ...(contentProcessingEnabled
      ? [
          { key: "content", title: "内容处理", fields: contentFields },
          aiRewrite,
        ]
      : [freePlanNotice]),
    {
      key: "advanced",
      title: "高级设置",
      tip: "一般不用修改，只有需要随机模板、替换词或相册等待时再打开。",
      fields: [
        ...(contentProcessingEnabled ? [{ key: "replace_words", label: "替换词", input: "json" }] : []),
        { key: "album_wait_seconds", label: "相册等待秒", input: "number" },
        ...(contentProcessingEnabled ? randomTemplateFields : []),
        enabled,
      ],
    },
  ]

  const defaultAccount = accounts.value.find(item => item.enabled && item.is_default)
  const clone = [
    {
      key: "channels",
      title: "频道",
      fields: [
        { key: "name", label: "任务名称", placeholder: "留空按源频道自动命名" },
        { key: "source_channel", label: "源频道" },
        { key: "target_channels", label: "目标频道", input: "channels" },
      ],
    },
    {
      key: "range",
      title: "克隆范围",
      tip: "开始/结束链接可留空；留空时按后端默认范围执行。",
      fields: [
        { key: "start_message_url", label: "开始内容链接" },
        { key: "end_message_url", label: "结束内容链接" },
        { key: "clone_limit", label: "克隆数量上限（组）", input: "number", help: "每轮最多发送指定组数，相册算一组。填 0 表示不限。" },
      ],
    },
    {
      key: "send",
      title: "发送设置",
      fields: [
        {
          key: "account_id",
          label: defaultAccount ? "采集账号（可选）" : "采集账号",
          input: "account",
          placeholder: defaultAccount ? "默认使用：" + (defaultAccount.name || "账号 #" + defaultAccount.id) : "选择采集账号",
        },
        ...(isCreate ? [] : [{ key: "bot_id", label: "分发 Bot", input: "bot", placeholder: "留空按目标频道绑定分发" }]),
        { key: "single_delay", label: "内容间隔分钟", input: "number" },
        { key: "target_delay", label: "目标间隔秒", input: "number" },
        { key: "enable_listener", label: "完成后进入监听", input: "switch" },
      ],
    },
    ...(contentProcessingEnabled
      ? [
          { key: "content", title: "内容处理", fields: contentFields },
          aiRewrite,
        ]
      : [freePlanNotice]),
    {
      key: "advanced",
      title: "高级设置",
      fields: [
        ...(contentProcessingEnabled ? [{ key: "replace_words", label: "替换词", input: "json" }] : []),
        { key: "album_delay", label: "相册等待秒", input: "number" },
        ...(contentProcessingEnabled ? randomTemplateFields : []),
        enabled,
      ],
    },
  ]

  const channel = [{
    key: "basic",
    title: "频道信息",
    fields: [
      { key: "title", label: "频道名称" },
      { key: "username", label: "username / 链接" },
      { key: "group_name", label: "分组" },
      { key: "bot_id", label: "绑定 Bot", input: "bot" },
      { key: "delivery_status", label: "投放状态" },
      { key: "collection_status", label: "收录状态" },
      { key: "remark", label: "备注", input: "textarea" },
      enabled,
    ],
  }]

  const bot = [{
    key: "basic",
    title: "Bot 信息",
    fields: [
      { key: "name", label: "Bot 名称" },
      { key: "token", label: "Bot Token" },
      ...(isCreate ? [] : [{ key: "username", label: "username" }]),
      { key: "remark", label: "备注", input: "textarea" },
      enabled,
    ],
  }]

  const support = [
    {
      key: "basic",
      title: "基础配置",
      fields: [
        { key: "name", label: "客服机器人名称" },
        { key: "bot_mode", label: "Bot 来源", input: "bot-mode" },
        form?.bot_mode === "bound"
          ? { key: "bot_id", label: "复用已有 Bot", input: "bot" }
          : { key: "bot_token", label: "独立 Bot Token", input: "password", placeholder: form?.has_bot_token ? "留空表示不修改 Token" : "填写独立客服 Bot Token" },
        { key: "price", label: "价格" },
        { key: "support_group_chat_id", label: "客服群 chat_id" },
        { key: "polling_enabled", label: "启用 polling", input: "switch" },
      ],
    },
    {
      key: "welcome",
      title: "欢迎语",
      fields: [
        { key: "welcome_message", label: "欢迎语", input: "rich-textarea" },
        { key: "welcome_media_type", label: "媒体类型", input: "media-type" },
        { key: "welcome_media_file_id", label: "媒体文件", input: "media" },
      ],
    },
    {
      key: "business",
      title: "营业时间",
      tip: "使用 0 至 23 时，0 表示午夜。结束小时早于开始小时，按次日结束。",
      fields: [
        { key: "business_hours_enabled", label: "启用营业时间", input: "switch" },
        { key: "business_start_hour", label: "开始小时", input: "number" },
        { key: "business_end_hour", label: "结束小时", input: "number" },
        { key: "off_hours_message", label: "非营业时间回复", input: "rich-textarea" },
      ],
    },
  ]

  const templateFields = [
    { key: "name", label: "规则名称" },
    { key: "type", label: "类型", input: "template-type" },
    form?.type === "link"
      ? { key: "link_config", label: "链接处理方式", input: "link-config" }
      : form?.type === "contact"
        ? { key: "contact_config", label: "联系方式删除配置", input: "contact-config" }
        : { key: "contents", label: form?.type === "filter" ? "规则内容，一行一条" : "规则内容", input: form?.type === "filter" ? "filter-items" : "rich-textarea" },
    enabled,
  ]

  const account = [
    {
      key: "basic",
      title: "账号信息",
      tip: form?.id
        ? "手机号、Session 路径和代理凭据不会回显；敏感字段留空会保持原配置。"
        : "新增账号请使用“登录账号”流程；这里主要用于编辑已有账号。",
      fields: [
        { key: "name", label: "账号名称" },
        { key: "username", label: "username" },
        {
          key: "session_path",
          label: "Session 路径",
          placeholder: form?.id && form?.has_session_path ? "已配置，留空保持不变" : "填写 Session 路径",
        },
        {
          key: "proxy",
          label: "代理",
          input: "password",
          placeholder: form?.id && form?.has_proxy ? "代理已配置，留空保持不变" : "可留空，例如 socks5://host:port",
        },
        ...(form?.id && form?.has_proxy
          ? [{ key: "clear_proxy", label: "清除当前代理", input: "switch" }]
          : []),
        { key: "remark", label: "备注", input: "textarea" },
        enabled,
      ],
    },
    {
      key: "auto-reply",
      title: "私聊自动回复",
      tip: "仅处理其他用户发来的私聊；群组、频道和机器人消息不会触发。营业时间按服务器本地时间判断。",
      fields: [
        { key: "greeting_enabled", label: "问候消息", input: "switch" },
        ...(form.greeting_enabled ? [{ key: "greeting_messages", label: "", input: "greetings" }] : []),
        { key: "away_enabled", label: "离线消息", input: "switch" },
        { key: "away_message", label: "离线内容", input: "rich-textarea" },
        { key: "business_start_time", label: "营业开始（HH:mm）", placeholder: "例如 09:00" },
        { key: "business_end_time", label: "营业结束（HH:mm）", placeholder: "例如 18:00" },
        { key: "away_repeat_hours", label: "离线消息重复间隔（小时）", input: "number" },
      ],
    },
  ]

  const map = {
    listener,
    clone,
    channel,
    bot,
    support,
    template: [{ key: "basic", title: "内容规则模板", fields: templateFields }],
    account,
  }

  return map[type] || []
}

function legacyFieldRender(props, emit, field) {
  const form = props.form
  const placeholder = fieldPlaceholder(field)
  if (field.input === "switch") {
    return h(resolve("el-switch"), {
      modelValue: Boolean(form[field.key]),
      "onUpdate:modelValue": (value) => { form[field.key] = value },
    })
  }
  if (field.input === "bot" || field.input === "account" || ["template-filter", "template-link", "template-contact", "template-head", "template-body", "template-footer"].includes(field.input)) {
    return h(resolve("el-select"), {
      modelValue: form[field.key] || null,
      "onUpdate:modelValue": (value) => { form[field.key] = value },
      clearable: true,
      filterable: true,
      placeholder: "请选择",
      style: "width: 100%",
    }, () => selectOptions(props, field.input))
  }
  if (field.input === "template-type") {
    const options = [
      ["head", "头部"],
      ["body", "正文"],
      ["footer", "底部"],
      ["filter", "过滤关键词"],
      ["link", "链接配置"],
      ["contact", "联系方式删除"],
    ]
    return h(resolve("el-select"), {
      modelValue: form[field.key] || "footer",
      "onUpdate:modelValue": (value) => { form[field.key] = value },
      style: "width: 100%",
    }, () => options.map(([value, label]) => h(resolve("el-option"), { value, label })))
  }
  if (field.input === "media-type") {
    const options = ["text", "photo", "video", "document", "animation", "audio", "voice"]
    return h(resolve("el-select"), {
      modelValue: form[field.key] || "text",
      "onUpdate:modelValue": (value) => { form[field.key] = value },
      style: "width: 100%",
    }, () => options.map((value) => h(resolve("el-option"), { value, label: value })))
  }
  if (field.input === "media") return fieldRender(props, emit, field)
  if (field.input === "channels" || field.input === "lines") {
    return h(resolve("el-input"), {
      modelValue: displayEditValue(form[field.key], "textarea"),
      type: "textarea",
      rows: 4,
      placeholder: field.input === "channels" ? "一行一个目标频道，例如 @channel 或 https://t.me/channel" : "一行一个关键词",
      "onUpdate:modelValue": (value) => { form[field.key] = value },
    })
  }
  if (field.input === "json") {
    return h(resolve("el-input"), {
      modelValue: typeof form[field.key] === "string" ? form[field.key] : JSON.stringify(form[field.key] || {}, null, 2),
      type: "textarea",
      rows: 4,
      placeholder: "高级替换词配置，一般不用填写",
      "onUpdate:modelValue": (value) => { form[field.key] = value },
    })
  }
  if (field.input === "contact-config") {
    return renderContactConfig(form)
  }
  if (field.input === "link-config") {
    return h(PostLinkOptions, {
      modelValue: form.unmatched_action || "keep",
      "onUpdate:modelValue": (value) => { form.unmatched_action = value },
    })
  }
  if (field.input === "number") {
    return h(resolve("el-input-number"), {
      modelValue: Number(form[field.key] || 0),
      min: 0,
      controlsPosition: "right",
      style: "width: 100%",
      "onUpdate:modelValue": (value) => { form[field.key] = value },
    })
  }
  if (field.input === "rich-textarea") {
    return renderTelegramField(props, field, placeholder)
  }
  return h(resolve("el-input"), {
    modelValue: displayEditValue(form[field.key], field.input),
    type: field.input === "textarea" ? "textarea" : field.input === "password" ? "password" : "text",
    rows: field.input === "textarea" ? 4 : undefined,
    showPassword: field.input === "password",
    clearable: field.input !== "textarea",
    "onUpdate:modelValue": (value) => { form[field.key] = value },
  })
}

function fieldRender(props, emit, field) {
  const form = props.form
  const placeholder = fieldPlaceholder(field)
  if (field.input === "bot-mode") {
    return h(resolve("el-radio-group"), {
      modelValue: form.bot_mode, disabled: props.saving,
      "onUpdate:modelValue": value => { form.bot_mode = value },
    }, () => [
      h(resolve("el-radio-button"), { value: "bound" }, () => "复用已有 Bot"),
      h(resolve("el-radio-button"), { value: "independent" }, () => "独立 Bot"),
    ])
  }
  if (field.input === "filter-items") return renderFilterItems(props)
  if (field.input === "greetings") {
    return h(GreetingEditor, {
      items: form.greeting_messages, accountId: form.id, upload: uploadPhraseMedia, saving: props.saving,
    })
  }
  if (field.input === "switch") {
    return h(resolve("el-switch"), {
      "aria-label": field.label,
      disabled: field.key === "greeting_enabled" && (props.saving || form.greeting_messages.some(item => item.uploading)),
      modelValue: Boolean(form[field.key]),
      "onUpdate:modelValue": (value) => { form[field.key] = value },
    })
  }
  if (field.input === "bot" || field.input === "account" || ["template-filter", "template-link", "template-contact", "template-head", "template-body", "template-footer"].includes(field.input)) {
    return h(resolve("el-select"), {
      modelValue: form[field.key] || null,
      "onUpdate:modelValue": (value) => { form[field.key] = value },
      clearable: true,
      filterable: true,
      placeholder,
      style: "width: 100%",
    }, () => selectOptions(props, field.input))
  }
  if (field.input === "template-type") {
    const options = [
      ["head", "头部"],
      ["body", "正文"],
      ["footer", "底部"],
      ["filter", "过滤关键词"],
      ["link", "链接配置"],
      ["contact", "联系方式删除"],
    ]
    return h(resolve("el-select"), {
      modelValue: form[field.key] || "footer",
      "onUpdate:modelValue": (value) => { form[field.key] = value },
      placeholder,
      style: "width: 100%",
    }, () => options.map(([value, label]) => h(resolve("el-option"), { value, label })))
  }
  if (field.input === "media-type") {
    const options = ["text", "photo", "video", "document", "animation", "audio", "voice"]
    return h(resolve("el-select"), {
      modelValue: form[field.key] || "text",
      disabled: props.uploading || props.saving,
      "onUpdate:modelValue": (value) => { form[field.key] = value },
      placeholder,
      style: "width: 100%",
    }, () => options.map((value) => h(resolve("el-option"), { value, label: value })))
  }
  if (field.input === "media") {
    return h("div", { class: "media-upload-field" }, [
      h(resolve("el-input"), {
        disabled: props.uploading || props.saving,
        modelValue: form[field.key] || "",
        "onUpdate:modelValue": (value) => { form[field.key] = value },
        placeholder,
      }),
      h("div", { class: "inline-actions" }, [
        h(resolve("el-upload"), {
          showFileList: false,
          disabled: props.saving,
          httpRequest: props.requestActions["upload-media"],
        }, () => h(resolve("request-button"), { disabled: props.saving, plain: true }, () => props.uploading ? "重新选择文件" : "上传文件")),
        h(resolve("request-button"), { plain: true, disabled: props.saving, onClick: () => emit("clear-media") }, () => "清空"),
      ]),
      props.uploading && h("div", { role: "status", class: "section-subtitle" }, "欢迎媒体上传中，完成后可保存。"),
    ])
  }
  if (field.input === "channels" || field.input === "lines") {
    return h(resolve("el-input"), {
      modelValue: displayEditValue(form[field.key], "textarea"),
      type: "textarea",
      rows: field.input === "channels" ? 2 : 4,
      placeholder,
      "onUpdate:modelValue": (value) => { form[field.key] = value },
    })
  }
  if (field.input === "json") {
    return h(resolve("el-input"), {
      modelValue: typeof form[field.key] === "string" ? form[field.key] : JSON.stringify(form[field.key] || {}, null, 2),
      type: "textarea",
      rows: 4,
      placeholder,
      "onUpdate:modelValue": (value) => { form[field.key] = value },
    })
  }
  if (field.input === "contact-config") {
    return renderContactConfig(form)
  }
  if (field.input === "link-config") {
    return h(PostLinkOptions, {
      modelValue: form.unmatched_action || "keep",
      "onUpdate:modelValue": (value) => { form.unmatched_action = value },
    })
  }
  if (field.input === "number") {
    return h(resolve("el-input-number"), {
      modelValue: Number(form[field.key] || 0),
      min: field.key === "single_delay" ? 1 : 0,
      max: ["business_start_hour", "business_end_hour"].includes(field.key) ? 23 : undefined,
      precision: 0,
      controlsPosition: "right",
      placeholder,
      style: "width: 100%",
      "onUpdate:modelValue": (value) => { form[field.key] = value },
    })
  }
  if (field.input === "rich-textarea") {
    return renderTelegramField(props, field, placeholder)
  }
  return h(resolve("el-input"), {
    modelValue: displayEditValue(form[field.key], field.input),
    type: field.input === "textarea" ? "textarea" : field.input === "password" ? "password" : "text",
    rows: field.input === "textarea" ? 4 : undefined,
    placeholder,
    showPassword: field.input === "password",
    clearable: field.input !== "textarea",
    "onUpdate:modelValue": (value) => { form[field.key] = value },
  })
}

function fieldPlaceholder(field) {
  if (field.placeholder) return field.placeholder
  if (fieldHints[field.key]) return fieldHints[field.key]
  if (field.input === "channels") return "一行一个频道，支持 @username、链接或 chat_id"
  if (field.input === "lines") return "一行一条内容"
  if (field.input === "number") return `填写${field.label || "数字"}`
  if (field.input === "textarea" || field.input === "rich-textarea") return `填写${field.label || "内容"}`
  if (field.input && field.input !== "text") return `请选择${field.label || "选项"}`
  return `填写${field.label || "内容"}`
}

function selectOptions(props, inputType) {
  if (inputType === "bot") {
    return (props.bots || []).map((item) => h(resolve("el-option"), {
      disabled: item.enabled === false,
      key: item.id,
      value: item.id,
      label: `${item.name || item.username || "Bot"}${item.username ? ` / @${String(item.username).replace(/^@/, "")}` : ""}`,
    }))
  }
  if (inputType === "account") {
    return (props.accounts || []).map((item) => h(resolve("el-option"), {
      key: item.id,
      value: item.id,
      label: `${item.name || item.username || "账号"}${item.username ? ` / @${String(item.username).replace(/^@/, "")}` : ""}${item.is_default ? " [全局默认]" : ""}`,
      disabled: item.enabled === false,
    }))
  }
  const type = inputType.replace("template-", "")
  return (props.templates || [])
    .filter((item) => (item.type || "") === type)
    .map((item) => h(resolve("el-option"), {
      key: item.id,
      value: item.id,
      label: item.name || "未命名模板",
    }))
}

function defaultContactConfig() {
  return {
    remove_phone: true,
    remove_links: true,
    remove_usernames: true,
    remove_keywords: true,
    keywords_text: [
      "微信",
      "微信号",
      "微",
      "vx",
      "v信",
      "wechat",
      "we chat",
      "wx",
      "电话",
      "手机",
      "联系",
      "联系方式",
      "客服",
      "tg",
      "telegram",
      "纸飞机",
      "飞机",
    ].join("\n"),
    custom_regex_text: "",
  }
}

function renderContactConfig(form) {
  return h("div", { class: "link-config-list" }, [
    h("div", { class: "switch-grid" }, [
      contactSwitch(form, "remove_phone", "删除手机号"),
      contactSwitch(form, "remove_links", "删除链接"),
      contactSwitch(form, "remove_usernames", "删除 @用户名"),
      contactSwitch(form, "remove_keywords", "删除命中关键词整行"),
    ]),
    h(resolve("el-input"), {
      modelValue: form.keywords_text || "",
      type: "textarea",
      rows: 6,
      placeholder: "一行一个关键词，例如：微信、vx、电话、客服",
      "onUpdate:modelValue": (value) => { form.keywords_text = value },
    }),
    h(resolve("el-input"), {
      modelValue: form.custom_regex_text || "",
      type: "textarea",
      rows: 4,
      placeholder: "一行一个正则，留空即可。高级用户使用",
      "onUpdate:modelValue": (value) => { form.custom_regex_text = value },
    }),
  ])
}

function contactSwitch(form, key, label) {
  if (form[key] === undefined) {
    form[key] = defaultContactConfig()[key]
  }
  return h("div", { class: "switch-row" }, [
    h("span", null, label),
    h(resolve("el-switch"), {
      modelValue: Boolean(form[key]),
      "onUpdate:modelValue": (value) => { form[key] = value },
    }),
  ])
}

function parseContactConfig(value) {
  try {
    const parsed = JSON.parse(value || "{}")
    return {
      ...defaultContactConfig(),
      remove_phone: Boolean(parsed.remove_phone ?? true),
      remove_links: Boolean(parsed.remove_links ?? true),
      remove_usernames: Boolean(parsed.remove_usernames ?? true),
      remove_keywords: Boolean(parsed.remove_keywords ?? true),
      keywords_text: Array.isArray(parsed.keywords) ? parsed.keywords.join("\n") : defaultContactConfig().keywords_text,
      custom_regex_text: Array.isArray(parsed.custom_regex) ? parsed.custom_regex.join("\n") : "",
    }
  } catch {
    return defaultContactConfig()
  }
}

function buildContactConfig(data) {
  return {
    remove_phone: Boolean(data.remove_phone ?? true),
    remove_links: Boolean(data.remove_links ?? true),
    remove_usernames: Boolean(data.remove_usernames ?? true),
    remove_keywords: Boolean(data.remove_keywords ?? true),
    keywords: splitNonEmptyLines(data.keywords_text),
    custom_regex: splitNonEmptyLines(data.custom_regex_text),
  }
}

function cleanupContactFields(data) {
  for (const key of ["remove_phone", "remove_links", "remove_usernames", "remove_keywords", "keywords_text", "custom_regex_text", "contact_config"]) {
    delete data[key]
  }
}

function splitNonEmptyLines(value) {
  return String(value || "")
    .split(/\r?\n/)
    .map((item) => item.trim())
    .filter(Boolean)
}

function templateContents(form) {
  return (form.items || []).map(item => item.content).join("\n")
}

function renderFilterItems({ form, saving }) {
  return h("div", { class: "template-editors" }, [
    ...form.items.map((item, index) => {
      const label = "关键词组 " + (index + 1)
      return h("div", { key: item.id || label }, [
        h(resolve("el-input"), {
          modelValue: item.content, type: "textarea", rows: 4, disabled: saving,
          placeholder: "每行填写一个过滤关键词", "aria-label": label,
          "onUpdate:modelValue": value => { item.content = value },
        }),
        h(resolve("el-switch"), {
          modelValue: item.enabled ?? true, disabled: saving, activeText: label + " 启用", inactiveText: "停用",
          "onUpdate:modelValue": value => { item.enabled = value },
        }),
        form.items.length > 1 && h(resolve("request-button"), {
          text: true, type: "danger", disabled: saving, onClick: async () => {
            if (item.id && !await ElMessageBox.confirm("保存后将移除此关键词组。继续吗？", "移除关键词组", { type: "warning" }).then(() => true, () => false)) return
            form.items.splice(index, 1)
          },
        }, () => "移除此组"),
      ])
    }),
    h(resolve("request-button"), {
      disabled: saving, onClick: () => form.items.push({ content: "", enabled: true }),
    }, () => "添加关键词组"),
  ])
}

function renderTelegramField({ form, saving }, field, placeholder) {
  const key = field.key
  if (key === "contents") {
    // Keep paragraphs together. Existing items retain their IDs, weights and enabled state.
    const items = form.items
    return h("div", { class: "template-editors" }, [
      ...items.map((item, index) => {
        const label = "内容 " + (index + 1)
        return h(TelegramEditor, {
          key: item.id || label, target: "template", rows: 4, disabled: saving,
          placeholder: label, "aria-label": label, modelValue: item.content || "",
          "onUpdate:modelValue": value => { item.content = value },
        })
      }),
      h(resolve("request-button"), {
        disabled: saving, onClick: () => {
          form.items.push({ content: "" })
        },
      }, () => "添加一条内容"),
      items.length > 1 && !items.at(-1).id && h(resolve("request-button"), {
        disabled: saving, onClick: () => form.items.pop(),
      }, () => "移除末条"),
    ])
  }
  const welcome = key === "welcome_message"
  const away = key === "away_message"
  const flag = away ? "away_is_html" : "off_hours_is_html"
  return h(TelegramEditor, {
    key, placeholder, rows: 4, disabled: saving, "aria-label": field.label,
    target: away ? "account" : "bot", maxlength: away ? 4096 : undefined,
    modelValue: form[key] || "", "onUpdate:modelValue": value => { form[key] = value },
    switchable: true, rich: welcome ? form.welcome_text_type === "html" : !!form[flag],
    "onUpdate:rich": value => {
      if (welcome) form.welcome_text_type = value ? "html" : "plain"
      else form[flag] = value
    },
  })
}

function displayEditValue(value, input) {
  if (input !== "textarea") return value ?? ""
  if (Array.isArray(value)) return value.join("\n")
  if (typeof value === "string") {
    try {
      const parsed = JSON.parse(value)
      if (Array.isArray(parsed)) return parsed.join("\n")
    } catch {
      return value
    }
  }
  return value ?? ""
}

// Render functions bypass Vue's template compiler. Keep list controls
// synchronous, and load the rest alongside the form's API calls.
const controls = {
  "el-alert": ElAlert, "el-input": ElInput,
  "el-icon": ElIcon, "el-skeleton": ElSkeleton, "el-tag": ElTag,
}
let fieldHints = {}
async function loadEditControls() {
  const { editControls, placeholders } = await loadControls()
  Object.assign(controls, editControls)
  fieldHints = placeholders
}
function resolve(name) {
  return controls[name] || resolveComponent(name)
}
</script>

<style>
.account-list .card-list { grid-template-columns: minmax(0, 1fr); }
.account-list .task-quick .el-button { margin: 0; min-height: 44px; }
.account-list .expandable-card { display: flex; flex-direction: column; min-width: 0; }
.account-list .card-actions { flex-wrap: wrap; margin-top: 0; }
.account-list .card-meta { order: 1; grid-template-columns: repeat(2, minmax(0, 1fr)); }
.account-list .meta-label { color: var(--muted); }
.account-list .card-actions .el-button { min-height: 40px; }
.account-list .expanded .card-title, .account-list .expanded .card-subtitle { white-space: normal; overflow-wrap: anywhere; }
.more-search { display: flex; gap: 8px; }
.more-search .el-button { min-height: 44px; }
.task-sheet.el-drawer.btt, .task-channel-picker.el-drawer.btt {
  max-width: 560px;
  inset-inline: 0;
  margin-inline: auto;
  border-radius: 14px 14px 0 0;
}
.task-sheet .el-drawer__header, .task-channel-picker .el-drawer__header {
  margin: 0;
  padding: 6px 4px 0 14px;
}
.task-sheet .el-drawer__close-btn, .task-channel-picker .el-drawer__close-btn {
  display: grid;
  place-items: center;
  flex: 0 0 44px;
  height: 44px;
}
.task-channel-picker .el-drawer__body { padding: 8px 14px; }
.task-channel-picker .el-drawer__footer { padding: 10px 14px max(12px, env(safe-area-inset-bottom)); }
.task-channel-picker .el-input__wrapper { min-height: 42px; }
.task-channel-picker .el-drawer__footer .el-button { min-height: 44px; min-width: 92px; }
.task-sheet .el-drawer__body { scroll-padding-block: 64px 104px; }
.task-sheet .el-drawer__title, .task-channel-picker .el-drawer__title {
  font-size: 17px;
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.task-discard-confirm { max-width: calc(100vw - 32px); }
.task-list .search-bar {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: stretch;
  gap: 8px;
}
.task-list .search-bar .el-button,
.task-list .card-actions .el-button,
.task-quick .el-button {
  min-height: 44px;
  margin: 0;
}
.task-list > .page { padding-top: 0; }
/* A collapsed title must not widen the shared grid track for every task. */
.task-list .card-list { grid-template-columns: minmax(0, 1fr); }
.task-list .task-item { padding-bottom: 0; }
.task-item .card-main { align-items: baseline; }
.task-item .card-subtitle { color: var(--text); font-size: 13px; }
.task-item.expanded .card-title,
.task-item.expanded .card-subtitle,
.task-item.expanded .meta-value { white-space: normal; overflow-wrap: anywhere; }
.task-summary { color: var(--muted); margin-top: 4px; font-size: 12px; }
.task-quick {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  margin-top: 8px;
  border-top: 1px solid var(--border);
  cursor: default;
}
.task-quick .el-button { padding-inline: 12px; }
.task-details {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-height: 44px;
  margin-right: auto;
  padding: 0 8px 0 0;
  color: var(--muted);
  background: transparent;
  border: none;
  cursor: pointer;
}
.task-item .card-actions { padding-bottom: 10px; }
.task-item .card-meta { margin-top: 0; }
</style>








