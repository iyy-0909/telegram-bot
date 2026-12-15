<template>
  <request-button text :circle="!conversation" :aria-label="conversation ? '常用语' : '私信设置'"
    :title="conversation ? '常用语' : '私信设置'" :disabled="disabled" @click="open">
    <template v-if="conversation"><el-icon><ChatLineRound /></el-icon>常用语</template>
    <el-icon v-else><Setting /></el-icon>
  </request-button>
  <el-drawer v-model="visible" direction="btt" size="min(82dvh, 680px)"
    :title="(conversation ? (editing ? '回复设置' : '常用语') : '私信设置') + ' · ' + accountLabel"
    :before-close="beforeClose" append-to-body>
    <slot v-if="!conversation" />
    <div v-if="busy" role="status">正在读取回复设置…</div>
    <div v-else-if="!ready">
      <el-alert :title="error" type="error" :closable="false" />
      <request-button @click="load">重新加载</request-button>
    </div>
    <div v-else class="reply-tools">
      <el-alert v-if="error" :title="error" type="error" :closable="false" />
      <template v-if="editing">
        <strong>常用语</strong>
        <div v-for="(phrase, i) in phrases" :key="phrase.key" class="reply-row">
          <div class="phrase-actions">
            <request-button v-for="tool in formats" :key="tool.tag" plain size="small" :disabled="saving"
              @click="formatText(phrase, tool, $event)">{{ tool.label }}</request-button>
          </div>
          <el-input v-model="phrase.text" type="textarea" :rows="2" maxlength="4000"
            :disabled="saving" :aria-label="'常用语 ' + (i + 1)" />
          <div v-if="phrase.format === 'html'" class="phrase-preview"><small>效果预览</small><PhrasePreview :text="phrase.text" /></div>
          <div class="phrase-actions">
            <label class="phrase-upload">{{ phrase.media || phrase.file ? '更换附件' : '添加附件' }}
              <input type="file" :disabled="saving" @change="chooseFile(phrase, $event)" />
            </label>
            <request-button v-if="phrase.media || phrase.file" plain :disabled="saving" @click="phrase.media = null; phrase.file = null">移除附件</request-button>
            <request-button plain :disabled="saving" @click="phrases.splice(i, 1)">移除常用语</request-button>
          </div>
          <span v-if="phrase.media || phrase.file">附件：{{ phrase.file?.name || phrase.media?.name }}</span>
        </div>
        <request-button plain :disabled="saving || phrases.length >= 50" @click="phrases.push(editablePhrase(''))">添加常用语</request-button>
        <strong>AI 客服提示词</strong>
        <el-input v-model="prompt" type="textarea" :rows="5" :disabled="saving" maxlength="8000"
          aria-label="AI 客服提示词" placeholder="填写客服角色、回复风格和预约要求，留空使用默认规则" />
        <request-button v-if="shanghaiExample" plain :disabled="saving || !!prompt.trim()"
          @click="prompt = shanghaiPrompt">填入上海商务 KTV 示例</request-button>
      </template>
      <template v-else>
        <p v-if="!phrases.length">这个账号还没有常用语。</p>
        <button v-for="(phrase, i) in phrases" :key="i" class="phrase" type="button"
          @click="insert(phrase)">
          <PhrasePreview v-if="phrase.format === 'html'" :text="phrase.text" /><template v-else>{{ phrase.text }}</template>
          <span v-if="phrase.media" class="phrase-attachment">附件：{{ phrase.media.name }}</span>
        </button>
      </template>
    </div>
    <template #footer>
      <request-button v-if="ready && !editing" plain @click="editing = true">管理常用语</request-button>
      <request-button v-if="ready && editing" type="primary" :loading="saving" @click="save">保存</request-button>
    </template>
  </el-drawer>
</template>

<script setup>
import { ref } from "vue"
import { ChatLineRound, Setting } from "@element-plus/icons-vue"
import { ElMessage } from "element-plus"
import { getInboxPreferences, saveInboxPreferences, uploadPhraseMedia } from "../api"
import PhrasePreview, { escapePhraseText } from "./PhrasePreview"
import { getErrorMessage } from "../api/client"

