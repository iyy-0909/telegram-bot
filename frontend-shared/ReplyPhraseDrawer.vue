<template>
  <el-drawer v-model="visible" :direction="mobile ? 'btt' : 'rtl'"
    :size="mobile ? 'min(88dvh, 780px)' : 'min(600px, 100vw)'" class="reply-phrase-drawer"
    :before-close="beforeClose" :show-close="!saving" :title="title" append-to-body @closed="emit('closed')">
    <template #header="{ titleId, titleClass }">
      <div class="heading">
        <strong :id="titleId" :class="titleClass">{{ title }}</strong>
        <span :title="accountLabel">{{ accountLabel }}</span>
      </div>
    </template>
    <slot v-if="!conversation" />
    <div v-if="busy && !error" role="status" class="loading">
      <span>正在读取常用语…</span>
      <el-skeleton animated :rows="3" />
    </div>
    <div v-else-if="!ready" class="load-error">
      <el-alert :title="error" type="error" :closable="false" show-icon />
      <request-button @click="load">重新加载</request-button>
    </div>
    <template v-else>
      <el-alert v-if="error" ref="notice" :title="error" type="error" :closable="false" show-icon class="save-error" />
      <el-form v-if="editing" label-position="top" :disabled="saving" @submit.prevent="save">
        <div class="section-top">
          <strong>常用语 <span>{{ phrases.length }} / {{ MAX_PHRASES }}</span></strong>
          <request-button type="primary" plain :icon="Plus" :disabled="saving || phrases.length >= MAX_PHRASES"
            @click="add">添加常用语</request-button>
        </div>
        <div class="hint">每条最多 {{ MAX_MEDIA }} 个附件，单个不超过 50 MB，按顺序发送。</div>
        <div ref="list" class="phrase-list">
          <el-empty v-if="!phrases.length" :image-size="68" description="还没有常用语，点击「添加常用语」创建第一条。" />
          <ReplyPhraseEditor v-for="(phrase, i) in phrases" :key="phrase.key" :phrase="phrase" :index="i"
            :expanded="active === i" :saving="saving" :uploading="uploading"
            @toggle="active = active === i ? -1 : i" @remove="remove(i)" />
        </div>
        <el-form-item v-if="mobile" label="AI 客服提示词" class="prompt-field">
          <el-input v-model="prompt" type="textarea" :rows="4" :disabled="saving" maxlength="8000"
            aria-label="AI 客服提示词" placeholder="填写客服角色、回复风格和预约要求，留空使用默认规则" />
          <request-button v-if="promptExample" plain :disabled="saving || !!prompt.trim()"
            @click="prompt = promptExample">填入上海商务 KTV 示例</request-button>
        </el-form-item>
      </el-form>
      <div v-else class="choices">
        <el-empty v-if="!phrases.length" :image-size="68" description="这个账号还没有常用语，请点「管理常用语」添加。" />
        <template v-else>
          <div class="hint">点选常用语插入草稿，确认后再发送。</div>
          <request-button v-for="phrase in phrases" :key="phrase.key" native class="choice" @click="insert(phrase)">
            <PhrasePreview v-if="phrase.format === 'html'" :text="phrase.text" /><template v-else>{{ phrase.text }}</template>
            <span v-if="phrase.attachments.length" class="attachments">
              <el-icon><Paperclip /></el-icon>{{ phrase.attachments.length }} 个附件 · {{ phrase.attachments.map(file => file.name).join("、") }}
            </span>
          </request-button>
        </template>
      </div>
    </template>
    <template #footer>
      <div class="actions">
        <span v-if="progress" role="status">{{ progress }}</span>
        <request-button :disabled="saving" @click="beforeClose()">{{ editing ? "取消" : "关闭" }}</request-button>
        <request-button v-if="ready && !editing" type="primary" @click="manage">管理常用语</request-button>
        <request-button v-if="ready && editing" type="primary" :loading="saving" @click="save">保存</request-button>
      </div>
    </template>
  </el-drawer>
</template>

