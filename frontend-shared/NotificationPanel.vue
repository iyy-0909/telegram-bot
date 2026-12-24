<template>
  <div class="push-summary" role="status">
    <span v-if="loading">正在加载消息通知…</span>
    <span v-else-if="error" class="failure">{{ error }}</span>
    <span v-else>消息通知 · 已配置 {{ configuredCount }} 个账号，已启用 {{ activeCount }} 个</span>
    <request-button v-if="!mobile || error" link type="primary" :icon="Refresh"
      :loading="loading" :disabled="busy" @click="load">{{ error ? '重试' : '刷新通知' }}</request-button>
  </div>

  <el-dialog v-model="visible" class="push-dialog" title="配置消息通知" width="min(560px, calc(100vw - 24px))"
    align-center append-to-body destroy-on-close :close-on-click-modal="false"
    :close-on-press-escape="!busy" :show-close="!busy" @closed="draft = null">
    <el-form v-if="draft" ref="form" class="push-form" :class="{ 'show-filters': tab === 'filters' }"
      :model="draft" label-position="top" @submit.prevent>
      <div class="identity">
        <strong>{{ draft.account_name }} · {{ draft.username }}</strong>
        <el-switch v-model="draft.enabled" active-text="启用" :disabled="!draft.account_enabled || busy" />
      </div>
      <el-alert v-if="!draft.account_enabled" type="warning" title="账号已禁用，暂时不能测试和接收通知。" :closable="false" />
      <el-alert v-if="formError" type="error" show-icon :closable="false" :title="formError" />
      <el-tabs v-model="tab" @tab-change="scrollTop">
        <el-tab-pane label="推送设置" name="delivery">
          <el-form-item label="推送渠道">
            <el-radio-group v-model="draft.provider" :disabled="busy" @change="resetValidation">
              <el-radio-button value="ntfy">ntfy</el-radio-button>
              <el-radio-button value="bark">Bark · iPhone</el-radio-button>
            </el-radio-group>
          </el-form-item>
          <template v-if="draft.provider === 'bark'">
            <el-form-item label="Bark 设备 Key" prop="key" :rules="keyRules">
              <el-input v-model="draft.key" type="password" show-password autocomplete="new-password"
                :disabled="busy" :placeholder="draft.has_bark_key ? '已保存 ' + draft.bark_key_hint + '，留空不变' : '填写自建服务器分配的设备 Key'" />
            </el-form-item>
            <el-form-item label="通知铃声">
              <el-select v-model="draft.bark_sound" :disabled="busy" placeholder="系统默认">
                <el-option label="系统默认" value="" />
                <el-option v-for="item in sounds" :key="item" :label="item" :value="item" />
              </el-select>
            </el-form-item>
            <el-form-item label="消息加密">
              <el-switch v-model="draft.encrypted" active-text="AES-256-GCM" :disabled="busy" />
            </el-form-item>
            <el-form-item v-if="draft.encrypted" label="Bark 加密密钥" prop="encryption" :rules="encryptionRules">
              <el-input v-model="draft.encryption" type="password" show-password autocomplete="new-password"
                :disabled="busy" :placeholder="draft.bark_encrypted ? '已设置，留空不变' : '与手机端一致的 32 位密钥'" />
            </el-form-item>
          </template>
          <el-form-item v-else label="ntfy 主题" prop="ntfy_url" :rules="topicRules">
            <div class="topic">
              <el-input v-model="draft.ntfy_url" clearable placeholder="例如 telegram_4_xxxxx" :disabled="busy" />
              <request-button :icon="MagicStick" :disabled="busy" @click="generate">自动生成</request-button>
            </div>
          </el-form-item>
          <div v-if="draft.last_test_at" class="subtle" :class="{ failure: draft.last_test_status === 'error' }">
            最近测试 · {{ draft.testLabel }}
            <div v-if="draft.last_test_message">{{ draft.last_test_message }}</div>
          </div>
        </el-tab-pane>
        <el-tab-pane label="通知内容" name="content">
          <el-form-item label="通知标题" prop="title_template" :rules="titleRules">
            <el-input ref="titleField" v-model="draft.title_template" :disabled="busy"
              placeholder="输入标题或插入变量" @focus="target = 'title_template'" />
          </el-form-item>
          <el-form-item label="通知正文" prop="body_template" :rules="bodyRules">
            <el-input ref="bodyField" v-model="draft.body_template" :disabled="busy" type="textarea"
              :rows="4" resize="vertical" placeholder="输入正文或插入变量" @focus="target = 'body_template'" />
          </el-form-item>
          <div class="variable-bar">
            <span class="subtle">插入{{ target === 'title_template' ? '标题' : '正文' }}</span>
            <el-button link type="primary" :icon="RefreshLeft" :disabled="busy || isDefault" @click="restore">恢复默认</el-button>
          </div>
          <div class="variables">
            <el-button v-for="(label, key) in variables" :key="key" size="small"
              :disabled="busy" @mousedown.prevent @click="insert(key)">{{ label }}</el-button>
          </div>
          <section class="push-preview" aria-label="通知预览">
            <div class="subtle">通知预览 · {{ draft.provider === 'bark' ? 'Bark' : 'ntfy' }}</div>
            <strong>{{ preview.title }}</strong>
            <div class="preview-text">{{ preview.body }}</div>
          </section>
        </el-tab-pane>
        <el-tab-pane label="过滤规则" name="filters">
          <div class="filter-hint">匹配任一规则，当前账号就不推送该消息。</div>
          <div v-for="source in filterSources" :key="source.key" class="filter-row">
            <strong>{{ source.label }}</strong>
            <el-radio-group v-model="draft.filters[source.key]" :aria-label="source.label + '过滤范围'" :disabled="busy">
              <el-radio-button value="none">不过滤</el-radio-button>
              <el-radio-button value="bots">仅过滤机器人</el-radio-button>
              <el-radio-button value="all">全部过滤</el-radio-button>
            </el-radio-group>
          </div>
          <div class="filter-extra">
            <strong>额外过滤</strong>
            <el-checkbox v-model="draft.filters.forwarded" :disabled="busy">转发的消息</el-checkbox>
            <el-checkbox v-model="draft.filters.via_bot" :disabled="busy">通过内联机器人发送的消息</el-checkbox>
          </div>
          <el-form-item label="过滤关键词（可选）" prop="filters.keywords" :rules="keywordRules">
            <el-input v-model="draft.filters.keywords" type="textarea" :rows="3" :disabled="busy"
              placeholder="每行一个关键词，例如&#10;广告&#10;抽奖" />
            <div class="subtle">匹配正文和媒体说明，忽略大小写。最多 50 行，共 2000 个字符。</div>
          </el-form-item>
          <div class="subtle">按 Telegram 标明的发送者识别机器人。测试推送不受过滤规则影响。</div>
        </el-tab-pane>
      </el-tabs>
    </el-form>
    <template #footer>
      <request-button :disabled="busy" @click="visible = false">取消</request-button>
      <request-button :disabled="busy" @click="save(false)">仅保存</request-button>
      <request-button type="primary" :loading="saving" :disabled="busy || !draft?.account_enabled" @click="save(true)">保存并测试</request-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, nextTick, ref, watch } from "vue"
