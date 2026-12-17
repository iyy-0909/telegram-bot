<template>
  <section class="phrase-row">
    <div class="summary">
      <request-button native class="expand" :aria-expanded="expanded" :disabled="saving" @click="$emit('toggle')">
        <el-icon><ArrowDown v-if="expanded" /><ArrowRight v-else /></el-icon>
        <strong>常用语 {{ index + 1 }}</strong>
        <span v-if="!expanded" class="excerpt">{{ preview || (attachments.length ? '仅附件' : '待填写') }}</span>
        <span v-if="attachments.length && !expanded" class="count">
          <el-icon><Paperclip /></el-icon>{{ attachments.length }}
        </span>
      </request-button>
      <request-button v-if="expanded" text type="danger" :disabled="saving" :icon="Delete"
        :aria-label="'移除常用语 ' + (index + 1)" @click="remove()">移除</request-button>
    </div>
    <div v-if="expanded" class="detail">
      <div class="toolbar" role="group" aria-label="文字格式">
        <request-button v-for="tool in formats" :key="tool.tag" text :disabled="saving"
          :class="'tool-' + tool.tag" @mousedown.prevent @click="formatText(tool)">{{ tool.label }}</request-button>
      </div>
      <el-input ref="editor" v-model="phrase.text" type="textarea" :autosize="{ minRows: 2, maxRows: 7 }"
        :aria-label="'常用语 ' + (index + 1)" :maxlength="4000" :disabled="saving"
        :placeholder="attachments.length ? '添加附件说明（选填）' : '输入常用语，或直接添加图片、视频等附件'"
        @blur="phrase.touched = true" />
      <div v-if="phrase.format === 'html'" class="preview"><small>效果预览</small><PhrasePreview :text="phrase.text" /></div>
      <div class="attachment-tools">
        <request-button plain :icon="Paperclip" :disabled="saving || attachments.length >= MAX_MEDIA"
          @click="choose()">{{ attachments.length ? '继续添加' : '添加附件' }} {{ attachments.length }}/{{ MAX_MEDIA }}</request-button>
        <span :class="{ invalid: tooLong }">{{ attachments.length ? '说明 ' : '' }}{{ length }} / {{ limit }}</span>
      </div>
      <input type="file" ref="picker" hidden multiple :disabled="saving" @change="selectFiles" />
      <input type="file" ref="replacement" hidden :disabled="saving" @change="selectFiles" />
      <div v-if="feedback || problem" class="invalid" role="alert">{{ feedback || problem }}</div>
      <ol v-if="attachments.length" class="files" :aria-label="'常用语 ' + (index + 1) + ' 的附件'">
        <li v-for="(file, j) in attachments" :key="j" :class="{ uploading: uploading === file }">
          <span class="position">{{ j + 1 }}</span>
          <el-icon class="file-icon"><component :is="fileIcon(file)" /></el-icon>
          <div class="file-info">
            <span :title="file.name">{{ file.name }}</span>
            <small v-if="uploading === file">正在上传…</small>
            <small v-else-if="!file.ref">待上传 · {{ sizeText(file.size) }}</small>
          </div>
          <div class="file-actions">
            <template v-if="attachments.length > 1">
              <request-button text :icon="ArrowUp" title="上移" :aria-label="'上移附件 ' + (j + 1)"
                :disabled="saving || j === 0" @click="move(j, -1)" />
              <request-button text :icon="ArrowDown" title="下移" :aria-label="'下移附件 ' + (j + 1)"
                :disabled="saving || j === attachments.length - 1" @click="move(j, 1)" />
            </template>
            <request-button text :icon="Refresh" title="更换附件" :aria-label="'更换附件 ' + (j + 1)"
              :disabled="saving" @click="choose(j)" />
            <request-button text :icon="Close" title="移除附件" :aria-label="'移除附件 ' + (j + 1)"
              :disabled="saving" @click="remove(j)" />
          </div>
        </li>
      </ol>
    </div>
  </section>
</template>

<script setup>
import { computed, nextTick, ref } from "vue"
import { ElMessageBox } from "element-plus"
import { ArrowUp, ArrowDown, ArrowRight, Close, Delete, Document, Paperclip, Picture, Refresh, VideoCamera } from "@element-plus/icons-vue"
import PhrasePreview, { escapePhraseText } from "./PhrasePreview.mjs"
import { MAX_MEDIA, attachmentError, phraseError, visibleText } from "./replyPhrases.mjs"

const props = defineProps({
  phrase: { type: Object, required: true }, index: { type: Number, required: true },
  expanded: Boolean, saving: Boolean, uploading: Object,
})
const emit = defineEmits(["toggle", "remove"])
const editor = ref(null), picker = ref(null), replacement = ref(null)
const feedback = ref("")
const attachments = computed(() => props.phrase.attachments)
const preview = computed(() => visibleText(props.phrase.text, props.phrase.format === "html"))
const length = computed(() => attachments.value.length ? preview.value.length : props.phrase.text.length)
const limit = computed(() => attachments.value.length ? 1024 : 4000)
const tooLong = computed(() => length.value > limit.value)
const problem = computed(() => props.phrase.touched || tooLong.value ? phraseError(props.phrase) : "")
const formats = [
  { tag: "b", label: "加粗" }, { tag: "i", label: "斜体" }, { tag: "u", label: "下划线" },
  { tag: "a", label: "链接" },
]
let replacing = null

