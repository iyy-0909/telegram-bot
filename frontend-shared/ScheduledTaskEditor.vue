<template>
  <component
    :is="mobile ? ElDrawer : ElDialog"
    v-model="visible" class="schedule-editor" :title="title"
    v-bind="mobile ? { direction: 'btt', size: '92dvh' } : { alignCenter: true, width: 'min(820px, calc(100vw - 24px))' }"
    :class="{ 'form-dialog': !mobile }" append-to-body destroy-on-close
    :close-on-click-modal="false" :show-close="!saving" :close-on-press-escape="!saving"
  >
    <el-form ref="form" :model="draft" :rules="rules" label-position="top" class="schedule-form"
      :disabled="saving" scroll-to-error :scroll-into-view-options="{ block: 'center' }" @submit.prevent="save">
      <el-alert v-if="task?.last_error" type="warning" :title="'上次执行提示 · ' + task.last_error" :closable="false" />
      <div v-if="canClone && !task" class="source-toggle">
        <div>
          <label for="scheduled-clone">克隆其他频道</label>
          <p class="hint">{{ draft.clone ? '从源帖子读取内容，相册整组发送。' : '自行编写消息，可附带视频。' }}</p>
        </div>
        <el-switch id="scheduled-clone" :model-value="!!draft.clone" aria-label="克隆其他频道"
          :disabled="saving" @update:model-value="changeSource" />
      </div>
      <template v-if="draft.clone">
        <div v-if="loadingOptions" class="hint" role="status">正在读取采集账号…</div>
        <el-alert v-else-if="optionsError" type="error" :title="optionsError" :closable="false">
          <request-button link type="primary" @click="loadOptions">重新加载</request-button>
        </el-alert>
        <el-alert v-else-if="!options.accounts.length" title="没有可用的采集账号，请先在账号管理中启用账号。" type="warning" :closable="false" />
        <el-form-item label="源帖子链接" prop="clone.source_url">
          <el-input v-model="draft.clone.source_url" placeholder="https://t.me/example/123" inputmode="url" autocapitalize="off" clearable />
        </el-form-item>
        <div class="clone-source">
          <el-form-item label="采集账号" prop="clone.account_id">
            <el-select v-model="draft.clone.account_id" :loading="loadingOptions" filterable placeholder="请选择可读取源帖的账号">
              <el-option v-for="a in options.accounts" :key="a.id" :label="a.name" :value="a.id" />
            </el-select>
          </el-form-item>
          <el-form-item label="任务名称（可选）">
            <el-input v-model="draft.clone.name" placeholder="方便日后搜索" maxlength="100" />
          </el-form-item>
        </div>
      </template>
      <div class="schedule-destination">
        <el-form-item v-if="draft.clone" label="目标频道" prop="channelIds">
          <ChannelSelect v-model="draft.channelIds" multiple :channels="choices" value-key="id" fit-input-width
            :format-label="c => scheduleDestination(c, chosenBot)"
            placeholder="可多选，使用各频道绑定的 Bot" />
          <div v-if="draft.channelIds.length" class="hint">依次发送至 {{ selectedNames }}</div>
        </el-form-item>
        <el-form-item v-else label="目标频道" prop="my_channel_id">
          <ScheduledChannelSelect v-model="draft.my_channel_id" :channels="choices" :disabled="saving" />
          <div v-if="channel" class="hint">发送至 {{ scheduleDestination(channel) }}</div>
          <div v-else-if="draft.my_channel_id" class="hint">
            {{ task?.channel_title }} 已不可用，请重新选择频道。
          </div>
        </el-form-item>

        <el-form-item label="发送频率（北京时间）" prop="repeat">
          <el-radio-group v-model="draft.repeat">
            <el-radio-button value="once">仅一次</el-radio-button>
            <el-radio-button value="daily">每天循环</el-radio-button>
            <el-radio-button value="interval">固定间隔</el-radio-button>
          </el-radio-group>
        </el-form-item>
      </div>
      <div v-if="draft.clone" class="clone-source">
        <el-form-item v-if="task" label="分发 Bot（可选）" prop="clone.bot_id">
          <el-select v-model="draft.clone.bot_id" filterable clearable placeholder="使用各频道绑定的 Bot">
            <el-option v-for="bot in options.bots" :key="bot.id" :label="bot.name" :value="bot.id" />
          </el-select>
          <div v-if="draft.clone.bot_id" class="hint">请确保该 Bot 在所有目标频道都有发帖权限。</div>
        </el-form-item>
        <el-form-item v-if="draft.channelIds.length > 1" label="目标间隔（秒）" prop="clone.target_delay">
          <el-input-number v-model="draft.clone.target_delay" :min="1" :precision="0" />
        </el-form-item>
      </div>
      <el-form-item v-if="draft.clone && draft.repeat === 'once'" label="发送方式">
        <el-radio-group v-model="draft.send_now" aria-label="发送方式">
          <el-radio-button :value="false">定时发送</el-radio-button>
          <el-radio-button :value="true">立即发送</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <div v-if="!immediate" class="timing" :class="{ recurring: isInterval }">
        <el-form-item :label="draft.repeat === 'once' ? '发送日期' : '开始日期'" prop="schedule_date">
          <el-input v-model="draft.schedule_date" type="date" />
        </el-form-item>
        <el-form-item :label="isInterval ? '首次发送时间' : '发送时间'" prop="send_time">
          <el-input v-model="draft.send_time" type="time" />
        </el-form-item>
        <el-form-item v-if="isInterval" label="发送间隔" prop="intervalValue" class="interval-field">
          <div class="interval-input">
            <el-input v-model="draft.intervalValue" aria-label="间隔数值" placeholder="正整数" inputmode="numeric" />
            <el-select v-model="draft.intervalUnit" aria-label="间隔单位">
              <el-option v-for="unit in intervalUnits" :key="unit.minutes" :label="unit.label" :value="unit.minutes" />
            </el-select>
          </div>
        </el-form-item>
        <el-form-item v-else label="补发截止（可选）" prop="end_time">
          <el-input v-model="draft.end_time" type="time" clearable />
        </el-form-item>
      </div>
      <p v-if="immediate" class="hint">确认后立即加入发送队列，只发送一次。视频处理可能需要一些时间。</p>
      <p v-else-if="isInterval" class="hint">
        <template v-if="minutes">从首次发送起，{{ intervalLabel(minutes) }}发送一次，跨天继续。</template>
        服务恢复时只补发最近 10 分钟内的最后一期。
      </p>
      <p v-else class="hint">到点发送一次。服务中断时可在截止前补发，留空默认允许延后 10 分钟。</p>

      <el-collapse v-if="draft.clone" class="processing">
        <el-collapse-item title="内容处理、AI 改写与模板" name="settings">
          <div class="clone-fields">
            <CloneContentFields :local-form="draft.clone" :templates="options.templates" :ai-prompts="options.prompts" />
          </div>
        </el-collapse-item>
      </el-collapse>
      <template v-else>
        <el-form-item label="视频附件">
          <ScheduledTaskVideo v-if="visible" v-model:file="videoFile" v-model:removed="removeVideo"
            :api="api" :task="task" :disabled="saving" />
        </el-form-item>
        <div v-if="visible && douyinApi" class="copy-tools">
          <DouyinCopy :api="douyinApi" :apply-draft="applyDouyinDraft" :initial-file="videoFile"
            :has-task-video="withVideo" :disabled="saving" />
          <span class="hint">生成后可填入下方编辑，保存任务后才会按计划发送。</span>
        </div>
        <el-form-item :label="withVideo ? '视频文案' : '消息内容'" prop="content" :error="limitError">
          <!-- Native maxlength silently discards the end of a pasted draft. -->
          <TelegramEditor v-model="draft.content" switchable v-model:rich="draft.content_is_html"
            :disabled="saving" :rows="4" :aria-invalid="!!limitError"
            :placeholder="withVideo ? '输入与视频一起发送的文案' : '输入要发送到频道的文字'" resize="vertical" />
          <span class="hint content-count">{{ draft.content.length }} / {{ contentLimit }}</span>
        </el-form-item>
      </template>
      <div v-if="!immediate && (!task || rearm)" class="enabled-row">
        <el-switch v-model="draft.enabled" active-text="启用任务" />
      </div>
      <p v-else-if="!immediate && !draft.enabled" class="hint">任务已暂停。保存后可在任务列表恢复。</p>
      <div class="button-header">
        <strong>底部按钮 <small>{{ draft.buttons.length }} / 8</small></strong>
        <request-button link type="primary" :icon="Plus" :disabled="saving || draft.buttons.length >= 8"
          @click="addButton">添加按钮</request-button>
      </div>
      <p v-if="!draft.buttons.length" class="hint">可添加链接按钮，读者点击后打开你填写的网址。</p>
      <div v-for="(button, i) in draft.buttons" :key="i" class="button-row">
        <el-form-item label="按钮文字" :prop="'buttons.' + i + '.text'" :rules="textRule">
          <el-input v-model="button.text" placeholder="例如 查看详情" />
        </el-form-item>
        <el-form-item label="跳转链接" :prop="'buttons.' + i + '.url'" :rules="urlRule">
          <el-input v-model="button.url" placeholder="https://t.me/…" inputmode="url" autocapitalize="off" />
        </el-form-item>
        <request-button link type="danger" :icon="Delete" :aria-label="'移除按钮 ' + (i + 1)"
          :disabled="saving" @click="removeButton(i)">移除</request-button>
      </div>
      <section v-if="draft.buttons.length" class="preview" aria-label="消息预览">
        <div class="hint">按钮预览 · 点击按钮可打开链接</div>
        <TelegramTextPreview v-if="draft.content_is_html && !draft.clone" class="preview-content" :text="draft.content" styled />
        <div v-else class="preview-content">{{ draft.clone ? draft.clone.source_url || '源帖子内容' : draft.content || '消息内容' }}</div>
        <a v-for="(button, i) in draft.buttons" :key="i" :title="button.url.trim()"
          :href="buttonUrlValid(button.url) ? button.url.trim() : undefined" target="_blank" rel="noopener noreferrer">
          <span>{{ button.text.trim() || '按钮文字' }}</span><el-icon><TopRight /></el-icon>
        </a>
      </section>
    </el-form>
    <template #footer>
      <el-alert v-if="error" type="error" show-icon :closable="false" :title="error" />
      <div class="editor-actions">
        <span class="next-time" role="status">
          <template v-if="uploadPercent !== null">{{ uploadPercent < 100 ? '上传视频 ' + uploadPercent + '%' : '正在保存任务…' }}</template>
          <template v-else-if="immediate">{{ draft.channelIds.length ? '立即发送至 ' + draft.channelIds.length + ' 个频道' : '请选择目标频道' }}</template>
          <template v-else-if="!draft.enabled">保存后仍为暂停状态</template>
          <template v-else-if="isInterval && !minutes">请填写有效的发送间隔</template>
          <template v-else-if="nextTime">下次发送 <b>{{ nextTime }}</b></template>
          <template v-else>请选择未来的发送时间</template>
        </span>
        <request-button :disabled="saving" @click="visible = false">取消</request-button>
        <request-button v-if="conflict" type="primary" :disabled="saving" :loading="saving" @click="review">
          {{ conflict === "revision" ? "保留修改并核对" : "刷新频道" }}
        </request-button>
        <request-button v-else type="primary" :disabled="saving || !canSave" :loading="saving" @click="save">
          {{ immediate ? '确认发送' : rearm ? '重新安排' : '保存' }}
        </request-button>
      </div>
    </template>
  </component>
