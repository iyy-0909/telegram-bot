<template>
  <div class="tg-editor" :class="{ compact }" @keydown.esc="closePanel">
    <div v-if="!compact || expanded" class="tg-bar" role="group" aria-label="Telegram 文字格式">
      <button v-for="tool in formats.slice(0, 4)" type="button" :key="tool.key" :class="tool.key"
        :title="tool.label" :aria-label="tool.label" :disabled="disabled" @mousedown.prevent
        @click="apply(tool)">{{ tool.symbol }}</button>
      <button type="button" aria-label="插入链接" title="插入链接" :aria-expanded="panel === 'link'"
        :disabled="disabled" @mousedown.prevent @click="open('link')"><el-icon><Link /></el-icon></button>
      <button type="button" title="更多格式" aria-label="更多格式" :aria-expanded="panel === 'more'"
        :disabled="disabled" @mousedown.prevent @click="open('more')"><el-icon><MoreFilled /></el-icon></button>
      <button type="button" class="tg-preview-toggle" :aria-expanded="preview" :disabled="disabled"
        @mousedown.prevent @click="preview = !preview">{{ preview ? '收起' : '预览' }}</button>
    </div>
    <div v-if="panel === 'more'" class="tg-tools" role="group" aria-label="更多格式选项">
      <button v-for="tool in extra" type="button" :key="tool.key" :disabled="disabled"
        :aria-keyshortcuts="tool.key === 'code' ? 'Control+Shift+M' : undefined"
        @mousedown.prevent @click="apply(tool)">{{ tool.label }}</button>
      <button type="button" :disabled="disabled" @mousedown.prevent @click="open('emoji')">会员表情</button>
      <button type="button" :disabled="disabled || !rich || !modelValue" @mousedown.prevent
        @click="apply({key:'clear'})">清除格式</button>
    </div>
    <div v-if="panel === 'link' || panel === 'emoji'" class="tg-insert" @keydown.enter.prevent.stop="insert">
      <el-input ref="entry" v-model="argument" :disabled="disabled" :inputmode="panel === 'emoji' ? 'numeric' : 'url'"
        :aria-label="panel === 'link' ? '链接地址' : '会员表情 ID'"
        :placeholder="panel === 'link' ? 'https://t.me/…' : '会员表情 ID'" @input="error = ''" />
      <template v-if="panel === 'emoji'">
        <el-input v-model="fallback" :disabled="disabled" placeholder="备用表情" aria-label="备用表情" />
        <small>预览显示备用表情。会员表情的实际显示取决于发送账号或 Bot 的权限。</small>
      </template>
      <div class="tg-tools">
        <button type="button" :disabled="disabled" @click="open('')">取消</button>
        <button type="button" :disabled="disabled" @click="insert">插入</button>
      </div>
    </div>
    <el-input ref="field" v-bind="$attrs" type="textarea" :model-value="modelValue" :disabled="disabled"
      :maxlength="maxlength" @keydown="shortcut" @update:model-value="input" />
    <div class="tg-foot" v-if="switchable">
      <button v-if="compact" type="button" :disabled="disabled" :aria-expanded="expanded"
        @mousedown.prevent @click="expandTools">{{ expanded ? '收起工具' : '文字格式' }}</button>
      <button type="button" :aria-pressed="rich" :disabled="disabled" @click="toggle">
        {{ rich ? 'HTML' : '纯文本' }} <el-icon><Switch /></el-icon>
      </button>
      <small v-if="!compact">{{ rich ? '按 HTML 发送' : '使用格式后自动切换到 HTML' }}</small>
    </div>
    <div v-if="error" role="alert" class="tg-error">{{ error }}</div>
    <div v-if="preview" class="tg-preview">
      <span v-if="!modelValue" class="tg-empty">输入内容后可在这里查看排版</span>
      <TelegramTextPreview v-else-if="rich" :text="modelValue" styled />
      <template v-else>{{ modelValue }}</template>
    </div>
  </div>
</template>

<script setup>
import { computed, defineComponent, h, nextTick, ref, watch } from "vue"
import { Link, MoreFilled, Switch } from "@element-plus/icons-vue"
import { emojiAction, formats, formatSelection, linkAction } from "./telegramFormat.mjs"
import { createTelegramTextPreview } from "./telegramPreview.mjs"

defineOptions({ inheritAttrs: false })
const props = defineProps({
  modelValue: { type: String, default: "" },
  rich: { type: Boolean, default: true },
  switchable: Boolean, disabled: Boolean, compact: Boolean,
  maxlength: [Number, String],
  target: { type: String, default: "bot" },
})
const emit = defineEmits(["update:modelValue", "update:rich"])
const TelegramTextPreview = createTelegramTextPreview({ defineComponent, h })
const field = ref(), entry = ref()
const panel = ref(""), argument = ref(""), fallback = ref("⭐"), error = ref("")
const preview = ref(false), expanded = ref(false)
const extra = computed(() => formats.slice(4).filter(t => t.key !== "spoiler" || props.target !== "account"))

