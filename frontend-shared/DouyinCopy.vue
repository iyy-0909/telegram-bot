<template>
  <request-button type="primary" plain native-type="button" class="douyin-entry"
    :disabled="disabled" @click="show">抖音文案</request-button>
  <el-dialog v-model="open" title="抖音视频生成频道配文" class="form-dialog douyin-dialog"
    width="min(560px, calc(100vw - 24px))" align-center append-to-body
    :close-on-click-modal="false" :close-on-press-escape="!applying" :show-close="!applying" @close="close">
    <el-form label-position="top" :disabled="busy || applying || disabled" @submit.stop.prevent="generate()">
      <el-form-item v-if="!file" label="抖音分享链接" :error="inputError">
        <el-input v-model="share" type="textarea" :rows="3" resize="none"
          placeholder="粘贴视频链接或整段抖音分享文字" @input="inputError = ''" />
      </el-form-item>
      <div class="source-choice">
        <input ref="picker" hidden type="file" accept="video/*" @change="choose" />
        <span v-if="file">{{ file.name }}</span>
        <request-button v-else type="primary" plain :disabled="busy" native-type="button" @click="generate(true)">
          下载视频
        </request-button>
        <el-button v-if="file" type="primary" link @click="file = null">改用链接</el-button>
        <el-button v-if="!file || applyDraft" type="primary" link @click="picker.click()">
          {{ file ? "更换视频" : "选择本地视频" }}
        </el-button>
      </div>
      <el-form-item label="模型供应商" class="copy-provider">
        <el-skeleton v-if="loadingSettings" :rows="1" animated aria-label="正在加载模型供应商" />
        <el-select v-else v-model="provider" aria-label="抖音文案模型供应商" placeholder="选择支持图片输入的模型供应商"
          :disabled="!available" filterable>
          <el-option v-for="item in profiles" :key="item.id" :value="item.id" :disabled="!item.configured"
            :label="item.name + ' · ' + douyinModel(item) + (item.configured ? '' : '（未配置）')" />
        </el-select>
      </el-form-item>
      <el-alert v-if="settingsError" type="error" :title="settingsError" :closable="false">
        <request-button link type="primary" @click="loadSettings">重新加载供应商</request-button>
      </el-alert>
      <el-alert v-else-if="!loadingSettings && !available" type="info" :closable="false"
        title="请先在 AI 配置中保存供应商密钥。仍可单独下载视频。" />
      <p class="copy-note">
        支持 5 分钟以内的视频。{{ file ? "读取本地视频" : media ? "复用已下载的视频" : "生成时自动下载视频" }}，把抽样画面、转写和文字交给所选 AI，按专属提示词写成频道配文。
        最多自动修正一次，每次调用都可能计费。{{ applyDraft ? "保存并启用任务后才会按计划发送。" : "发送前需确认。" }}
      </p>
      <el-collapse v-if="source || error" class="sources">
        <el-collapse-item name="materials" title="查看转写稿与补充说明">
          <div v-if="media?.metadata?.title" class="material"><strong>作品标题</strong>{{ media.metadata.title }}</div>
          <div v-if="media?.metadata?.description" class="material"><strong>原配文</strong>{{ media.metadata.description }}</div>
          <el-form-item v-if="media?.sheets" label="语音转写">
            <el-input v-model="transcript" type="textarea" :rows="4" placeholder="没有转写内容，可手动补充视频中的对白" />
          </el-form-item>
          <el-form-item label="补充说明（选填）">
            <el-input v-model="notes" type="textarea" :rows="2" placeholder="例如场所名称、视频主题或需要保留的事实" />
          </el-form-item>
          <span v-if="hasResult">修改后请重新生成文案。</span>
        </el-collapse-item>
      </el-collapse>
      <p v-if="speechHint" class="copy-note" role="status">{{ speechHint }}</p>
      <el-alert v-if="materialError || error" type="error" :title="materialError || error" show-icon :closable="false" />
      <p v-if="busy" class="copy-note" role="status">{{ stage }}</p>
      <div v-if="hasResult" ref="resultPanel" class="copy-result">
        <div class="result-label" role="status"><strong>{{ changed ? "上一条文案" : "频道配文草稿" }}</strong>
          <span>{{ draft.trim().length }} / 1024</span>
        </div>
        <el-input v-model="draft" type="textarea" aria-label="文案草稿" :autosize="{ minRows: 4, maxRows: 10 }" />
        <p v-if="lengthHint" class="copy-note limit-hint" role="status">{{ lengthHint }}</p>
        <p class="copy-note">{{ changed ? "素材或模型已变更，请重新生成。仍可复制上一次的草稿。" : applyDraft ? "可直接编辑，请核对内容后填入任务。" : "可直接编辑，请核对事实。复制时只包含正文。" }}</p>
      </div>
    </el-form>
    <template #footer>
      <request-button v-if="busy" @click="cancel">取消等待</request-button>
      <request-button :loading="busy && !downloadOnly" :disabled="busy || applying || disabled || !selected?.configured || !!materialError"
        :type="hasResult && !changed ? 'default' : 'primary'" @click="generate()">
        {{ busy && !downloadOnly ? "处理中" : hasResult ? "重新生成" : "生成文案" }}
      </request-button>
      <request-button v-if="hasResult && !busy" native-type="button" :disabled="applying || !draft.trim()" @click="copy">
        复制文案
      </request-button>
      <template v-if="applyDraft && hasResult && !busy && !changed">
        <request-button native-type="button" :disabled="!canApply || draft.trim().length > 1024" @click.stop.prevent="apply(true)">文案和视频一起填入</request-button>
        <request-button native-type="button" :disabled="!canApply" type="primary" @click.stop.prevent="apply(false)">填入文案</request-button>
      </template>
      <DouyinPublish v-if="!applyDraft && open" :api="api" :video="resultVideo" :text="draft"
        :ready="hasResult && !changed && !busy && !disabled" />
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, inject, nextTick, onBeforeUnmount, ref, shallowRef, watch } from "vue"
import { ElMessage, ElMessageBox } from "element-plus"
import { copyText } from "./clipboard.mjs"
import { providerProfiles } from "./aiProviders.mjs"
import DouyinPublish from "./DouyinPublish.vue"
import {
  audioTrack, captionMetadata, douyinModel, downloadDouyinVideo, draftLengthHint, initialDouyinProvider,
  materialIssue, readDouyinSource, readableError, shareLink, videoSheets,
} from "./douyinCopy.mjs"