</template>

<script setup>
import TelegramEditor from "./TelegramEditor.vue"
import { computed, defineComponent, h, inject, nextTick, ref, watch } from "vue"
import { lazyView } from "./lazyView.mjs"
import { createTelegramTextPreview } from "./telegramPreview.mjs"
import { ElDialog, ElDrawer, ElMessage, ElMessageBox } from "element-plus"
import { Delete, Plus, TopRight } from "@element-plus/icons-vue"
import ChannelSelect from "./ChannelSelect.vue"
import { watermarkError } from "./videoWatermark.mjs"
import CloneContentFields from "./CloneContentFields.vue"
import ScheduledChannelSelect from "./ScheduledChannelSelect.vue"
import ScheduledTaskVideo from "./ScheduledTaskVideo.vue"
import {
  buttonUrlValid, cloneDraft, validSource, deadlineError, nextSchedule, scheduleDraft, scheduleError,
  intervalLabel, intervalMinutes, intervalUnits, sendsImmediately, scheduleContentError, scheduleContentLimit,
  videoFileError, switchScheduleSource,
} from "./scheduledTasks.mjs"
import {
  draftForEdit, receiptText, rebaseSchedule, scheduleConfirmation, scheduleDestination,
  ScheduleInputError, scheduleSubmission,
} from "./scheduledSubmission.mjs"