import { MagicStick, Refresh, RefreshLeft } from "@element-plus/icons-vue"
import { ElMessage, ElMessageBox } from "element-plus"
import { filterKeywordError, indexNotifications, notificationFilters } from "./accountNotifications.mjs"

const props = defineProps({
  api: { type: Object, required: true },
  accounts: { type: Array, required: true },
  accountsLoading: Boolean,
  mobile: Boolean,
})
const sounds = ["bell", "chime", "glass", "minuet", "pop", "success"]
const filterSources = [
  { key: "private", label: "私聊" },
  { key: "group", label: "群聊" },
  { key: "channel", label: "频道" },
]
let feedback
function notify(type, message) {
  feedback?.close()
  feedback = ElMessage({ type, message, duration: type === "error" ? 4500 : 2000 })
}
const settings = ref([])
const byId = computed(() => indexNotifications(props.accounts, settings.value))
const rows = computed(() => Array.from(byId.value.values()))
const loading = ref(false)
const saving = ref(false)
const testing = ref(null)
const writing = computed(() => saving.value || testing.value !== null)
const busy = computed(() => props.accountsLoading || loading.value || writing.value)
const error = ref("")
const formError = ref("")
const visible = ref(false)
const form = ref()
const draft = ref(null)
const tab = ref("delivery")
const target = ref("body_template")
const titleField = ref()
const bodyField = ref()
const defaultTitle = "{account}"
const defaultBody = "消息:\n{text}\n\n聊天名称:\n{chat_title}\n\n用户名:\n{username}\n\n时间:\n{time}"
const variables = {
  text: "消息", chat_title: "聊天名称", sender: "发送人", username: "用户名",
  time: "时间", source: "聊天类型", account: "接收账号", account_name: "账号名称",
}
const isDefault = computed(() => draft.value?.title_template === defaultTitle && draft.value?.body_template === defaultBody)
const preview = computed(() => {
  const d = draft.value
  const values = {
    account: d.account_username ? d.username : "Telegram账号 " + d.account_id,
    account_name: d.account_name, chat_title: "项目交流群", sender: "小林", username: "@xiaolin",
    text: "这是一条 " + (d.provider === "bark" ? "Bark" : "ntfy") + " 测试通知。",
    time: new Date().toLocaleString("sv-SE", { hour12: false }), source: "群组",
  }
  const render = t => t.trim().replace(/\{([^{}]*)\}/g, (token, key) => Object.hasOwn(values, key) ? values[key] : token)
  const title = Array.from(render(d.title_template))
  return { title: title.length > 100 ? title.slice(0, 99).join("") + "…" : title.join(""), body: render(d.body_template) }
})
const configuredCount = computed(() => rows.value.filter(r => r.configured).length)
const activeCount = computed(() => rows.value.filter(r => r.active).length)