const props = defineProps({
  accountId: { type: Number, required: true },
  accountLabel: { type: String, required: true },
  conversation: Boolean,
  shanghaiExample: Boolean,
  disabled: Boolean,
  draft: { type: String, default: "" },
  richDraft: Boolean,
  hasFile: Boolean,
})
const emit = defineEmits(["insert"])
const visible = ref(false), editing = ref(false), ready = ref(false)
const busy = ref(false), saving = ref(false), error = ref("")
const phrases = ref([]), prompt = ref("")
let key = 0
function editablePhrase(value) {
  return { text: "", format: "text", media: null, ...(typeof value === "string" ? { text: value } : value), key: ++key, file: null }
}
const formats = [
  { tag: "b", label: "加粗" }, { tag: "i", label: "斜体" }, { tag: "u", label: "下划线" },
  { tag: "a", label: "链接" },
]
function formatText(phrase, tool, event) {
  const input = event.currentTarget.closest(".reply-row").querySelector("textarea")
  const start = input.selectionStart, end = input.selectionEnd
  const encode = phrase.format === "html" ? value => value : escapePhraseText
  const selected = encode(phrase.text.slice(start, end)) || (tool.tag === "a" ? "链接文字" : "文字")
  const openTag = tool.tag === "a" ? '<a href="https://example.com">' : `<${tool.tag}>`
  const result = encode(phrase.text.slice(0, start)) + openTag + selected + `</${tool.tag}>` + encode(phrase.text.slice(end))
  if (result.length > 4000) return ElMessage.warning("常用语不能超过 4000 字")
  phrase.text = result
  phrase.format = "html"
}
function chooseFile(phrase, event) {
  const file = event.target.files?.[0]
  event.target.value = ""
  if (!file) return
  if (!file.size || file.size > 50 * 1024 * 1024) return ElMessage.warning("请选择非空且不超过 50MB 的附件")
  phrase.file = file
}
const shanghaiPrompt = `你是上海商务 KTV 的预约客服。用自然、礼貌的中文短句，先回答客人刚问的事，再问一个推进预约的问题。客人只发“在吗”“1”或表情时，先接住话，例如“在的，您想了解包厢价格，还是约个时间？”语意不清时问清指的是哪件事，避免生硬反问。

预约先确认日期、开始时间、人数和上海的大致区域。客人已经说过的信息直接沿用。按需要再问时长、预算、包厢需求和称呼，不要一上来让客人填整张表。

询价时分清包厢费、酒水和最低消费。只引用当前对话中客服已确认且仍适用的信息。档期、价格、地址、订金或退款规则不明确时，说明哪项需要人工核实。没有确认结果前，不承诺订好、不催付款。

信息齐备时用一句话复述日期、时间、人数、区域和需求，请客人核对。只输出本次要发的一条回复。`

function beforeClose(done) {
  if (!saving.value) done()
}
function open() {
  editing.value = !props.conversation
  visible.value = true
  return load()
}
async function load() {
  busy.value = true
  ready.value = false
  error.value = ""
  try {
    const { data } = await getInboxPreferences(props.accountId)
    phrases.value = data.phrases.map(editablePhrase)
    prompt.value = data.prompt
    ready.value = true
  } catch (e) {
    error.value = getErrorMessage(e, "回复设置加载失败")
  } finally {
    busy.value = false
  }
}
async function save() {
  saving.value = true
  error.value = ""
  try {
    for (const phrase of phrases.value) {
      if (phrase.file) {
        phrase.media = (await uploadPhraseMedia(props.accountId, phrase.file)).data
        phrase.file = null
      }
    }
    const items = phrases.value.map(({ text, format, media }) => format === "text" && !media ? text : { text, format, media })
    const { data } = await saveInboxPreferences(props.accountId, { phrases: items, prompt: prompt.value })
    phrases.value = data.phrases.map(editablePhrase)
    if (props.conversation) editing.value = false
    else visible.value = false
    ElMessage.success("已保存当前账号的回复设置")
  } catch (e) {
    error.value = getErrorMessage(e, "保存失败，请重试")
  } finally {
    saving.value = false
  }
}
function insert(phrase) {
  if (phrase.media && props.hasFile) {
    error.value = "草稿已有附件，请先移除再插入"
    return
  }
  const rich = props.richDraft || phrase.format === "html"
  const text = (rich && !props.richDraft ? escapePhraseText(props.draft) : props.draft)
    + (rich && phrase.format !== "html" ? escapePhraseText(phrase.text) : phrase.text)
  if (text.length > 4000) {
    error.value = "插入后超过 4000 字，请先缩短草稿"
    return
  }
  emit("insert", { text, rich, media: phrase.media })
  visible.value = false
}
</script>

<style scoped>
.reply-tools { display: grid; gap: 12px; }
.reply-row { display: grid; gap: 8px; padding-bottom: 12px; border-bottom: 1px solid var(--border); overflow-wrap: anywhere; }
.phrase-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.phrase-actions :deep(.el-button) { margin: 0; }
.phrase-upload { position: relative; padding: 6px 10px; color: var(--primary); cursor: pointer; }
.phrase-upload input { position: absolute; inset: 0; width: 100%; opacity: 0; cursor: pointer; }
.phrase-upload:focus-within { outline: 2px solid var(--primary); }
.phrase-preview { display: grid; gap: 4px; }
.phrase-preview small,.phrase-attachment { display: block; color: var(--muted); }
.phrase { padding: 10px; text-align: left; white-space: pre-wrap; overflow-wrap: anywhere; background: var(--panel); color: var(--text); border: 1px solid var(--border); border-radius: 6px; }
</style>