const DouyinCopy = lazyView(() => import("./DouyinCopy.vue"))
const props = defineProps({
  canClone: Boolean,
  douyinApi: Object,
  api: { type: Object, required: true },
  channels: { type: Array, required: true },
  requestScope: String,
  refresh: { type: Function, required: true },
  mobile: Boolean,
})
const emit = defineEmits(["saved"])
const settings = inject("aiSettings")
const defaultProvider = computed(() => settings.value?.default_provider)
const form = ref()
const task = ref(null)
const choices = ref([])
const conflict = ref("")
let original
const draft = ref(scheduleDraft())
const visible = ref(false)
const TelegramTextPreview = createTelegramTextPreview({ defineComponent, h })
const saving = ref(false)
const error = ref("")
const videoFile = ref(null)
const removeVideo = ref(false)
const uploadPercent = ref(null)
const withVideo = computed(() => !draft.value.clone && !!(videoFile.value || (task.value?.video && !removeVideo.value)))
const videoError = computed(() => !draft.value.clone && videoFileError(videoFile.value))
const contentLimit = computed(() => scheduleContentLimit(withVideo.value))
const limitError = computed(() => draft.value.content.length > contentLimit.value
  ? scheduleContentError(draft.value.content, withVideo.value) : "")
const rearm = computed(() => ["completed", "missed", "failed"].includes(task.value?.status))
const emptyOptions = { accounts: [], bots: [], templates: [], prompts: [] }
const options = ref(emptyOptions)
const loadingOptions = ref(false)
const optionsError = ref("")
const canSave = computed(() => draft.value.clone
  ? props.canClone && !loadingOptions.value && !optionsError.value && options.value.accounts.length > 0
  : !videoError.value && !limitError.value)
