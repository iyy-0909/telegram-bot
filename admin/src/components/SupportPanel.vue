<template>
  <div class="desk-page">
    <header class="desk-heading">
      <h1>客服机器人</h1>
      <request-button type="primary" :icon="Plus" @click="openCreate">新增客服 Bot</request-button>
    </header>
    <AssetList kind="support" label="客服机器人" :rows="items" :bots="bots" :loading="loading" :error="loadError" :retry="load"
      placeholder="搜索名称、用户名、客服群 ID 或错误" empty-text="暂无客服 Bot，请点击“新增客服 Bot”创建客服接待配置。">
      <template #summary>
        <div class="support-summary">
          <span>共 {{ stats.total }} 个配置，已启用接收 {{ stats.polling }} 个，<span :class="{ failure: stats.error }">异常 {{ stats.error }} 个</span></span>
          <span>请在 Telegram 客服群话题内回复客户。</span>
        </div>
      </template>
      <template #default="{ visibleRows, compact, page }">
        <el-table :key="page" :data="visibleRows" v-loading="loading" class="desk-table" row-key="id"
          :show-header="!compact" max-height="clamp(360px, 100dvh - 306px, 740px)" aria-label="客服机器人列表">
          <el-table-column label="客服机器人" min-width="194">
            <template #default="{ row }">
              <AssetIdentity :row="row" :username="botUsername(row)" />
            </template>
          </el-table-column>
          <el-table-column label="Bot 来源 / 价格" min-width="134">
            <template #default="{ row }">
              <span class="record-line" :title="supportBotLabel(row)">{{ supportBotLabel(row) }}</span>
              <span class="record-meta record-line" :title="row.price">价格 {{ row.price || '—' }}</span>
            </template>
          </el-table-column>
          <el-table-column label="客服群 ID" min-width="154">
            <template #default="{ row }">
              <span v-if="compact" class="record-label">客服群 ID</span>
              <CopyText v-if="row.support_group_chat_id" :value="row.support_group_chat_id" />
              <span v-else>未配置</span>
            </template>
          </el-table-column>
          <el-table-column label="状态 / 接收消息" class-name="record-state" width="126">
            <template #default="{ row }">
              <div><StatusTag :status="row.status" /></div>
              <StatusTag :status="supportReception(row)" :labels="receptionLabels" />
            </template>
          </el-table-column>
          <el-table-column label="最后错误" min-width="108">
            <template #default="{ row }">
              <span v-if="compact" class="record-label">最后错误</span>
              <ErrorText :message="row.last_error" />
            </template>
          </el-table-column>
          <el-table-column label="欢迎语" min-width="120" class-name="record-wide" :show-overflow-tooltip="!compact">
            <template #default="{ row }">
              <span v-if="compact" class="record-label">欢迎语</span>
              <el-tag v-if="row.welcome_message" size="small" effect="plain" class="welcome-type-tag">
                {{ welcomeTextTypeLabel(row.welcome_text_type) }}
              </el-tag>
              {{ row.welcome_message || row.welcome_media_file_id || '—' }}
            </template>
          </el-table-column>
          <el-table-column label="操作" class-name="record-actions" width="148" align="center">
            <template #default="{ row }">
              <request-button link type="primary" @click="openEdit(row)">编辑</request-button>
              <request-button link type="primary" @click="testBot(row)">检测</request-button>
              <AssetMore :label="row.name || '客服 Bot #' + row.id" subject="消息接收" remove-subject="客服 Bot" :enabled="row.polling_enabled"
                :disable-notice="'确定停用“' + row.name + '”的消息接收？停用后将不再接收客户消息。'"
                :toggle="() => togglePolling(row)" :remove="() => remove(row)" />
            </template>
          </el-table-column>
        </el-table>
      </template>
    </AssetList>

    <el-dialog v-model="dialogVisible" class="form-dialog" align-center :close-on-click-modal="false"
      :show-close="!saving" :close-on-press-escape="!saving" :title="form.id ? '编辑客服 Bot' : '新增客服 Bot'" width="min(760px, calc(100vw - 24px))"
      :before-close="done => { welcomeUpload.reset(); done() }">
      <el-form label-width="150px" class="support-form" :disabled="saving">
        <el-form-item label="名称" required :error="attempted && !form.name.trim() ? '请填写名称' : ''">
          <el-input v-model="form.name" placeholder="例如：杭州客服 Bot" />
        </el-form-item>

        <el-form-item label="价格">
          <el-input v-model="form.price" placeholder="例如：基础版 99/月，或填写备注价格" />
        </el-form-item>

        <el-form-item label="Bot 来源">
          <el-radio-group v-model="form.bot_mode">
            <el-radio-button value="bound">复用已有 Bot</el-radio-button>
            <el-radio-button value="independent">独立 Bot</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item v-if="form.bot_mode === 'bound'" label="复用已有 Bot" :error="identityError">
          <BotSelect v-model="form.bot_id" :bots="props.bots" placeholder="选择 Bot" />
        </el-form-item>

        <el-form-item v-else label="独立 Bot Token" :error="identityError">
          <el-input
            v-model="form.bot_token"
            type="password"
            show-password
            autocomplete="new-password"
            :placeholder="form.has_bot_token ? '留空表示不修改 Token' : '填写独立客服 Bot Token'"
          />
          <div class="field-tip">
            已保存的 Token 不会回显，避免在浏览器中泄露。需要更换时再填写新 Token。
          </div>
        </el-form-item>

        <el-form-item label="客服群 chat_id">
          <el-input v-model="form.support_group_chat_id" placeholder="-100..." />
        </el-form-item>

        <el-form-item label="接收消息">
          <el-switch v-model="form.polling_enabled" aria-label="接收消息" />
        </el-form-item>

        <el-form-item label="后台链接">
          <el-input v-model="form.backend_base_url" placeholder="http://127.0.0.1:5173" />
        </el-form-item>

        <el-divider content-position="left">欢迎语</el-divider>

        <el-form-item label="欢迎文本">
          <TelegramEditor v-model="form.welcome_message" :rows="3" :disabled="saving"
            switchable :rich="form.welcome_text_type === 'html'"
            @update:rich="form.welcome_text_type = $event ? 'html' : 'plain'" />
        </el-form-item>

        <el-form-item label="欢迎媒体类型">
          <el-select v-model="form.welcome_media_type" :disabled="uploadingMedia || saving">
            <el-option label="纯文本" value="text" />
            <el-option label="图片 photo" value="photo" />
            <el-option label="视频 video" value="video" />
            <el-option label="文件 document" value="document" />
            <el-option label="动画 animation" value="animation" />
            <el-option label="音频 audio" value="audio" />
            <el-option label="语音 voice" value="voice" />
          </el-select>
        </el-form-item>

        <el-form-item label="欢迎媒体">
          <div class="upload-field">
            <div class="upload-actions">
              <el-upload
                accept="image/*,video/*,audio/*,.pdf,.doc,.docx,.xls,.xlsx,.zip,.rar,.7z,.txt"
                :show-file-list="false"
                :http-request="uploadWelcomeMedia"
                :disabled="saving"
              >
                <request-button :disabled="saving">
                  {{ uploadingMedia ? "重新选择媒体" : "上传媒体" }}
                </request-button>
              </el-upload>
              <request-button
                v-if="form.welcome_media_file_id || uploadingMedia"
                :disabled="saving"
                @click="welcomeUpload.clear"
              >
                清空媒体
              </request-button>
            </div>
            <div v-if="uploadingMedia" class="field-tip" role="status">欢迎媒体上传中，完成后可保存。</div>
            <div v-else class="field-tip">
              上传后 /start 时优先发送媒体，欢迎文本作为 caption。已配置：{{ welcomeMediaLabel }}
            </div>
          </div>
        </el-form-item>

        <el-divider content-position="left">非营业时间</el-divider>

        <el-form-item label="非营业回复">
          <TelegramEditor v-model="form.off_hours_message" :rows="3" :disabled="saving"
            switchable v-model:rich="form.off_hours_is_html" />
        </el-form-item>

        <el-form-item label="营业时间">
          <div class="row">
            <el-switch v-model="form.business_hours_enabled" />
            <el-input-number v-model="form.business_start_hour" :min="0" :max="23" :precision="0" aria-label="营业开始小时" />
            <span>至</span>
            <el-input-number v-model="form.business_end_hour" :min="0" :max="23" :precision="0" aria-label="营业结束小时" />
          </div>
          <div class="field-tip">0 表示午夜。结束小时早于开始小时，按次日结束。</div>
        </el-form-item>

        <el-form-item label="状态">
          <el-select v-model="form.status">
            <el-option label="正常" value="enabled" />
            <el-option label="已禁用" value="disabled" />
            <el-option label="异常" value="error" />
          </el-select>
        </el-form-item>
      </el-form>

      <template #footer>
        <request-button :disabled="saving" @click="dialogVisible = false">取消</request-button>
        <request-button type="primary" :loading="saving" :disabled="uploadingMedia" @click="save">保存</request-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import TelegramEditor from "../../../frontend-shared/TelegramEditor.vue"