function readError(e) {
  const detail = e?.response?.data?.detail
  if (typeof detail === "string") return detail
  return e?.response?.status === 403 ? "当前账号没有消息通知权限" : "请求失败，请检查网络后重试"
}

let requestId = 0
async function load() {
  const id = ++requestId
  loading.value = true
  error.value = ""
  try {
    const { data } = await props.api.list()
    if (id !== requestId) return
    if (!Array.isArray(data)) throw new Error("通知设置格式错误")
    settings.value = data
    if (byId.value.size < props.accounts.length) error.value = "部分账号的通知设置暂不可用"
  } catch (e) {
    if (id !== requestId) return
    settings.value = []
    error.value = "消息通知加载失败：" + readError(e)
  } finally {
    if (id === requestId) loading.value = false
  }
}

// A refresh while testing must read the result after the write has completed.
let reloadPending = false
watch(() => props.accountsLoading ? null : props.accounts, accounts => {
  requestId++
  loading.value = false
  if (!accounts?.length) return
  reloadPending = writing.value
  if (!reloadPending) load()
}, { immediate: true })

watch(writing, pending => {
  if (pending || !reloadPending || props.accountsLoading) return
  reloadPending = false
  load()
})

function edit(row) {
  if (busy.value || !row) return
  feedback?.close()
  draft.value = { ...row, key: "", encryption: "", encrypted: row.bark_encrypted,
    filters: notificationFilters(row.filters),
    title_template: row.title_template || defaultTitle, body_template: row.body_template || defaultBody }
  tab.value = "delivery"
  target.value = "body_template"
  formError.value = ""
  visible.value = true
}

function resetValidation() {
  formError.value = ""
  form.value?.clearValidate()
}

function scrollTop() {
  if (form.value) form.value.$el.scrollTop = 0
}

async function insert(key) {
  const field = target.value
  const input = field === "title_template" ? titleField.value.input : bodyField.value.textarea
  const value = draft.value[field]
  const start = input.selectionStart
  const token = "{" + key + "}"
  draft.value[field] = value.slice(0, start) + token + value.slice(input.selectionEnd)
  await nextTick()
  input.focus()
  input.setSelectionRange(start + token.length, start + token.length)
  form.value.validateField(field).catch(() => {})
}

async function restore() {
  if (!await confirmAction("恢复默认标题和正文？保存后生效。")) return
  draft.value.title_template = defaultTitle
  draft.value.body_template = defaultBody
  form.value.clearValidate(["title_template", "body_template"])
}