let previousClone
let generation = 0
const chosenBot = computed(() => options.value?.bots.find(bot => bot.id === draft.value.clone?.bot_id))
const title = computed(() => !task.value ? "新增定时任务"
  : (rearm.value ? "重新安排" : "编辑") + (draft.value.clone ? "单条克隆" : "定时任务"))
const selectedNames = computed(() => draft.value.channelIds.map(id => {
  const c = choices.value.find(c => c.id === id)
  return scheduleDestination(c, chosenBot.value)
}).join("、"))
const channel = computed(() => choices.value.find(row => row.id === draft.value.my_channel_id))
const immediate = computed(() => sendsImmediately(draft.value))
const isInterval = computed(() => draft.value.repeat === "interval")
const minutes = computed(() => intervalMinutes(draft.value))
const nextTime = computed(() => nextSchedule(draft.value))

function fieldRule(validate, required = true) {
  return {
    required, trigger: "blur",
    validator(_, value, callback) {
      const message = validate(value)
      callback(message ? new Error(message) : undefined)
    },
  }
}
const rules = {
  "clone.source_url": fieldRule(value => !validSource(value || "") && "请输入带有消息编号的 Telegram 帖子链接"),
  "clone.account_id": fieldRule(value => !options.value.accounts.some(a => a.id === value) && "请选择可用的采集账号"),
  "clone.bot_id": fieldRule(value => value && !chosenBot.value && "请重新选择分发 Bot", false),
  "clone.target_delay": fieldRule(value => (!value || value < 1) && "请填写目标间隔"),
  channelIds: fieldRule(ids => (!ids?.length || ids.some(id => !choices.value.some(c => c.id === id))) && "请选择可用的目标频道"),
  my_channel_id: fieldRule(() => !channel.value && "请选择可用频道"),
  repeat: { required: true, message: "请选择发送频率", trigger: "change" },
  schedule_date: { required: true, message: "请选择日期", trigger: "blur" },
  intervalValue: fieldRule(() => !minutes.value && "请输入有效的正整数，最短 1 分钟"),
  send_time: fieldRule(value => !value ? "请选择时间" :
    draft.value.repeat === "once" && draft.value.schedule_date && !nextSchedule(draft.value) && "请选择未来的时间"),
  end_time: fieldRule(() => deadlineError(draft.value), false),
  content: fieldRule(value => scheduleContentError(value, withVideo.value)),
}
const textRule = fieldRule(value => !value.trim() ? "请输入按钮文字" :
  ([...value.trim()].length > 64 || /[\u0000-\u001f\u007f]/.test(value.trim())) && "最多 64 个字符，不能换行")