import { receptionLabels, supportIdentityDraft, supportIdentityError, supportBotLabel, supportPayload, supportReception, supportSwitchNotice } from "../../../frontend-shared/supportIdentity.mjs"
import { requireDeletedItem, requireSavedItem } from "../../../frontend-shared/formResult.mjs"
import { computed, onMounted, onScopeDispose, reactive, ref, watch } from "vue"
import { createSupportUpload } from "../../../frontend-shared/supportUpload.mjs"
import { ElMessage, ElMessageBox } from "element-plus"
import { Plus } from "@element-plus/icons-vue"
import {
  createSupportBot,
  deleteSupportBot,
  getSupportBots,
  testSupportBotItem,
  updateSupportBot,
  uploadSupportMedia,
} from "../api/support"
import BotSelect from "./BotSelect.vue"
import CopyText from "./CopyText.vue"
import ErrorText from "./ErrorText.vue"
import StatusTag from "./StatusTag.vue"
import AssetList from "./AssetList.vue"
import AssetIdentity from "./AssetIdentity.vue"
import AssetMore from "./AssetMore.vue"

const props = defineProps({
  bots: {
    type: Array,
    default: () => [],
  },
})

const items = ref([])
const loadError = ref("")
const dialogVisible = ref(false)
const loading = ref(false)
const saving = ref(false)
const attempted = ref(false)
const identityError = computed(() => attempted.value ? supportIdentityError(form) : "")
const uploadingMedia = ref(false)
const form = reactive(emptyForm())
const uploadWelcomeMedia = ref(null)
const welcomeUpload = createSupportUpload({
  form, active: () => dialogVisible.value && !saving.value, upload: uploadSupportMedia,
  setBusy: busy => { uploadingMedia.value = busy },
  notify: (type, message) => ElMessage({ type, message }),
})
watch(dialogVisible, visible => { if (!visible) welcomeUpload.reset() }, { flush: "sync" })
onScopeDispose(welcomeUpload.reset)
const stats = computed(() => ({
  total: items.value.length,
  polling: items.value.filter((item) => supportReception(item) === "enabled").length,
  error: items.value.filter((item) => item.status === "error").length,
}))
const welcomeMediaLabel = computed(() => {
  const value = form.welcome_media_file_id || ""
  if (!value) return "未上传"
  return value.replace("support_upload:", "")
})

