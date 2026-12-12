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
          <div class="subtle">最近测试：{{ row.testLabel }}</div>
          <div v-if="row.last_test_status === 'error'" class="failure">{{ row.last_test_message }}</div>
          <div class="actions">
            <request-button :icon="Setting" :disabled="busy" @click="edit(row)">配置</request-button>
            <request-button :icon="Promotion" type="primary" plain :loading="testing === row.account_id"
              :disabled="busy || !row.canTest" @click="test(row)">测试推送</request-button>
          </div>
        </article>
      </div>
    </div>

    <el-dialog v-model="visible" title="配置消息通知" width="min(460px, calc(100vw - 24px))"
      align-center append-to-body destroy-on-close :close-on-click-modal="false"
      :close-on-press-escape="!busy" :show-close="!busy" @closed="draft = null">
      <el-form v-if="draft" ref="form" class="push-form" :model="draft" label-position="top" @submit.prevent>
        <div class="identity">
          <strong>{{ draft.account_name }} · {{ draft.username }}</strong>
          <el-switch v-model="draft.enabled" active-text="启用" :disabled="!draft.account_enabled || busy" />
        </div>
        <el-alert v-if="!draft.account_enabled" type="warning" title="账号已禁用，暂时不能测试和接收通知。" :closable="false" />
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
            <request-button :icon="MagicStick" :disabled="busy" :loading="generating" @click="generate">自动生成</request-button>
          </div>
        </el-form-item>
        <el-alert v-if="formError" type="error" show-icon :closable="false" :title="formError" />
      </el-form>
      <template #footer>
        <request-button :disabled="busy" @click="visible = false">取消</request-button>
        <request-button type="primary" :loading="saving" :disabled="busy" @click="save">保存配置</request-button>
      </template>
    </el-dialog>
  </section>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from "vue"
import { ArrowLeft, MagicStick, Promotion, Refresh, Setting } from "@element-plus/icons-vue"
import { ElMessage, ElMessageBox } from "element-plus"
import { searchRows } from "./search.mjs"

const props = defineProps({ api: { type: Object, required: true }, mobile: Boolean })
defineEmits(["back"])
const sounds = ["bell", "chime", "glass", "minuet", "pop", "success"]
let feedback
function notify(type, message) {
  feedback?.close()
  feedback = ElMessage({ type, message, duration: type === "error" ? 4500 : 2000 })
}
const rows = ref([])
const keyword = ref("")
const loading = ref(false)
const saving = ref(false)
const generating = ref(false)
const testing = ref(null)
const busy = computed(() => loading.value || saving.value || generating.value || testing.value !== null)
// The desktop table evaluates its column slots separately from the panel.
const pending = reactive({ busy, testing })
const error = ref("")
const formError = ref("")
const visible = ref(false)
const form = ref()
const draft = ref(null)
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
  draft.value = { ...row, key: "", encryption: "", encrypted: row.bark_encrypted }
  formError.value = ""
  visible.value = true
}

function resetValidation() {
  formError.value = ""
  form.value?.clearValidate()
}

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

async function save() {
  if (busy.value) return
  saving.value = true
  formError.value = ""
  try {
    if (!await form.value.validate().catch(() => false)) return
    const d = draft.value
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
    const result = await props.api.save(d.account_id, { ...payload, provider: d.provider, enabled: d.enabled })
    replace(result.data)
    visible.value = false
    notify("success", "通知配置已保存")
  } catch (e) {
    formError.value = readError(e)
  } finally {
    saving.value = false
  }
}

async function generate() {
  const d = draft.value
  if ((d.ntfy_url.trim() || d.provider !== rows.value.find(r => r.account_id === d.account_id).provider || d.enabled)
    && !await confirmAction("生成后将立即保存新 ntfy 主题，并暂停此账号的推送。确定继续？")) return
  generating.value = true
  try {
    const { setting } = (await props.api.generate(d.account_id)).data
    replace(setting)
    edit(display(setting))
    resetValidation()
    notify("success", "已保存新主题，请订阅后启用")
  } catch (e) {
    formError.value = readError(e)
  } finally {
    generating.value = false
  }
}

async function test(row) {
  testing.value = row.account_id
  try {
    const { setting } = (await props.api.test(row.account_id)).data
    replace(setting)
    notify("success", row.channel + " 已接受测试推送，请检查手机")
  } catch (e) {
    const message = readError(e)
    notify("error", message)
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
.push-form { max-height: 64dvh; overflow-y: auto; padding: 2px 4px; }
.push-form .identity { margin-bottom: 14px; }
.push-form .el-form-item { margin-bottom: 20px; }
.topic { width: 100%; }
@media (max-width: 1050px) {
  .wide { display: none; }
  .narrow { display: block; }
  .push-list { padding: 12px; }
  .push-heading { margin-bottom: 12px; }
  h2 { font-size: 17px; }
}
</style>