const urlRule = fieldRule(value => !buttonUrlValid(value) && "请输入有效的 http://、https:// 或 tg:// 链接")

watch(() => draft.value.repeat, repeat => {
  if (repeat !== "once" && draft.value.clone) draft.value.send_now = false
})
watch(minutes, () => form.value?.clearValidate("intervalValue"))
watch(withVideo, () => {
  if (visible.value && !draft.value.clone && draft.value.content) form.value?.validateField("content").catch(() => {})
})
watch(visible, open => {
  if (!open) {
    generation++
    previousClone = null
    videoFile.value = null
    removeVideo.value = false
  }
})
watch(() => [draft.value.repeat, draft.value.schedule_date, draft.value.send_time], () => {
  form.value?.clearValidate(["send_time", "end_time"])
})

function open(row = null, channelId = null) {
  if (visible.value || saving.value || (row?.clone && !props.canClone)) return
  generation++
  task.value = row
  previousClone = null
  videoFile.value = null
  removeVideo.value = false
  options.value = emptyOptions
  optionsError.value = ""
  loadingOptions.value = false
  // The form keeps the exact versions displayed at open, even if the list reloads.
  choices.value = props.channels
  conflict.value = ""
  original = draftForEdit(row)
  draft.value = structuredClone(original)
  if (!row && channelId) draft.value.my_channel_id = channelId
  error.value = ""
  visible.value = true
  if (row?.clone) loadOptions()
}

async function loadOptions() {
  if (!props.canClone || loadingOptions.value) return
  const current = generation
  loadingOptions.value = true
  optionsError.value = ""
  try {
    const { data } = await props.api.cloneOptions()
    if (generation !== current) return
    options.value = { ...emptyOptions, ...data }
    const clone = draft.value.clone || previousClone
    if (clone && !task.value && !clone.account_id) {
      const accounts = options.value.accounts
      clone.account_id = accounts.find(item => item.is_default)?.id ?? accounts[0]?.id
    }
  } catch (e) {
    if (generation === current) optionsError.value = scheduleError(e)
  } finally {
    if (generation === current) loadingOptions.value = false
  }
}