function templateError(value, limit) {
  if (!value.trim()) return "请填写内容或恢复默认"
  if (Array.from(value).length > limit) return "最多填写 " + limit + " 个字符"
  const rest = value.replace(/\{([^{}]*)\}/g, (token, key) => Object.hasOwn(variables, key) ? "" : token)
  if (/[{}]/.test(rest)) return "请检查变量名称和花括号"
  return ""
}
const titleRules = [rule(value => templateError(value, 100))]
const bodyRules = [rule(value => templateError(value, 1000))]
const keywordRules = [rule(filterKeywordError)]

function rule(check) {
  return { validator: (_, value, done) => {
    const message = check(value)
    done(message ? new Error(message) : undefined)
  }, trigger: "blur" }
}
const keyRules = [rule(value => {
  if (!value.trim()) return draft.value.has_bark_key ? "" : "请输入 Bark 设备 Key"
  return /^[A-Za-z0-9_-]{1,128}$/.test(value.trim()) ? "" : "只填设备 Key，不要粘贴完整网址"
})]
const encryptionRules = [rule(value => {
  if (!value && draft.value.bark_encrypted) return ""
  return /^[!-~]{32}$/.test(value) ? "" : "请输入 32 位可见 ASCII 字符，不含空格"
})]
function topic(value) {
  const raw = value.trim()
  if (!/^https?:\/\//i.test(raw)) return raw.replace(/^\/+|\/+$/g, "")
  try {
    return new URL(raw).pathname.split("/").filter(Boolean).at(-1) || ""
  } catch {
    return raw
  }
}
const topicRules = [rule(value => {
  const name = topic(value)
  if (!name && !draft.value.enabled && !value.trim()) return ""
  return /^[A-Za-z0-9_-]{1,64}$/.test(name) ? "" : "请输入 1 至 64 位字母、数字、下划线或短横线"
})]

async function confirmAction(message) {
  try {
    await ElMessageBox.confirm(message, "确认更改", {
      type: "warning", confirmButtonText: "继续", cancelButtonText: "取消",
    })
    return true
  } catch {
    return false
  }
}

function replace(item) {
  settings.value = settings.value.map(row => row.account_id === item.account_id ? item : row)
}

async function save(alsoTest) {
  if (busy.value) return
  saving.value = true
  formError.value = ""
  try {
    const invalid = await form.value.validate().then(() => null, fields => fields)
    if (invalid) {
      const field = Object.keys(invalid)[0]
      tab.value = field.startsWith("filters.") ? "filters" : field.endsWith("_template") ? "content" : "delivery"
      await nextTick()
      form.value.scrollToField(field)
      return
    }
    const d = draft.value
    if (alsoTest && d.provider === "ntfy" && !topic(d.ntfy_url)) {
      tab.value = "delivery"
      formError.value = "请填写或生成 ntfy 主题后测试"
      return
    }
    const current = byId.value.get(d.account_id)
    if (!current) {
      formError.value = "无法读取此账号的通知设置，请关闭后重试"
      return
    }
    const bark = d.provider === "bark"
    const changes = []
    if (current.enabled && !d.enabled) changes.push("关闭此账号的消息通知")
    if (current.enabled && d.enabled && current.provider !== d.provider) changes.push("切换正在使用的推送渠道")
    if (bark && d.has_bark_key && d.key.trim()) changes.push("更换接收设备")
    if (bark && d.bark_encrypted && !d.encrypted) changes.push("关闭消息加密")
    if (!bark && current.ntfy_url && topic(d.ntfy_url) !== current.ntfy_url) changes.push("更换 ntfy 主题")
    if (changes.length && !await confirmAction("确定" + changes.join("、") + "？")) return
    const payload = bark ? {
      bark_key: d.key.trim() || undefined, bark_sound: d.bark_sound,
      bark_encryption_key: d.encrypted ? d.encryption || undefined : "",
    } : { ntfy_url: topic(d.ntfy_url) }
    const result = await props.api.save(d.account_id, {
      ...payload, provider: d.provider, enabled: d.enabled, filters: d.filters,
      title_template: d.title_template.trim() === defaultTitle ? "" : d.title_template.trim(),
      body_template: d.body_template.trim() === defaultBody ? "" : d.body_template.trim(),
    })
    replace(result.data)
    visible.value = false
    if (alsoTest) await test(byId.value.get(d.account_id), true)
    else notify("success", "通知配置已保存")
  } catch (e) {
    formError.value = readError(e)
    scrollTop()
    scrollTop()
  } finally {
    saving.value = false
  }
}

function generate() {
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  draft.value.ntfy_url = "telegram_" + Array.from(bytes, byte => byte.toString(16).padStart(2, "0")).join("")
  resetValidation()
}

async function test(row, saved = false) {
  if (!row?.canTest || (!saved && busy.value)) return
  testing.value = row.account_id
  try {
    const { setting } = (await props.api.test(row.account_id)).data
    replace(setting)
    notify("success", row.channel + " 已接受测试推送，请检查手机")
  } catch (e) {
    const message = readError(e)
    notify("error", saved ? "配置已保存，测试失败：" + message : message)
    if (e.response?.status === 502) reloadPending = true
  } finally {
    testing.value = null
  }
}

defineExpose({ byId, busy, loading, testing, edit, test })
</script>

<style scoped>
.push-summary, .identity, .topic {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.push-summary {
  flex-wrap: wrap;
  margin-bottom: 12px;
  font-size: 13px;
  color: var(--el-text-color-regular);
  overflow-wrap: anywhere;
}
.subtle { font-size: 13px; color: var(--el-text-color-regular); }
.identity strong { min-width: 0; overflow-wrap: anywhere; }
.identity > :last-child { flex-shrink: 0; }
.failure { color: var(--el-color-danger); overflow-wrap: anywhere; }
.push-form { max-height: min(66dvh, calc(100dvh - 156px)); overflow-y: auto; padding: 2px 4px; }
.push-form .identity { margin-bottom: 6px; }
.push-form .el-form-item { margin-bottom: 20px; }
.variable-bar { display: flex; align-items: center; justify-content: space-between; }
.variables { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 6px; margin: 8px 0 14px; }
.variables .el-button { margin: 0; height: 28px; }
.push-preview { padding: 12px; background: var(--el-fill-color-light); border-radius: var(--el-border-radius-base); overflow-wrap: anywhere; }
.push-preview strong { display: block; color: var(--el-text-color-primary); margin: 6px 0 2px; }
.preview-text { white-space: pre-wrap; line-height: 1.5; max-height: 160px; overflow: auto; }
.topic { width: 100%; }
.filter-hint { padding: 10px 12px; margin-bottom: 8px; background: var(--el-fill-color-light); border-radius: var(--el-border-radius-base); }
.filter-row, .filter-extra { display: flex; align-items: center; gap: 12px; }
.filter-row { justify-content: space-between; min-height: 46px; padding-right: 1px; }
.filter-extra { flex-wrap: wrap; gap: 0 16px; margin: 8px 0 12px; padding-top: 8px; border-top: 1px solid var(--el-border-color-lighter); }
.filter-extra .el-checkbox { margin: 0; }
.filter-hint, .push-form .subtle { line-height: 1.5; }
.push-form .el-textarea + .subtle { margin-top: 6px; }
@media (max-width: 600px) {
  .push-form.show-filters { max-height: calc(100dvh - 164px); }
  .filter-row { gap: 4px; flex-wrap: wrap; }
  .filter-row :deep(.el-radio-button__inner) { padding: 12px 8px; }
  .filter-extra strong { width: 100%; }
  .filter-extra .el-checkbox { height: 40px; }
  .filter-extra :deep(.el-checkbox__label) { white-space: normal; }
  .push-form :deep(.el-tabs__item) { padding-inline: 12px; }
  .variables .el-button { padding-inline: 2px; height: 36px; }
  .push-form :deep(.el-input__inner), .push-form :deep(.el-textarea__inner) { font-size: 16px; }
  :global(.push-dialog .el-dialog__footer) { display: flex; justify-content: flex-end; gap: 6px; }
  :global(.push-dialog .el-dialog__footer .el-button) { min-height: 40px; margin: 0; padding-inline: 10px; }
}
</style>
