<template>
  <ChannelPicker v-model="model" :channels="channels" :bot-id="botId">
    <template #status="{ channel }">
      <StatusTag :status="channel.status" />
    </template>
  </ChannelPicker>
</template>

<script setup>
import { onMounted, ref, watch } from "vue"
import { getMyChannels } from "../api/myChannels"
import ChannelPicker from "../../../frontend-shared/ChannelSelect.vue"
import StatusTag from "./StatusTag.vue"

const model = defineModel({ type: [String, Number, Array], default: "" })
const props = defineProps({
  botId: { type: [Number, String], default: null },
  loadOptions: { type: Boolean, default: true },
})
const channels = ref([])

watch(
  () => props.botId,
  () => {
    if (props.loadOptions) loadChannels()
  },
)

onMounted(() => {
  if (props.loadOptions) loadChannels()
})

async function loadChannels() {
  if (!props.loadOptions) {
    channels.value = []
    return
  }
  const res = await getMyChannels({
    bot_id: props.botId || undefined,
  })
  channels.value = res.data.items || []
}
</script>