// The provider list may arrive after the editor has opened. Apply the default
// once, without replacing either an existing task or a user's explicit choice.
watch(defaultProvider, (id, previous) => {
  const clone = draft.value.clone || previousClone
  if (id && !previous && !task.value && clone) clone.ai_rewrite_provider = id
})

function changeSource(enabled) {
  if (saving.value || task.value || !props.canClone || enabled === !!draft.value.clone) return
  if (!enabled) previousClone = draft.value.clone
  switchScheduleSource(draft.value, enabled ? previousClone || cloneDraft(null, options.value.accounts, defaultProvider.value).clone : null)
  error.value = ""
  form.value?.clearValidate()
  if (enabled && (!options.value.accounts.length || optionsError.value)) loadOptions()
}

async function applyDouyinDraft(text, video) {
  if (!visible.value || !props.douyinApi || draft.value.clone || saving.value) return false
  const current = generation
  const file = video && (video instanceof File ? video : new File([video], "抖音视频.mp4", { type: video.type || "video/mp4" }))
  const issue = videoFileError(file) || scheduleContentError(text, file || withVideo.value)
  if (issue) {
    ElMessage.warning(issue)
    return false
  }
  const replacing = []
  if (draft.value.content.trim() && (draft.value.content !== text || draft.value.content_is_html)) replacing.push("文案")
  if (file && withVideo.value && file !== videoFile.value) replacing.push("视频")
  if (replacing.length) {
    try {
      await ElMessageBox.confirm("将替换当前任务中的" + replacing.join("和") + "，确定填入吗？", "填入抖音文案", {
        confirmButtonText: "确认填入", cancelButtonText: "保留原内容",
      })
    } catch { return false }
  }
  if (generation !== current || !visible.value || draft.value.clone || !props.douyinApi || saving.value) return false
  if (file) {
    removeVideo.value = false
    videoFile.value = file
  }
  draft.value.content = text
  draft.value.content_is_html = false
  error.value = ""
  form.value?.clearValidate("content")
  ElMessage.success(file ? "已填入文案和视频，请核对后保存" : "已填入文案，请核对后保存")
  return true
}

async function addButton() {
  draft.value.buttons.push({ text: "", url: "" })
  await nextTick()
  form.value.$el.querySelector(".button-row:last-of-type input")?.focus()
}

function removeButton(index) {
  form.value.clearValidate(draft.value.buttons.flatMap((_, i) => [`buttons.${i}.text`, `buttons.${i}.url`]))
  draft.value.buttons.splice(index, 1)
}

async function review() {
  if (saving.value || !conflict.value) return
  saving.value = true
  try {
    const latest = await props.refresh()
    if (!latest) {
      error.value = "暂时无法刷新，修改内容已保留，请重试。"
      return
    }
    if (conflict.value === "revision") {
      const row = latest.items.find(item => item.id === task.value.id)
      if (!row || row.status === "sending") {
        error.value = row ? "任务正在发送，请稍后核对。" : "任务已不可用，请先复制需要保留的内容。"
        return
      }
      draft.value = rebaseSchedule(original, draft.value, row)
      task.value = row
      original = draftForEdit(row)
    }
    // Refreshing the list alone never confirms a new target on the user's behalf.
    choices.value = latest.channels
    draft.value.my_channel_id = null
    if (draft.value.clone) {
      draft.value.channelIds = []
      draft.value.clone.bot_id = null
      await loadOptions()
    }
    conflict.value = ""
    error.value = "修改内容已保留。请重新选择目标频道，核对发送 Bot 和任务状态。"
    await nextTick()
    form.value?.scrollToField(draft.value.clone ? "channelIds" : "my_channel_id")
  } finally {
    saving.value = false
  }
}