onMounted(load)

function emptyForm() {
  return {
    id: null,
    name: "",
    bot_id: null,
    bot_mode: "bound",
    original_bot_id: null,
    bot_token: "",
    has_bot_token: false,
    price: "",
    support_group_chat_id: "",
    polling_enabled: false,
    welcome_message: "您好，欢迎咨询，请直接发送您的问题，客服会尽快回复您。",
    welcome_text_type: "plain",
    welcome_media_type: "text",
    welcome_media_file_id: "",
    off_hours_is_html: false,
    off_hours_message: "您好，当前客服不在线，我们会尽快回复您。",
    business_hours_enabled: false,
    business_start_hour: 9,
    business_end_hour: 22,
    backend_base_url: "",
    status: "enabled",
  }
}

let loadId = 0
async function load() {
  const id = ++loadId
  loading.value = true
  try {
    const res = await getSupportBots()
    if (id !== loadId) return
    items.value = res.data.items || []
    loadError.value = ""
  } catch (error) {
    if (id !== loadId || error?.code === "ERR_CANCELED") return
    if ([401, 403].includes(error?.response?.status)) items.value = []
    const detail = error?.response?.data?.detail
    loadError.value = typeof detail === "string" ? detail : "加载客服机器人失败，请重试。"
  } finally {
    if (id === loadId) loading.value = false
  }
}

function openCreate() {
  attempted.value = false
  Object.assign(form, emptyForm())
  if (!props.bots.some(bot => bot.enabled)) form.bot_mode = "independent"
  uploadWelcomeMedia.value = welcomeUpload.open()
  dialogVisible.value = true
}

