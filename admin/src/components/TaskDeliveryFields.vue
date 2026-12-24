<template>
  <section ref="root" class="form-section">
    <div class="title">频道与分发</div>
    <div class="delivery-grid">
      <el-form-item label="任务名称" :class="{ wide: !$slots.copy }">
        <el-input v-model="name" placeholder="留空按源频道自动命名" />
      </el-form-item>
      <slot name="copy" />
      <el-form-item required :error="errors.source_channel">
        <template #label><slot name="sourceLabel">源频道</slot></template>
        <slot />
      </el-form-item>
      <el-form-item label="目标频道" required :error="errors.target_channels">
        <ChannelSelect v-model="targets" multiple allow-create :load-options="channelOptionsEnabled"
          :initial-channels="initialChannels"
          placeholder="选择或输入目标频道" />
        <span v-if="!isEdit" class="binding-note">
          请先在「{{ channelOptionsEnabled ? '我的频道' : 'Bot 管理 → 目标频道绑定' }}」为每个目标频道绑定 Bot
        </span>
      </el-form-item>
      <el-form-item :label="listener ? '监听账号' : defaultAccount ? '采集账号（可选）' : '采集账号'"
        :required="listener || !defaultAccount" :error="errors.account_id">
        <AccountSelect v-model="account" :accounts="accounts" :placeholder="accountPlaceholder" />
      </el-form-item>
      <el-form-item v-if="isEdit" label="分发 Bot">
        <BotSelect v-model="bot" :bots="bots" placeholder="留空按目标频道绑定分发" />
      </el-form-item>
    </div>
  </section>
</template>

<script setup>
import { computed, nextTick, ref } from "vue"
import { taskFieldErrors } from "../../../frontend-shared/taskSetup.mjs"
import AccountSelect from "./AccountSelect.vue"
import BotSelect from "./BotSelect.vue"
import ChannelSelect from "./ChannelSelect.vue"

const props = defineProps({
  kind: { type: String, required: true },
  sources: [String, Array],
  accounts: { type: Array, default: () => [] },
  bots: { type: Array, default: () => [] },
  channelOptionsEnabled: Boolean,
  initialChannels: Function,
  isEdit: Boolean,
})
const name = defineModel("name")
const account = defineModel("account")
const bot = defineModel("bot")
const targets = defineModel("targets")
const listener = computed(() => props.kind === "listener")
const defaultAccount = computed(() => props.accounts.find(item => item.enabled && item.is_default))
const accountPlaceholder = computed(() => {
  if (listener.value) return "选择监听账号"
  const item = defaultAccount.value
  return item ? "默认使用：" + (item.name || "账号 #" + item.id) : "选择采集账号"
})
const root = ref(null)
const attempted = ref(false)
const errors = computed(() => {
  const result = taskFieldErrors(props.kind, props.sources, targets.value, account.value, defaultAccount.value)
  if (attempted.value) return result
  return targets.value?.length && result.target_channels ? { target_channels: result.target_channels } : {}
})

function validate() {
  attempted.value = true
  if (!Object.keys(errors.value).length) return true
  nextTick(() => root.value?.querySelector(".is-error")?.scrollIntoView({ block: "center" }))
  return false
}

defineExpose({ validate })
</script>

<style scoped>
.binding-note { color: var(--el-text-color-regular); font-size: 12px; line-height: 1.6; margin-top: 4px; }
.title { margin-bottom: 10px; font-size: 14px; font-weight: 600; color: var(--el-text-color-primary); }
.delivery-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px 20px; }
.wide { grid-column: 1 / -1; }
.delivery-grid :deep(.el-form-item) { min-width: 0; margin-bottom: 0; }
.delivery-grid :deep(.el-form-item__error) { position: static; width: 100%; padding-top: 4px; }
@media (max-width: 720px) {
  .delivery-grid { grid-template-columns: minmax(0, 1fr); }
}
</style>