function formatText(tool) {
  const input = editor.value.textarea
  const start = input.selectionStart, end = input.selectionEnd
  const phrase = props.phrase
  const encode = phrase.format === "html" ? value => value : escapePhraseText
  const selected = encode(phrase.text.slice(start, end)) || (tool.tag === "a" ? "链接文字" : "文字")
  const open = tool.tag === "a" ? '<a href="https://example.com">' : "<" + tool.tag + ">"
  const before = encode(phrase.text.slice(0, start)) + open
  const result = before + selected + "</" + tool.tag + ">" + encode(phrase.text.slice(end))
  if (result.length > 4000) {
    feedback.value = "添加格式后超过 4000 个字符，请缩短文字"
    return
  }
  feedback.value = ""
  phrase.text = result
  phrase.format = "html"
  nextTick(() => {
    input.focus()
    input.setSelectionRange(before.length, before.length + selected.length)
  })
}

function fileIcon(file) {
  const type = file.mime || file.type || ""
  return type.startsWith("image/") ? Picture : type.startsWith("video/") ? VideoCamera : Document
}

function sizeText(bytes) {
  return bytes < 1048576 ? Math.ceil(bytes / 1024) + " KB" : (bytes / 1048576).toFixed(1) + " MB"
}

function choose(index = null) {
  replacing = index
  if (index === null) picker.value.click()
  else replacement.value.click()
}

function selectFiles(event) {
  const files = [...event.target.files]
  event.target.value = ""
  if (!files.length || props.saving) return
  const items = attachments.value
  const index = event.target.multiple ? null : replacing
  replacing = null
  feedback.value = attachmentError(files, items.length - (index === null ? 0 : 1))
  if (feedback.value) return
  if (index === null) items.push(...files)
  else items.splice(index, 1, files[0])
  props.phrase.touched = true
}

function move(index, step) {
  const items = attachments.value
  const [item] = items.splice(index, 1)
  items.splice(index + step, 0, item)
}

async function remove(index = null) {
  const file = index === null ? null : attachments.value[index]
  try {
    await ElMessageBox.confirm(file ? "从这条常用语移除「" + file.name + "」？" : "移除第 " + (props.index + 1) + " 条常用语？",
      "确认移除", { type: "warning", confirmButtonText: "移除", cancelButtonText: "取消" })
  } catch { return }
  if (props.saving) return
  feedback.value = ""
  if (!file) emit("remove")
  else if (attachments.value[index] === file) attachments.value.splice(index, 1)
}
</script>

<style scoped>
.phrase-row { min-width: 0; border-bottom: 1px solid var(--el-border-color-lighter); }
.summary, .expand, .toolbar, .attachment-tools, .file-actions, .files li, .count { display: flex; align-items: center; }
.expand { flex: 1; gap: 8px; min-width: 0; min-height: 48px; border: 0; background: none; padding: 0; color: var(--el-text-color-primary); text-align: left; font-size: 14px; cursor: pointer; }
.expand strong, .count { flex-shrink: 0; }
.expand .el-icon, .count { color: var(--el-text-color-secondary); }
.count { gap: 4px; font-size: 13px; margin-left: auto; }
.excerpt, .file-info span { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; color: var(--el-text-color-regular); }
.excerpt { margin-left: 4px; }
.detail { display: grid; gap: 10px; grid-template-columns: minmax(0, 1fr); padding-bottom: 16px; }
.toolbar { gap: 4px; margin-bottom: -6px; }
.toolbar .el-button { margin: 0; padding-inline: 10px; }
.tool-b { font-weight: 700; }
.tool-i { font-style: italic; }
.tool-u { text-decoration: underline; }
.preview { display: grid; gap: 4px; padding: 10px 12px; background: var(--el-fill-color-light); overflow-wrap: anywhere; }
.preview small, .attachment-tools, .file-info small, .position { color: var(--el-text-color-regular); font-size: 13px; }
.attachment-tools { justify-content: space-between; gap: 6px; }
.invalid { color: var(--el-color-danger); font-size: 13px; overflow-wrap: anywhere; }
.files { list-style: none; margin: 0; padding: 0; }
.files li { gap: 8px; min-height: 44px; background: var(--el-fill-color-lighter); padding: 4px 6px 4px 12px; }
.files li + li { border-top: 1px solid var(--el-border-color-lighter); }
.files .uploading { background: var(--el-color-primary-light-9); }
.position { font-variant-numeric: tabular-nums; }
.file-icon { color: var(--el-color-primary); }
.file-info { flex: 1; min-width: 0; display: grid; line-height: 1.55; }
.file-info span { font-size: 14px; }
.file-actions .el-button { margin: 0; padding: 0; width: 34px; height: 34px; }
.file-actions .el-button:not(.is-disabled):last-child:hover { color: var(--el-color-danger); }
@media (max-width: 768px) {
  .file-actions .el-button { width: 38px; height: 42px; }
  .toolbar .el-button, .attachment-tools .el-button, .summary .el-button { min-height: 40px; }
  .files li { padding: 4px 0 4px 8px; gap: 6px; }
  .files .file-icon { display: none; }
}
</style>