function openEdit(row) {
  attempted.value = false
  Object.assign(form, {
    ...emptyForm(),
    ...row,
    bot_id: row.bot_id || null,
    ...supportIdentityDraft(row),
    polling_enabled: Boolean(row.polling_enabled),
    business_hours_enabled: Boolean(row.business_hours_enabled),
    business_start_hour: Number(row.business_start_hour ?? 9),
    business_end_hour: Number(row.business_end_hour ?? 22),
  })
  uploadWelcomeMedia.value = welcomeUpload.open()
  dialogVisible.value = true
}

async function save() {
  if (uploadingMedia.value || saving.value) return
  attempted.value = true
  if (!form.name.trim()) {
    ElMessage.warning("请填写名称")
    return
  }
  if (identityError.value) {
    ElMessage.warning(identityError.value)
    return
  }

  const payload = {
    ...supportPayload(form),
    name: form.name.trim(),
    price: form.price.trim(),
    support_group_chat_id: form.support_group_chat_id.trim(),
    welcome_text_type: normalizeWelcomeTextType(form.welcome_text_type),
  }

  const notice = supportSwitchNotice(form, payload)
  const original = items.value.find(item => item.id === form.id)
  const disabling = original && original.status !== "disabled" && (
    form.status === "disabled" || (original.polling_enabled && !form.polling_enabled)
  )
  if (notice || disabling) {
    const message = [notice, disabling && "保存后将停用此客服 Bot 的消息接收。"].filter(Boolean).join(" ")
    await ElMessageBox.confirm(message, notice ? "确认更换客服 Bot" : "确认停用", {
      type: "warning", confirmButtonText: "确定保存", cancelButtonText: "取消",
    })
  }

  saving.value = true
  try {
    if (form.id) {
      requireSavedItem(await updateSupportBot(form.id, payload), form.id, "客服 Bot")
      ElMessage.success("客服 Bot 已保存")
    } else {
      requireSavedItem(await createSupportBot(payload), null, "客服 Bot")
      ElMessage.success("客服 Bot 已新增")
    }

    dialogVisible.value = false
    await load()
  } finally {
    saving.value = false
  }
}

async function testBot(row) {
  const res = await testSupportBotItem(row.id)
  if (res.data.ok) {
    const bot = res.data.bot || {}
    const permission = res.data.group_permission
    const suffix = permission
      ? permission.ok
        ? "，客服群话题权限正常"
        : `，${permission.message || "客服群权限异常"}`
      : ""
    ElMessage.success(`检测成功：@${bot.username || bot.first_name || bot.id}${suffix}`)
  } else {
    ElMessage.error(res.data.message || "检测失败")
  }
}

async function togglePolling(row) {
  const result = await updateSupportBot(row.id, {
    polling_enabled: !row.polling_enabled,
    status: row.status === "disabled" ? "enabled" : row.status,
  })
  requireSavedItem(result, row.id, "客服 Bot")
  ElMessage.success("消息接收设置已更新")
  await load()
}

async function remove(row) {
  await ElMessageBox.confirm(`确定删除“${row.name}”的客服 Bot 配置？历史客户和消息不会删除。`, "确认删除", {
    type: "warning",
  })
  const res = await deleteSupportBot(row.id)
  requireDeletedItem(res, "客服 Bot")
  ElMessage.success("客服 Bot 已删除")
  await load()
}

function botUsername(row) {
  if (row?.bot_username) {
    const username = String(row.bot_username).trim()
    return username.startsWith("@") ? username : `@${username}`
  }

  const bot = props.bots.find((item) => Number(item.id) === Number(row.bot_id))
  const username = String(bot?.username || "").trim()

  return username ? (username.startsWith("@") ? username : `@${username}`) : ""
}

function normalizeWelcomeTextType(value) {
  return value === "html" ? "html" : "plain"
}

function welcomeTextTypeLabel(value) {
  return normalizeWelcomeTextType(value) === "html" ? "HTML" : "纯文本"
}
</script>

<style scoped>
.support-summary {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 4px 12px;
}
.failure { color: var(--el-color-danger-dark-2); }
.welcome-type-tag { margin-right: 6px; }
.support-form :deep(.el-form-item__content) { min-width: 0; }
.field-tip {
  margin-top: 6px;
  color: var(--el-text-color-regular);
  font-size: 13px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}
.upload-field { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.upload-actions, .row { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
@media (max-width: 560px) {
  .support-form :deep(.el-form-item) { flex-direction: column; }
  .support-form :deep(.el-form-item__label) { justify-content: flex-start; }
  .support-form :deep(.el-input-number) { width: 104px; }
}
</style>