async function save() {
  if (!visible.value || saving.value || !canSave.value || conflict.value) return
  saving.value = true
  error.value = ""
  const confirmation = scheduleConfirmation(props.requestScope)
  let requestId
  try {
    if (!await form.value.validate().catch(() => false)) return
    if (draft.value.clone?.ai_rewrite_enabled && !defaultProvider.value) {
      error.value = "请刷新供应商列表后再保存 AI 改写设置。"
      return
    }
    error.value = watermarkError(draft.value.clone?.video_watermark)
    if (error.value) return
    if (task.value?.video && (removeVideo.value || videoFile.value)) {
      const action = removeVideo.value ? "移除" : "替换"
      await ElMessageBox.confirm(`保存后将${action}原视频「${task.value.video.name}」，此操作无法撤销。`, action + "视频", {
        type: "warning", confirmButtonText: "确认" + action, cancelButtonText: "返回编辑",
      })
    }
    const payload = scheduleSubmission(draft.value, {
      task: task.value, original, channels: choices.value, bot: chosenBot.value, removeVideo: removeVideo.value,
    })
    if (payload.send_now) {
      requestId = confirmation.begin()
      payload.request_id = requestId
    }
    const file = draft.value.clone ? null : videoFile.value
    if (file) uploadPercent.value = 0
    const progress = ({ loaded, total }) => {
      if (total && saving.value) uploadPercent.value = Math.floor(loaded * 100 / total)
    }
    const { data: { item } } = task.value
      ? await props.api.update(task.value.id, payload, file, progress)
      : await props.api.create(payload, file, progress)
    if (!item?.id) throw new Error("没有收到任务编号，请先核对提交结果。")
    confirmation.clear(requestId)
    visible.value = false
    const name = item.clone ? "单条克隆" : "定时任务"
    emit("saved", requestId ? receiptText(item) : name + (item.enabled ? "已安排" : "已保存，仍为暂停状态"))
    await props.refresh()
  } catch (e) {
    if (e === "cancel" || e === "close") return
    if (e instanceof ScheduleInputError) {
      error.value = e.message
      return
    }
    const status = e.response?.status
    const reason = e.response?.headers?.["x-schedule-conflict"]
    if (["destination", "revision"].includes(reason)) conflict.value = reason
    confirmation.rejected(requestId, status, reason)
    if (requestId && reason === "request") {
      error.value = "当前草稿与上次确认的内容不同，本次未另建任务。请返回列表，刷新后核对原任务。"
    } else if (requestId && reason === "deleted") {
      error.value = "上次确认的任务已删除，本次未重新创建。请返回列表并刷新。"
    } else if (requestId && confirmation.pending() === requestId) {
      error.value = "提交结果待确认。再次点击确认将复用本次编号，刷新页面也可查询结果。"
    } else {
      error.value = withVideo.value && (!status || status >= 500)
        ? "未能确认提交结果，请先刷新任务列表核对，避免重复发送。"
        : scheduleError(e, withVideo.value)
    }
  } finally {
    uploadPercent.value = null
    saving.value = false
  }
}

defineExpose({ open, visible })
</script>

