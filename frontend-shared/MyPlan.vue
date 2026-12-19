<template>
  <section class="my-plan" :class="{ compact: mobile }" v-loading="loading" aria-label="我的套餐">
    <header>
      <h2>我的套餐</h2>
      <request-button v-if="!mobile" :icon="Refresh" :disabled="busy" :loading="loading" @click="load(true)">刷新</request-button>
    </header>
    <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" />
    <template v-if="loaded">
      <div class="membership">
        <div class="identity">
          <strong>{{ paid ? '付费版' : '免费版' }}</strong>
          <el-tag :type="expired ? 'danger' : nearExpiry ? 'warning' : 'success'">
            {{ expired ? '已到期' : nearExpiry ? '即将到期' : '使用中' }}
          </el-tag>
          <span class="username">{{ user.username }}</span>
        </div>
        <div>{{ user.access_expires_at ? '到期时间：' + planTime(user.access_expires_at) : '永久有效' }}</div>
        <p v-if="expired">业务已暂停。审核通过后，请检查采集账号并手动启动已停止的任务。</p>
        <p v-else-if="!paid">免费版按原文分发，每天发送一次广告，任务、账号和 Bot 数量不限。</p>
        <p v-else>已开通频道管理、内容处理、AI 改写和系统设置，免每日广告。可在「账号管理」中为每个账号单独配置消息通知。</p>
        <details v-if="features.length">
          <summary>{{ expired ? '套餐包含' : '已开通' }} {{ features.length }} 项功能</summary>
          <p>{{ features.join('、') }}</p>
        </details>
      </div>

      <section v-if="previews.length" class="benefits" aria-label="付费版权益">
        <div class="benefits-title">
          <h3>付费版权益</h3>
          <el-tag type="success" effect="plain" size="small">免每日广告</el-tag>
        </div>
        <el-tabs :model-value="selectedFeature" @update:model-value="emit('update:focusFeature', $event)">
          <el-tab-pane v-for="feature in previews" :key="feature.key" :label="feature.title" :name="feature.key">
            <h4>{{ feature.headline }}</h4>
            <p>{{ feature.detail }}</p>
            <p class="example">{{ feature.example }}</p>
          </el-tab-pane>
        </el-tabs>
      </section>

      <div v-if="pending" class="request-line">
        <div>
          <h3>付费版{{ pending.kind === "renew" ? "续期" : "开通" }} · {{ pending.days }} 天</h3>
          <p>申请 #{{ pending.id }} 正在等待管理员审核</p>
        </div>
        <request-button :loading="busy" @click="cancel">撤回申请</request-button>
      </div>
      <div v-else-if="!paid || user.access_expires_at" class="apply">
        <h3>{{ paid ? "续期付费版" : "升级付费版" }}</h3>
        <p v-if="!paid && !previews.length">开放频道管理、内容处理、AI 改写、系统设置和消息通知，免每日广告。</p>
        <div class="choices">
          <el-radio-group v-model="days" aria-label="申请时长" :disabled="busy">
            <el-radio-button v-for="day in [30, 90, 365]" :key="day" :value="day">{{ day }} 天</el-radio-button>
          </el-radio-group>
          <request-button type="primary" :loading="busy" @click="apply">{{ paid ? "申请续期" : "申请开通" }}</request-button>
        </div>
        <p v-if="paid && !expired">管理员审核后从当前到期日顺延 {{ days }} 天，不自动扣费。</p>
        <p v-else>管理员审核通过后生效 {{ days }} 天，不自动扣费。</p>
        <p v-if="!paid" class="excluded">不含批量替换、客服机器人和系统告警。</p>
      </div>

      <div class="history">
        <h3>申请记录</h3>
        <el-empty v-if="!items.length" :image-size="64" description="暂无套餐申请" />
        <ol v-else>
          <li v-for="item in items" :key="item.id">
            <div class="request-line">
              <strong>#{{ item.id }} · {{ item.kind === "renew" ? "续期" : "开通" }} {{ item.days }} 天</strong>
              <el-tag size="small" :type="planStates[item.status][1]">{{ planStates[item.status][0] }}</el-tag>
            </div>
            <p>提交于 {{ planTime(item.created_at) }}</p>
            <p v-if="item.granted_until">开通至 {{ planTime(item.granted_until) }}</p>
            <p v-if="item.reason" class="reason">拒绝原因：{{ item.reason }}</p>
          </li>
        </ol>
      </div>
    </template>
  </section>
</template>

<script setup>
import { computed, onMounted, ref } from "vue"
import { ElMessage, ElMessageBox } from "element-plus"
import { Refresh } from "@element-plus/icons-vue"
import { planStates, planTime } from "./planApi.mjs"
import { paidPreviews } from "./paidFeatures.mjs"

