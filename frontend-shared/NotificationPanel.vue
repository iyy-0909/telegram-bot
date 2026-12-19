<template>
  <section class="push-page" :class="{ compact: mobile }">
    <header class="push-heading">
      <request-button v-if="mobile" :icon="ArrowLeft" circle aria-label="返回更多" @click="$emit('back')" />
      <div>
        <h2>消息通知</h2>
        <span class="subtle">已配置 {{ configuredCount }} 个账号 · 已启用 {{ activeCount }} 个</span>
      </div>
      <request-button :icon="Refresh" :loading="loading" :disabled="busy" @click="load">刷新</request-button>
    </header>
    <el-alert v-if="error" type="error" :closable="false" show-icon :title="error" />
    <div v-else v-loading="loading" class="push-list">
      <TableSearch v-model="keyword" label="搜索消息通知账号" placeholder="搜索账号、用户名、ID、渠道或主题"
        :count="filteredRows.length" :total="rows.length" />
      <div v-if="!mobile" class="wide">
        <slot name="table" v-bind="{ filteredRows, emptyText, pending, edit, test }" />
      </div>
      <div class="narrow">
        <el-empty v-if="!loading && !filteredRows.length" :description="emptyText" :image-size="72" />
        <article v-for="row in filteredRows" :key="row.account_id">
          <div class="identity">
            <strong>{{ row.account_name }}</strong>
            <el-tag :type="row.active ? 'success' : 'info'" size="small">
              {{ row.account_enabled ? row.state : '账号已禁用' }}
            </el-tag>
          </div>
          <div class="subtle">{{ row.username }} · #{{ row.account_id }}</div>
          <div class="destination">
            <b>{{ row.channel }}</b> {{ row.destination }}
            <el-tag v-if="row.provider === 'bark' && row.bark_encrypted" size="small" type="success">加密</el-tag>
          </div>
          <div class="subtle">{{ row.templateLabel }} · 最近测试：{{ row.testLabel }}</div>
          <div v-if="row.last_test_status === 'error'" class="failure">{{ row.last_test_message }}</div>
          <div class="actions">
            <request-button :icon="Setting" :disabled="busy" @click="edit(row)">配置</request-button>
            <request-button :icon="Promotion" type="primary" plain :loading="testing === row.account_id"
              :disabled="busy || !row.canTest" @click="test(row)">测试推送</request-button>
          </div>
        </article>
      </div>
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
  </section>
</template>

<script setup>
import { computed, nextTick, onMounted, reactive, ref } from "vue"
import { ArrowLeft, MagicStick, Promotion, Refresh, RefreshLeft, Setting } from "@element-plus/icons-vue"
import { ElMessage, ElMessageBox } from "element-plus"
import { filterKeywordError, notificationFilters } from "./accountNotifications.mjs"
import { searchRows } from "./search.mjs"

const props = defineProps({ api: { type: Object, required: true }, mobile: Boolean })
defineEmits(["back"])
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
const rows = ref([])
const keyword = ref("")
const loading = ref(false)
const saving = ref(false)
const testing = ref(null)
const busy = computed(() => loading.value || saving.value || testing.value !== null)
// The desktop table evaluates its column slots separately from the panel.
const pending = reactive({ busy, testing })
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
const filteredRows = computed(() => searchRows(rows.value, keyword.value, "notifications"))
const emptyText = computed(() => keyword.value.trim() ? "没有匹配的通知账号" : "暂无 Telegram 账号，请先登录账号。")

function display(item) {
  const active = item.account_enabled && item.enabled && item.configured
  const bark = item.provider === "bark"
  const date = item.last_test_at ? new Date(item.last_test_at + "Z") : null
  return {
    ...item,
    active,
    templateLabel: item.title_template || item.body_template ? "自定义内容" : "默认内容",
    canTest: item.account_enabled && item.configured,
    username: item.account_username ? "@" + item.account_username.replace(/^@/, "") : "无用户名",
    channel: bark ? "Bark" : "ntfy",
    state: active ? "已启用" : item.configured ? "已关闭" : "未配置",
    destination: (bark ? item.bark_key_hint : item.ntfy_url) || "未配置",
    testLabel: date ? (item.last_test_status === "success" ? "成功 · " : "失败 · ") +
      date.toLocaleString("sv-SE", { hour12: false }) : "尚未测试",
  }
}

function readError(e) {
  const detail = e?.response?.data?.detail
  if (typeof detail === "string") return detail
  return e?.response?.status === 403 ? "当前账号没有消息通知权限" : "请求失败，请检查网络后重试"
}

async function load() {
  loading.value = true
  error.value = ""
  try {
    rows.value = (await props.api.list()).data.map(display)
  } catch (e) {
    error.value = readError(e)
  } finally {
    loading.value = false
  }
}

function edit(row) {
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
  rows.value = rows.value.map(row => row.account_id === item.account_id ? display(item) : row)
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
    const current = rows.value.find(r => r.account_id === d.account_id)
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
    if (alsoTest) await test(display(result.data), true)
    else notify("success", "通知配置已保存")
  } catch (e) {
    formError.value = readError(e)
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
  testing.value = row.account_id
  try {
    const { setting } = (await props.api.test(row.account_id)).data
    replace(setting)
    notify("success", row.channel + " 已接受测试推送，请检查手机")
  } catch (e) {
    const message = readError(e)
    notify("error", saved ? "配置已保存，测试失败：" + message : message)
    if (e.response?.status === 502) await load()
  } finally {
    testing.value = null
  }
}

onMounted(load)
</script>

<style scoped>
.push-page { min-width: 0; }
.push-heading, .identity, .actions, .topic {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.push-heading { margin-bottom: 16px; }
.push-heading div { flex: 1; }
h2 { font-size: 19px; margin: 0 0 3px; }
.subtle { font-size: 13px; color: var(--el-text-color-regular); }
.push-list {
  padding: 16px;
  min-height: 150px;
  background: var(--el-bg-color);
  border: 1px solid var(--el-border-color-light);
  border-radius: 6px;
}
.narrow { display: none; }
.compact .wide { display: none; }
.compact .narrow { display: block; }
article { border-top: 1px solid var(--el-border-color-light); padding: 14px 0; overflow-wrap: anywhere; }
article:last-child { padding-bottom: 0; }
.identity strong { min-width: 0; overflow-wrap: anywhere; }
.identity > :last-child { flex-shrink: 0; }
.destination { margin: 10px 0 4px; }
.destination b { margin-right: 6px; }
.failure { margin-top: 4px; color: var(--el-color-danger); font-size: 13px; }
.actions { margin-top: 12px; }
.actions .el-button { flex: 1; margin: 0; min-height: 40px; }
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
@media (max-width: 1050px) {
  .wide { display: none; }
  .narrow { display: block; }
  .push-list { padding: 12px; }
  .push-heading { margin-bottom: 12px; }
  h2 { font-size: 17px; }
}
</style>