const props = defineProps({
  api: { type: Object, required: true },
  applyDraft: Function,
  initialFile: File,
  hasTaskVideo: Boolean,
  disabled: Boolean,
})
const open = ref(false)
const aiSettings = inject("aiSettings", ref(null))
const fetchedSettings = shallowRef(null)
const provider = ref("")
const loadingSettings = ref(false)
const settingsError = ref("")
const hasProviders = value => Object.keys(value?.profiles || value?.providers || {}).length > 0
const settings = computed(() => hasProviders(aiSettings.value) ? aiSettings.value : fetchedSettings.value)
const profiles = computed(() => hasProviders(settings.value) ? providerProfiles(settings.value) : [])
const available = computed(() => profiles.value.some(item => item.configured))
const selected = computed(() => profiles.value.find(item => item.id === provider.value))
const profileVersion = computed(() => JSON.stringify([
  provider.value, douyinModel(selected.value), selected.value?.douyin_prompt, selected.value?.configured,
]))
let settingsRequest
const share = ref("")
const file = shallowRef(null)
const picker = ref()
const inputError = ref("")
const error = ref("")
const stage = ref("")
const downloadOnly = ref(false)
const draft = ref("")
const original = ref("")
const source = computed(() => file.value || shareLink(share.value))
const input = computed(() => file.value || share.value.trim())
const lastInput = shallowRef(null)
const hasResult = computed(() => !!original.value)
const resultPanel = ref(null)
const busy = computed(() => Boolean(stage.value))
const media = shallowRef(null)
const resultVideo = computed(() => media.value?.video)
const transcript = ref("")
const notes = ref("")
const materialError = computed(() => materialIssue(input.value, transcript.value, notes.value))
const lengthHint = computed(() => draftLengthHint(draft.value, props.hasTaskVideo))
const changed = computed(() => lastInput.value?.input !== input.value ||
  lastInput.value?.profile !== profileVersion.value ||
  lastInput.value?.transcript !== transcript.value || lastInput.value?.notes !== notes.value)