const props = defineProps({
  user: { type: Object, required: true },
  api: { type: Object, required: true },
  focusFeature: { type: String, default: "" },
  mobile: Boolean,
})
const emit = defineEmits(["updated", "update:focusFeature"])
const previews = computed(() => paidPreviews(props.user))
const selectedFeature = computed(() => previews.value.find(item => item.key === props.focusFeature)?.key || previews.value[0]?.key)
const days = ref(30)
const items = ref([])
const features = ref([])
const loading = ref(false)
const loaded = ref(false)
const busy = ref(false)
const error = ref("")
const pending = computed(() => items.value.find(item => item.status === "pending"))
const paid = computed(() => props.user.plan_tier === "paid")
const expired = computed(() => props.user.access_state === "expired")
const nearExpiry = computed(() => Date.parse(props.user.access_expires_at) - Date.now() <= 3 * 86400000)

function message(err) {
  const detail = err.response?.data?.detail
  return typeof detail === "string" ? detail : "套餐信息暂时不可用，请稍后刷新"
}
async function load(notify = false) {
  if (loading.value || busy.value) return
  loading.value = true
  error.value = ""
  try {
    const { data } = await props.api.list()
    if (data.user.id !== props.user.id) return
    items.value = data.items
    features.value = data.features
    loaded.value = true
    emit("updated", data.user)
    if (notify) ElMessage.success({ message: "套餐信息已刷新", duration: 1200, grouping: true })
  } catch (err) {
    error.value = message(err)
  } finally {
    loading.value = false
  }
}

async function changeRequest(action, success) {
  if (busy.value || loading.value) return
  busy.value = true
  error.value = ""
  try {
    const { data } = await action()
    items.value = [data.item, ...items.value.filter(row => row.id !== data.item.id)].slice(0, 20)
    ElMessage.success(success)
  } catch (err) {
    error.value = message(err)
  } finally {
    busy.value = false
  }
}
function apply() {
  return changeRequest(() => props.api.apply(days.value), "申请已提交，等待管理员审核")
}
async function cancel() {
  const id = pending.value.id
  try {
    await ElMessageBox.confirm(`确认撤回申请 #${id}？当前套餐不会改变。`, "撤回申请", {
      confirmButtonText: "确认撤回", cancelButtonText: "取消", type: "warning",
    })
  } catch { return }
  await changeRequest(() => props.api.cancel(id), "申请已撤回")
}
onMounted(() => load())
defineExpose({ load })
</script>

<style scoped>
.my-plan { max-width: 880px; min-height: 180px; overflow-wrap: anywhere; color: var(--el-text-color-primary); }
header, .identity, .choices, .request-line { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }
header, .request-line { justify-content: space-between; }
header { margin-bottom: 16px; }
h2, h3, h4, p, ol { margin: 0; }
h2 { font-size: 20px; }
h3, .identity strong { font-size: 16px; }
.membership, .benefits, .apply, .history, .my-plan > .request-line {
  background: var(--el-bg-color); padding: 20px; border-bottom: 1px solid var(--el-border-color-light);
}
.identity { margin-bottom: 12px; }
p, .identity span { color: var(--el-text-color-regular); margin-top: 5px; font-size: 14px; line-height: 1.6; }
.benefits-title { display: flex; align-items: center; gap: 10px; margin-bottom: 8px; }
.benefits h4 { font-size: 16px; line-height: 1.5; }
.example {
  margin-top: 12px;
  padding: 10px 12px;
  border-left: 3px solid var(--el-color-primary);
  background: var(--el-color-primary-light-9);
}
.excluded { font-size: 13px; }
.identity .username { margin: 0 0 0 auto; }
summary { margin-top: 10px; cursor: pointer; color: var(--el-color-primary-dark-2); font-size: 14px; }
.choices { gap: 16px; margin: 14px 0 8px; }
.choices :deep(.el-radio-button__inner) { min-width: 82px; }
ol { list-style: none; padding: 0; }
li { padding: 14px 0; }
li + li { border-top: 1px solid var(--el-border-color-lighter); }
.reason { color: var(--el-color-danger-dark-2); }
.compact { padding: 16px 12px calc(90px + env(safe-area-inset-bottom)); }
@media (max-width: 600px) {
  .my-plan:not(.compact) { padding-bottom: 16px; }
  .membership, .benefits, .apply, .history, .my-plan > .request-line { padding: 12px 16px; }
  .benefits-title { margin-bottom: 4px; }
  .choices { gap: 10px; margin-top: 10px; }
  .benefits :deep(.el-tabs__item) { height: 44px; padding-inline: 12px; }
  .choices > * { width: 100%; }
  .choices :deep(.el-radio-button) { flex: 1; }
  .choices :deep(.el-radio-button__inner) { min-width: 0; width: 100%; padding: 12px 4px; }
  .my-plan :deep(.el-button) { min-height: 40px; }
}
</style>
