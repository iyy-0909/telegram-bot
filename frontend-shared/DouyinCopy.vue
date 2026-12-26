<template>
  <request-button type="primary" plain native-type="button" class="douyin-entry"
    :disabled="disabled" @click="show">抖音文案</request-button>
  <el-dialog v-model="open" title="抖音视频生成文案" class="form-dialog douyin-dialog"
    width="min(560px, calc(100vw - 24px))" align-center append-to-body
    :close-on-click-modal="false" :close-on-press-escape="!applying" :show-close="!applying" @close="cancel">
    <el-form label-position="top" :disabled="busy || applying || disabled" @submit.stop.prevent="generate">
      <el-form-item v-if="!file" label="抖音分享链接" :error="inputError">
        <el-input v-model="share" type="textarea" :rows="3" resize="none"
          placeholder="粘贴视频链接或整段抖音分享文字" @input="inputError = ''" />
      </el-form-item>
      <div class="source-choice">
        <input ref="picker" hidden type="file" accept="video/*" @change="choose" />
        <span v-if="file">{{ file.name }}</span>
        <span v-else>链接读取失败时</span>
        <el-button v-if="file" type="primary" link @click="file = null">改用链接</el-button>
        <el-button v-if="!file || applyDraft" type="primary" link @click="picker.click()">
          {{ file ? "更换视频" : "选择本地视频" }}
        </el-button>
      </div>
      <p class="copy-note">
        支持 5 分钟以内的视频。云帆在本地转写人声，DeepSeek 结合画面、字幕、转写稿和补充说明{{ file ? "" : "，以及可用的标题、原配文和分享文字" }}，保留原意并根据素材补充细节。生成可能产生模型费用。
        {{ applyDraft ? "保存并启用任务后才会按计划发送。" : "生成后由你确认是否发送。" }}
      </p>
      <el-collapse v-if="source || error" class="sources">
        <el-collapse-item name="materials" title="查看转写稿与补充说明">
          <div v-if="media?.metadata?.title" class="material"><strong>作品标题</strong>{{ media.metadata.title }}</div>
          <div v-if="media?.metadata?.description" class="material"><strong>原配文</strong>{{ media.metadata.description }}</div>
          <el-form-item v-if="media" label="语音转写">
            <el-input v-model="transcript" type="textarea" :rows="4" placeholder="没有转写内容，可手动补充视频中的对白" />
          </el-form-item>
          <el-form-item label="补充说明（选填）">
            <el-input v-model="notes" type="textarea" :rows="2" placeholder="例如场所名称、视频主题或需要保留的事实" />
          </el-form-item>
          <span v-if="media">修改后请重新生成文案。</span>
        </el-collapse-item>
      </el-collapse>
      <p v-if="speechHint" class="copy-note" role="status">{{ speechHint }}</p>
      <el-alert v-if="materialError || error" type="error" :title="materialError || error" show-icon :closable="false" />
      <p v-if="busy" class="copy-note" role="status">{{ stage }}</p>
      <div v-if="hasResult" class="copy-result">
        <div class="result-label"><strong>{{ changed ? "上一条文案" : "文案草稿" }}</strong>
          <span>{{ draft.trim().length }} 字符</span>
        </div>
        <el-input v-model="draft" type="textarea" aria-label="文案草稿" :rows="7" />
        <p v-if="lengthHint" class="copy-note limit-hint" role="status">{{ lengthHint }}</p>
        <p class="copy-note">{{ changed ? "素材已修改，请重新生成。仍可复制上一次的草稿。" : applyDraft ? "可直接编辑，请核对内容后填入任务。" : "可直接编辑，请核对事实。复制时只包含正文。" }}</p>
      </div>
    </el-form>
    <template #footer>
      <request-button v-if="busy" @click="cancel">取消等待</request-button>
      <request-button :loading="busy" :disabled="applying || disabled || !!materialError"
        :type="hasResult && !changed ? 'default' : 'primary'" @click="generate">
        {{ busy ? "处理中" : hasResult ? "重新生成" : "生成文案" }}
      </request-button>
      <request-button v-if="hasResult && !busy" native-type="button" :disabled="applying || !draft.trim()" @click="copy">
        复制文案
      </request-button>
      <template v-if="applyDraft && hasResult && !busy && !changed">
        <request-button native-type="button" :disabled="!canApply || draft.trim().length > 1024" @click.stop.prevent="apply(true)">文案和视频一起填入</request-button>
        <request-button native-type="button" :disabled="!canApply" type="primary" @click.stop.prevent="apply(false)">填入文案</request-button>
      </template>
      <DouyinPublish v-if="!applyDraft && hasResult && !changed && !busy" :api="api" :video="resultVideo" :text="draft" />
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, shallowRef, watch } from "vue"
import { ElMessage, ElMessageBox } from "element-plus"
import { copyText } from "./clipboard.mjs"
import DouyinPublish from "./DouyinPublish.vue"
import {
  audioTrack, captionMetadata, draftLengthHint, materialIssue, readDouyinSource, readableError, shareLink, videoSheets,
} from "./douyinCopy.mjs"