const speechHint = ref("")
const applying = ref(false)
const canApply = computed(() => !!props.applyDraft && open.value && !props.disabled && !applying.value &&
  !busy.value && hasResult.value && !changed.value && !!draft.value.trim() &&
  draft.value.trim().length <= (props.hasTaskVideo ? 1024 : 4096))
let controller

watch(profiles, items => {
  if (!items.length) return
  settingsError.value = ""
  if (!items.some(item => item.id === provider.value && item.configured)) {
    provider.value = initialDouyinProvider(items, settings.value?.default_provider)
  }
}, { immediate: true })
watch(profileVersion, () => {
  error.value = ""
  if (busy.value && !downloadOnly.value) {
    cancel()
    error.value = "模型配置已更新，请重新生成。"
  }
}, { flush: "sync" })

// The scheduled-task dialog can open before the AI settings page has loaded.
async function loadSettings() {
  if (loadingSettings.value || !open.value) return
  loadingSettings.value = true
  settingsError.value = ""
  settingsRequest = new AbortController()
  const { signal } = settingsRequest
  try {
    const { data } = await props.api.getDouyinSettings(signal)
    if (!signal.aborted) fetchedSettings.value = data
  } catch (err) {
    const message = await readableError(err)
    if (!signal.aborted && !hasProviders(aiSettings.value)) settingsError.value = message
  } finally {
    if (!signal.aborted) loadingSettings.value = false
  }
}

watch(input, () => {
  cancel()
  error.value = ""
}, { flush: "sync" })
watch(source, () => {
  media.value = null
  lastInput.value = null
  transcript.value = notes.value = speechHint.value = ""
}, { flush: "sync" })

// A task attachment is the default source. Reopening the dialog should preserve edits
// unless the attachment was changed outside it.
let previousFile
function show() {
  if (props.disabled || applying.value) return
  if (props.applyDraft && previousFile !== props.initialFile) {
    previousFile = props.initialFile
    file.value = previousFile || null
    share.value = ""
    inputError.value = ""
  }
  open.value = true
  if (!hasProviders(settings.value)) loadSettings()
  else if (!hasResult.value) provider.value = initialDouyinProvider(profiles.value, settings.value.default_provider)
}

async function apply(withVideo) {
  if (!canApply.value || (withVideo && draft.value.trim().length > 1024)) return
  applying.value = true
  error.value = ""
  try {
    const accepted = await props.applyDraft(draft.value.trim(), withVideo ? resultVideo.value : null)
    if (accepted === true) open.value = false
  } catch (e) {
    if (e !== "cancel" && e !== "close") error.value = await readableError(e)
  } finally {
    applying.value = false
  }
}

function choose(event) {
  const item = event.target.files?.[0]
  if (item) {
    file.value = item
    inputError.value = error.value = ""
  }
  event.target.value = ""
}

function cancel() {
  controller?.abort()
  controller = null
  stage.value = ""
}
function close() {
  cancel()
  settingsRequest?.abort()
  loadingSettings.value = false
  fetchedSettings.value = null
  settingsError.value = ""
}
onBeforeUnmount(close)