<script setup>
import { computed, nextTick, onMounted, ref, watch } from "vue"
import { ElMessage, ElMessageBox } from "element-plus"
import { Paperclip, Plus } from "@element-plus/icons-vue"
import ReplyPhraseEditor from "./ReplyPhraseEditor.vue"
import PhrasePreview, { escapePhraseText } from "./PhrasePreview.mjs"
import {
  MAX_MEDIA, MAX_PHRASES, editablePhrase, packMedia, phraseError, phrasePayload, uploadAttachments, visibleLength,
} from "./replyPhrases.mjs"

const props = defineProps({
  accountId: { type: Number, required: true },
  accountLabel: { type: String, required: true },
  api: { type: Object, required: true },
  mobile: Boolean,
  conversation: Boolean,
  promptExample: String,
  draft: { type: String, default: "" },
  richDraft: Boolean,
  hasFile: Boolean,
})
const emit = defineEmits(["insert", "closed"])
const visible = ref(true), editing = ref(!props.conversation), ready = ref(false)
const busy = ref(false), saving = ref(false), error = ref(""), progress = ref("")
const phrases = ref([]), prompt = ref(""), active = ref(0), list = ref(null), uploading = ref(null)
const notice = ref(null)
watch(notice, alert => alert?.$el.scrollIntoView({ block: "nearest" }), { flush: "post" })
const title = computed(() => props.mobile && !props.conversation ? "私信设置" : editing.value ? "管理常用语" : "常用语")
let original = ""
function snapshot() {
  return JSON.stringify([prompt.value, phrases.value.map(p => [p.text, p.format, p.attachments.map(a => [a.ref, a.name, a.mime])])])
}
function showError(e, fallback) {
  if (e.response?.status === 403) return "没有管理此账号常用语的权限，请联系管理员"
  if (e.response?.status === 401) return "登录已失效，请重新登录"
  const detail = e.response?.data?.detail || e.response?.data?.message
  return typeof detail === "string" && detail ? detail : fallback
}
function hydrate(data) {
  phrases.value = data.phrases.map(editablePhrase)
  prompt.value = data.prompt || ""
  original = snapshot()
  ready.value = true
}
async function load() {
  busy.value = true
  try {
    const { data } = await props.api.getInboxPreferences(props.accountId)
    error.value = ""
    hydrate(data)
  } catch (e) {
    error.value = showError(e, "常用语加载失败，请重新加载")
  } finally {
    busy.value = false
  }
}
defineExpose({ busy })
onMounted(load)

async function beforeClose(done) {
  if (saving.value) return
  if (ready.value && editing.value && original !== snapshot()) {
    try {
      await ElMessageBox.confirm("尚未保存的修改将丢失。", "放弃修改？",
        { type: "warning", confirmButtonText: "放弃修改", cancelButtonText: "继续编辑" })
    } catch { return }
  }
  if (typeof done === "function") done()
  else visible.value = false
}

function manage() {
  error.value = ""
  editing.value = true
  active.value = 0
}
async function focusPhrase(index, focusText = false) {
  active.value = index
  await nextTick()
  const row = list.value?.children[index]
  row?.scrollIntoView({ block: "nearest" })
  if (focusText) row?.querySelector("textarea")?.focus({ preventScroll: true })
}
function add() {
  if (saving.value || phrases.value.length >= MAX_PHRASES) return
  phrases.value.push(editablePhrase())
  return focusPhrase(phrases.value.length - 1, true)
}
function remove(index) {
  phrases.value.splice(index, 1)
  active.value = Math.min(index, phrases.value.length - 1)
  error.value = ""
}
async function save() {
  if (saving.value || !ready.value) return
  error.value = ""
  const invalid = phrases.value.findIndex(item => phraseError(item))
  if (invalid !== -1) {
    phrases.value[invalid].touched = true
    await focusPhrase(invalid)
    return
  }
  saving.value = true
  const accountId = props.accountId
  let uploadRow = null
  try {
    const total = phrases.value.flatMap(item => item.attachments).filter(item => !item.ref).length
    let current = 0
    await uploadAttachments(phrases.value, (file, phrase) => {
      uploadRow = phrase
      uploading.value = file
      progress.value = "正在上传 " + (++current) + "/" + total
      return props.api.uploadPhraseMedia(accountId, file)
    })
    uploadRow = null
    uploading.value = null
    progress.value = "正在保存…"
    const settings = { phrases: phrasePayload(phrases.value) }
    if (props.mobile) settings.prompt = prompt.value
    const { data } = await props.api.saveInboxPreferences(accountId, settings)
    hydrate(data)
    if (props.conversation) editing.value = false
    else visible.value = false
    ElMessage.success("已保存当前账号的" + (props.mobile ? "回复设置" : "常用语"))
  } catch (e) {
    if (uploadRow) active.value = phrases.value.indexOf(uploadRow)
    const prefix = uploadRow ? "「" + uploading.value.name + "」" : ""
    error.value = prefix + showError(e, "保存失败，请检查网络后重试")
  } finally {
    uploading.value = null
    saving.value = false
    progress.value = ""
  }
}