const props = defineProps({
  api: { type: Object, required: true },
  applyDraft: Function,
  initialFile: File,
  hasTaskVideo: Boolean,
  disabled: Boolean,
})
const open = ref(false)
const share = ref("")
const file = shallowRef(null)
const picker = ref()
const inputError = ref("")
const error = ref("")
const stage = ref("")
const draft = ref("")
const original = ref("")
const source = computed(() => file.value || shareLink(share.value))
const input = computed(() => file.value || share.value.trim())
const lastInput = shallowRef(null)
const hasResult = computed(() => !!original.value)
const busy = computed(() => Boolean(stage.value))
const media = shallowRef(null)
const resultVideo = computed(() => media.value?.video)
const transcript = ref("")
const notes = ref("")
const materialError = computed(() => materialIssue(input.value, transcript.value, notes.value))
const lengthHint = computed(() => draftLengthHint(draft.value, props.hasTaskVideo))
const changed = computed(() => lastInput.value?.input !== input.value ||
  lastInput.value?.transcript !== transcript.value || lastInput.value?.notes !== notes.value)
const speechHint = ref("")
const applying = ref(false)
const canApply = computed(() => !!props.applyDraft && open.value && !props.disabled && !applying.value &&
  !busy.value && hasResult.value && !changed.value && !!draft.value.trim() &&
  draft.value.trim().length <= (props.hasTaskVideo ? 1024 : 4096))
let controller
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
onBeforeUnmount(cancel)

async function generate() {
  if (!open.value || props.disabled || applying.value || busy.value || materialError.value) return
  const current = input.value
  inputError.value = error.value = ""
  if (!source.value) {
    inputError.value = "请粘贴一条抖音视频分享链接"
    return
  }
  if (draft.value !== original.value) {
    try {
      await ElMessageBox.confirm("生成成功后会替换你编辑过的文案。", "重新生成", {
        confirmButtonText: "继续生成", cancelButtonText: "保留草稿",
      })
    } catch { return }
    if (!open.value || props.disabled || applying.value || busy.value || input.value !== current) return
  }
  controller = new AbortController()
  const { signal } = controller
  try {
    if (!media.value) {
      stage.value = "正在读取视频…"
      const material = await readDouyinSource(props.api, source.value, signal)
      signal.throwIfAborted()
      const { video } = material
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
      media.value = { ...material, sheets: images }
    }
    stage.value = "DeepSeek 正在生成文案…"
    const metadata = captionMetadata(current, media.value)
    const { data } = await props.api.writeDouyinCopy(media.value.sheets, signal, transcript.value, notes.value, metadata)
    signal.throwIfAborted()
    if (typeof data?.text !== "string" || !data.text.trim()) throw Error("未获得有效文案，请重试")
    draft.value = original.value = data.text.trim()
    lastInput.value = { input: current, transcript: transcript.value, notes: notes.value }
    ElMessage.success(props.applyDraft ? "文案已生成，可编辑后填入任务" : "文案已生成，可编辑后复制")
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