async function generate(saveOnly = false) {
  if (!open.value || props.disabled || applying.value || busy.value) return
  if (!saveOnly && (materialError.value || !selected.value?.configured)) return
  const current = input.value
  const profile = profileVersion.value
  inputError.value = error.value = ""
  if (!source.value) {
    inputError.value = "请粘贴一条抖音视频分享链接"
    return
  }
  if (!saveOnly && draft.value !== original.value) {
    try {
      await ElMessageBox.confirm("生成成功后会替换你编辑过的文案。", "重新生成", {
        confirmButtonText: "继续生成", cancelButtonText: "保留草稿",
      })
    } catch { return }
    if (!open.value || props.disabled || applying.value || busy.value ||
        input.value !== current || profileVersion.value !== profile) return
  }
  downloadOnly.value = saveOnly
  controller = new AbortController()
  const { signal } = controller
  try {
    if (!media.value) {
      stage.value = file.value ? "正在读取本地视频…" : "正在下载视频…"
      const material = await readDouyinSource(props.api, source.value, signal)
      signal.throwIfAborted()
      media.value = material
    }
    if (saveOnly) {
      downloadDouyinVideo(media.value.video)
      ElMessage.success("已开始下载，生成文案时会复用这条视频")
      return
    }
    if (!media.value.sheets) {
      const { video } = media.value
      stage.value = "正在提取视频画面…"
      const images = await videoSheets(video, signal)
      signal.throwIfAborted()
      stage.value = "正在识别人声…"
      let speech = ""
      let hint = ""
      try {
        const audio = await audioTrack(video)
        signal.throwIfAborted()
        if (audio) speech = (await props.api.transcribeDouyin(audio, signal)).data.text || ""
        hint = speech ? "已识别人声，可展开校对转写稿。" : "未识别到清晰人声，已使用画面和字幕。"
      } catch (e) {
        if (signal.aborted || [401, 403].includes(e.response?.status)) throw e
        hint = "音轨无法识别，本次使用画面和字幕，可手动补充对白。"
      }
      signal.throwIfAborted()
      transcript.value = speech
      speechHint.value = hint
      media.value = { ...media.value, sheets: images }
    }
    stage.value = selected.value.name + " 正在生成频道配文…"
    const metadata = captionMetadata(current, media.value)
    const { data } = await props.api.writeDouyinCopy(
      media.value.sheets, signal, transcript.value, notes.value, metadata, provider.value)
    signal.throwIfAborted()
    if (typeof data?.text !== "string" || !data.text.trim()) throw Error("未获得有效文案，请重试")
    draft.value = original.value = data.text.trim()
    lastInput.value = { input: current, transcript: transcript.value, notes: notes.value, profile }
    await nextTick()
    if (!signal.aborted) resultPanel.value?.scrollIntoView({ block: "nearest" })
  } catch (err) {
    const message = await readableError(err)
    if (!signal.aborted) error.value = message
  } finally {
    if (!signal.aborted) stage.value = ""
  }
}

async function copy() {
  if (await copyText(draft.value)) ElMessage.success("文案已复制")
  else ElMessage.warning("复制失败，请长按或选中文案手动复制")
}
</script>

<style scoped>
.source-choice, .result-label { display: flex; gap: 8px; align-items: center; justify-content: space-between; }
.source-choice span { min-width: 0; overflow-wrap: anywhere; }
.copy-provider { margin: 16px 0 8px; }
.copy-provider :deep(.el-select) { width: 100%; }
.copy-note, .source-choice span, .result-label span { font-size: var(--el-font-size-small); color: var(--el-text-color-regular); }
.copy-note { margin: 8px 0; line-height: 1.65; }
.limit-hint { color: var(--el-color-warning-dark-2); }
.material { white-space: pre-wrap; overflow-wrap: anywhere; margin-bottom: 12px; max-height: 8em; overflow: auto; }
.material strong { display: block; }
.copy-result { border-top: 1px solid var(--el-border-color-lighter); margin-top: 14px; padding-top: 14px; }
.result-label { margin-bottom: 8px; }
</style>
<style>
.el-dialog.douyin-dialog { display: flex; flex-direction: column; max-height: calc(100dvh - 32px); }
.douyin-dialog .el-dialog__body { min-height: 0; overflow: auto; }
.douyin-dialog .el-dialog__footer { display: flex; flex-wrap: wrap; gap: 8px; justify-content: flex-end; }
.douyin-dialog .el-dialog__footer .el-button { margin: 0; }
@media (max-width: 768px) {
  .douyin-dialog .el-button { min-height: 40px; }
  .douyin-dialog .el-dialog__footer .el-button { padding-inline: 9px; }
  .douyin-dialog .el-radio-button__inner { min-height: 40px; display: inline-flex; align-items: center; }
  .douyin-dialog .el-textarea__inner { font-size: 16px; }
}
</style>