<style scoped>
:global(.schedule-editor .el-drawer__header) { margin-bottom: 0; color: var(--el-text-color-primary); }
:global(.schedule-editor .el-drawer__footer) {
  border-top: 1px solid var(--el-border-color-lighter);
  padding-block: 14px calc(14px + env(safe-area-inset-bottom));
}
.source-toggle, .copy-tools { display: flex; align-items: center; gap: 12px; margin-bottom: 16px; }
.source-toggle { justify-content: space-between; border-bottom: 1px solid var(--el-border-color-lighter); padding-bottom: 12px; }
.source-toggle label { font-weight: 600; cursor: pointer; }
.source-toggle .hint { margin: 4px 0 0; }
.copy-tools .hint { margin: 0; }
.content-count { width: 100%; text-align: right; }
.enabled-row, .processing { margin-bottom: 16px; }
.processing :deep(.el-collapse-item__header) { color: var(--el-color-primary-dark-2); font-weight: 600; }
.clone-fields { display: grid; gap: 12px; grid-template-columns: minmax(0, 1fr); }
@media (min-width: 720px) {
  .clone-source { display: grid; grid-template-columns: 1fr 1fr; gap: 20px; }
}
.schedule-form { min-width: 0; overflow-wrap: anywhere; }
.schedule-destination { display: grid; grid-template-columns: minmax(0, 1fr); }
@media (min-width: 720px) {
  .schedule-destination { grid-template-columns: minmax(0, 1fr) auto; gap: 20px; }
}
.schedule-form > .el-alert { margin-bottom: 16px; }
.schedule-form :deep(.el-form-item__error) { position: static; line-height: 1.35; }
.schedule-form .el-form-item { min-width: 0; }
.hint, .button-header small {
  font-size: var(--el-font-size-small);
  font-weight: 400;
  color: var(--el-text-color-regular);
  line-height: 1.5;
}
.interval-input { display: grid; grid-template-columns: minmax(0, 1fr) 100px; gap: 8px; width: 100%; }
.timing.recurring { grid-template-columns: 1.2fr 1fr 1.35fr; }
.hint { margin: 6px 0 0; }
p.hint { margin: 0 0 16px; }
.timing, .button-row { display: grid; grid-template-columns: 1.2fr 1fr 1.08fr; gap: 12px; }
.timing .el-form-item { margin-bottom: 8px; }
.button-row { grid-template-columns: 1fr 1.65fr auto; }
.button-row .el-button { margin-top: 29px; height: 32px; }
.button-header, .editor-actions { display: flex; align-items: center; gap: 10px; }
.button-header { justify-content: space-between; margin-bottom: 8px; }
.button-header small { margin-left: 6px; }
.preview { padding: 12px; background: var(--el-fill-color-light); border-radius: var(--el-border-radius-base); }
.preview .hint { margin-top: 0; }
.preview-content { white-space: pre-wrap; line-height: 1.5; max-height: 140px; overflow: auto; margin-block: 8px; }
.preview a {
  position: relative; display: block; text-align: center; padding: 10px 32px; margin-top: 4px;
  color: var(--el-text-color-secondary); border-radius: var(--el-border-radius-base);
  background: var(--el-bg-color); text-decoration: none;
}
.preview a[href] { color: var(--el-color-primary-dark-2); }
.preview a[href]:hover { text-decoration: underline; }
.preview a .el-icon { position: absolute; top: 10px; right: 10px; }
.editor-actions .el-button { margin: 0; }
.el-alert + .editor-actions { margin-top: 10px; }
.next-time { margin-right: auto; font-size: var(--el-font-size-small); text-align: left; }
.next-time b { display: inline-block; color: var(--el-text-color-primary); }
@media (max-width: 540px) {
  :global(.schedule-editor) { --el-drawer-padding-primary: 14px; }
  .schedule-form :deep(.el-input__inner), .schedule-form :deep(.el-textarea__inner) { font-size: 16px; }
  .schedule-form :deep(.el-input__wrapper), .schedule-form :deep(.el-select__wrapper),
  .schedule-form :deep(.el-radio-button__inner), .schedule-form .el-button, .editor-actions .el-button { min-height: 40px; }
  .schedule-form :deep(.el-radio-button__inner) { display: flex; align-items: center; }
  .timing, .timing.recurring { grid-template-columns: 1fr 1fr; row-gap: 4px; }
  .timing:not(.recurring) > :first-child, .interval-field { grid-column: 1 / -1; }
  .schedule-form :deep(.el-radio-button__inner) { padding-inline: 10px; }
  .button-row { grid-template-columns: 1fr auto; row-gap: 0; }
  .button-row > :nth-child(2) { grid-column: 1 / -1; grid-row: 2; }
  .button-row > :first-child { margin-bottom: 10px; }
  .editor-actions { gap: 6px; }
}
</style>