function insert(phrase) {
  const media = packMedia(phrase.attachments)
  if (media && props.hasFile) {
    error.value = "草稿已有附件，请先移除再插入"
    return
  }
  const rich = props.richDraft || phrase.format === "html"
  const text = (rich && !props.richDraft ? escapePhraseText(props.draft) : props.draft)
    + (rich && phrase.format !== "html" ? escapePhraseText(phrase.text) : phrase.text)
  if (text.length > 4000 || ((media || props.hasFile) && visibleLength(text, rich) > 1024)) {
    error.value = "插入后文字过长，请先缩短草稿。纯文字最多 4000 个字符，附件说明最多 1024 个字符。"
    return
  }
  emit("insert", { text, rich, media })
  visible.value = false
}
</script>

<style>
.reply-phrase-drawer { --el-drawer-padding-primary: 20px; }
.reply-phrase-drawer .el-drawer__header { margin: 0; padding-bottom: 16px; border-bottom: 1px solid var(--el-border-color-lighter); }
.reply-phrase-drawer .el-drawer__footer { border-top: 1px solid var(--el-border-color-lighter); padding-block: 14px calc(14px + env(safe-area-inset-bottom)); }
.reply-phrase-drawer .el-drawer__body { overscroll-behavior: contain; }
@media (max-width: 600px) {
  .reply-phrase-drawer { --el-drawer-padding-primary: 14px; }
  .reply-phrase-drawer .el-drawer__header { padding-bottom: 12px; }
  .reply-phrase-drawer .el-drawer__footer { padding-block: 10px calc(10px + env(safe-area-inset-bottom)); }
}
</style>
<style scoped>
.heading, .section-top, .actions { display: flex; gap: 10px; align-items: center; min-width: 0; }
.heading { color: var(--el-text-color-primary); }
.heading strong, .section-top strong { flex-shrink: 0; }
.heading span { font-size: 14px; white-space: nowrap; text-overflow: ellipsis; overflow: hidden; }
.section-top { justify-content: space-between; font-size: 15px; }
.hint, .heading span, .section-top span, .loading, .attachments, .actions span { color: var(--el-text-color-regular); line-height: 1.55; }
.hint { margin-top: 8px; font-size: 13px; }
.section-top span { font-weight: 400; font-size: 13px; margin-left: 4px; }
.actions { justify-content: flex-end; }
.actions .el-button { margin: 0; min-width: 84px; }
.actions span { font-size: 13px; margin-right: auto; }
.loading, .load-error, .choices { display: grid; gap: 12px; grid-template-columns: minmax(0, 1fr); }
.load-error .el-button { justify-self: start; }
.save-error { margin-bottom: 12px; overflow-wrap: anywhere; }
.phrase-list { margin-top: 12px; border-top: 1px solid var(--el-border-color-lighter); }
.prompt-field { margin: 16px 0 0; }
.prompt-field .el-button { margin-top: 10px; }
.choice { min-height: 48px; padding: 12px; text-align: left; line-height: 1.6; white-space: pre-wrap; overflow-wrap: anywhere; background: var(--el-bg-color); color: var(--el-text-color-primary); border: 1px solid var(--el-border-color); border-radius: var(--el-border-radius-base); cursor: pointer; }
.choice:focus-visible, .choice:hover { border-color: var(--el-color-primary); }
.attachments { display: block; font-size: 13px; }
.attachments .el-icon { vertical-align: middle; margin-right: 4px; }
@media (max-width: 768px) {
  .actions .el-button, .section-top .el-button { min-height: 40px; }
}
</style>