function open(name) {
  error.value = ""
  panel.value = panel.value === name ? "" : name
  argument.value = ""
  if (panel.value === "link" || panel.value === "emoji") nextTick(() => entry.value?.focus())
}
function closePanel(event) {
  if (!panel.value) return
  event.stopPropagation()
  open("")
  field.value.focus()
}
function input(value) {
  open("")
  emit("update:modelValue", value)
}
function expandTools() {
  expanded.value = !expanded.value
  if (!expanded.value) {
    open("")
    preview.value = false
  }
}
function toggle() {
  open("")
  emit("update:rich", !props.rich)
}
function insert(event) {
  if (event.isComposing || props.disabled) return
  try {
    apply(panel.value === "link" ? linkAction(argument.value, props.target === "template")
      : emojiAction(argument.value, fallback.value))
  } catch (e) {
    error.value = e.message
  }
}
function apply(tool) {
  if (props.disabled) return
  const textarea = field.value.textarea
  try {
    const edit = formatSelection(props.modelValue || "", textarea, tool, props.rich)
    if (props.maxlength && edit.value.length > Number(props.maxlength)) {
      error.value = "添加格式后超过 " + props.maxlength + " 个字符，请缩短内容"
      return
    }
    if (!props.rich) emit("update:rich", true)
    input(edit.value)
    nextTick(() => {
      textarea.focus()
      textarea.setSelectionRange(edit.start, edit.end)
    })
  } catch (e) {
    error.value = e.message
  }
}
function shortcut(event) {
  if (event.isComposing || event.repeat || event.altKey || !(event.ctrlKey || event.metaKey)) return
  const key = event.key.toLowerCase()
  const name = event.shiftKey ? (key === "m" ? "code" : "") : ({ b: "bold", i: "italic", u: "underline", k: "link" })[key]
  if (!name) return
  event.preventDefault()
  if (name === "link") open("link")
  else apply(formats.find(t => t.key === name))
}
watch(() => props.modelValue, () => open(""))
</script>

<style scoped>
.tg-editor {
  box-sizing: border-box; width: 100%; min-width: 0; flex: 1 1 auto; line-height: 1.5;
  border: 1px solid var(--el-border-color); border-radius: var(--el-border-radius-base);
  background: var(--el-bg-color); color: var(--el-text-color-regular);
}
.tg-editor:focus-within { border-color: var(--el-color-primary); }
.tg-bar, .tg-tools, .tg-foot {
  display: flex; align-items: center; flex-wrap: wrap; gap: 2px; padding: 4px;
}
.tg-bar { border-bottom: 1px solid var(--el-border-color-lighter); background: var(--el-fill-color-lighter); }
.tg-editor button {
  display: inline-flex; align-items: center; justify-content: center; gap: 4px;
  padding: 0 7px; margin: 0; font: inherit; font-size: 14px; color: inherit;
  min-height: 30px; min-width: 30px; border: 0; border-radius: var(--el-border-radius-base);
  background: transparent; cursor: pointer;
}
.tg-editor button:disabled { cursor: not-allowed; color: var(--el-text-color-disabled); }
.tg-editor button:enabled:hover, .tg-editor button[aria-expanded=true] {
  color: var(--el-color-primary); background: var(--el-color-primary-light-9);
}
.tg-editor button:focus-visible { outline: 2px solid var(--el-color-primary); }
.tg-bar .bold { font-weight: 800; }
.tg-bar .italic { font: italic 700 16px Georgia, serif; }
.tg-bar .underline { text-decoration: underline; }
.tg-bar .strike { text-decoration: line-through; }
.tg-bar .tg-preview-toggle { margin-left: auto; }
.tg-bar .tg-preview-toggle, .tg-insert button:last-child, .tg-foot button[aria-pressed=true] { color: var(--el-color-primary); }
.tg-insert { display: grid; gap: 6px; padding: 8px; background: var(--el-fill-color-light); }
.tg-insert .tg-tools { justify-content: flex-end; padding: 0; }
.tg-editor :deep(.el-textarea__inner), .tg-editor :deep(.el-textarea__inner:focus) { box-shadow: none; }
.tg-editor :deep(.el-textarea .el-input__count) {
  position: static; display: block; padding: 0 10px 4px; text-align: right; line-height: 18px;
}
.tg-foot { gap: 6px; padding: 2px 6px; border-top: 1px solid var(--el-border-color-lighter); }
.tg-foot button, .tg-editor small { font-size: 12px; }
.tg-error { color: var(--el-color-danger); font-size: 13px; padding: 4px 10px; }
.tg-preview {
  max-height: 25vh; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere;
  background: var(--el-fill-color-light); padding: 10px 12px; line-height: 1.6;
  border-top: 1px solid var(--el-border-color-lighter);
}
.tg-empty { color: var(--el-text-color-secondary); }
.tg-preview :deep(.preview-a) { color: var(--el-color-primary); text-decoration: underline; }
.tg-preview :deep(.preview-tg-spoiler) { background: var(--el-fill-color-darker); }
.tg-preview :deep(blockquote) { margin: 4px 0; padding-left: 8px; border-left: 3px solid var(--el-color-primary); }
.tg-preview :deep(pre) { white-space: pre-wrap; }
.tg-preview :deep(code), .tg-preview :deep(pre) { background: var(--el-fill-color); }
.compact { max-height: 40dvh; overflow: auto; }
@media (max-width: 768px) {
  .tg-editor button { min-width: 36px; min-height: 40px; padding-inline: 5px; }
  .tg-bar { justify-content: space-between; }
  .tg-foot { justify-content: space-between; }
}
</style>
