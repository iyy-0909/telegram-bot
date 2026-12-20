<template>
  <ChannelSelect
    v-model="model"
    :channels="channels"
    :format-label="label"
    value-key="id"
    fit-input-width
    placeholder="请选择目标频道"
    no-data-text="暂无已绑定可用 Bot 的频道"
    no-match-text="没有找到匹配的频道"
    :value-on-clear="() => null"
  >
    <el-option
      v-if="model && !channels.some(channel => channel.id === model)"
      :value="model"
      label="原频道不可用，请重新选择"
      disabled
    />
  </ChannelSelect>
</template>

<script setup>
import ChannelSelect from "./ChannelSelect.vue"

const model = defineModel({ type: Number, default: null })
defineProps({ channels: { type: Array, required: true } })

function label(channel) {
  return [channel.title, channel.username || channel.chat_id, channel.bot_name].filter(Boolean).join(" / ")
}
</script>
