<template>
  <ChannelPicker v-model="model" v-bind="$attrs" :channels="channels" :bot-id="botId"
    :loading="loading" loading-text="正在加载频道" no-data-text="暂无可选频道">
    <template #status="{ channel }">
      <StatusTag :status="channel.status" />
    </template>
  </ChannelPicker>
  <div v-if="error" role="alert">
    {{ error }}
    <el-button link type="primary" @click="loadChannels()">重新加载</el-button>
  </div>
</template>

<script setup>
import { ref, watch } from "vue"
import { getChannelOptions } from "../api/myChannels"
import { isCanceledAuthRequest } from "../authSession"
import ChannelPicker from "../../../frontend-shared/ChannelSelect.vue"
import StatusTag from "./StatusTag.vue"

defineOptions({ inheritAttrs: false })
const model = defineModel({ type: [String, Number, Array], default: "" })
const props = defineProps({
  botId: { type: [Number, String], default: null },
  loadOptions: { type: Boolean, default: true },
  initialChannels: Function,
})
const channels = ref([])
const loading = ref(false)
const error = ref("")
let sequence = 0

watch(
  [() => props.botId, () => props.loadOptions, () => props.initialChannels],
  () => loadChannels(sequence === 0 && !props.botId ? props.initialChannels : null),
  { immediate: true },
)

async function loadChannels(initial) {
  const id = ++sequence
  channels.value = []
  error.value = ""
  loading.value = props.loadOptions
  if (!props.loadOptions) return
  try {
    const data = initial ? await initial() : (await getChannelOptions({ bot_id: props.botId || undefined })).data
    if (id === sequence) channels.value = data.items || []
  } catch (err) {
    if (id === sequence && !isCanceledAuthRequest(err)) {
      error.value = err.response?.status === 403 ? "无权查看频道" : "频道加载失败"
    }
  } finally {
    if (id === sequence) loading.value = false
  }
}
</script>
