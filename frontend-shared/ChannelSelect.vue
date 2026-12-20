<template>
  <el-select
    :model-value="modelValue"
    :multiple="multiple"
    :placeholder="placeholder"
    filterable
    clearable
    collapse-tags
    collapse-tags-tooltip
    :allow-create="allowCreate"
    :default-first-option="allowCreate"
    :filter-method="handleFilter"
    class="channel-select"
    @update:model-value="$emit('update:modelValue', $event)"
  >
    <slot />
    <el-option-group
      v-for="group in groupedChannels"
      :key="group.name"
      :label="group.name"
    >
      <el-option
        v-for="channel in group.items"
        :key="channel.id"
        :label="channelLabel(channel)"
        :value="channelValue(channel)"
        :disabled="channel.status !== 'enabled' && !includeDisabled"
      >
        <div class="option-row">
          <span>{{ channelLabel(channel) }}</span>
          <slot name="status" :channel="channel" />
        </div>
      </el-option>
    </el-option-group>
  </el-select>
</template>

<script setup>
import { computed, ref } from "vue"
import { matchesSearch } from "./search.mjs"

const props = defineProps({
  modelValue: {
    type: [String, Number, Array],
    default: "",
  },
  multiple: {
    type: Boolean,
    default: false,
  },
  placeholder: {
    type: String,
    default: "请选择频道",
  },
  includeDisabled: {
    type: Boolean,
    default: false,
  },
  botId: {
    type: [Number, String],
    default: null,
  },
  allowCreate: {
    type: Boolean,
    default: false,
  },
  valueKey: {
    type: String,
    default: "target",
  },
  channels: { type: Array, required: true },
  formatLabel: Function,
})

defineEmits(["update:modelValue"])

const filterKeyword = ref("")

const groupedChannels = computed(() => {
  const groups = new Map()
  const filtered = props.channels.filter((channel) => {
    if (!props.includeDisabled && channel.status !== "enabled") {
      return false
    }

    if (props.botId && channel.bot_id && Number(channel.bot_id) !== Number(props.botId)) {
      return false
    }

    return matchesSearch(
      [
        channel.title,
        channel.username,
        channel.chat_id,
        channel.group_name,
        channel.status,
        channel.target_value,
        channel.bot_name,
      ],
      filterKeyword.value,
    )
  })

  for (const channel of filtered) {
    const groupName = channel.group_name || "默认分组"

    if (!groups.has(groupName)) {
      groups.set(groupName, [])
    }

    groups.get(groupName).push(channel)
  }

  return Array.from(groups.entries()).map(([name, items]) => ({ name, items }))
})

function handleFilter(value) {
  filterKeyword.value = value || ""
}

function channelValue(channel) {
  if (props.valueKey === "id") {
    return channel.id
  }

  return channel.username || channel.chat_id || channel.target_value || ""
}

function channelLabel(channel) {
  if (props.formatLabel) return props.formatLabel(channel)
  const title = channel.title || `频道 ${channel.id}`
  const value = channel.username || channel.chat_id || ""
  const group = channel.group_name || "默认分组"
  const status = { enabled: "正常", disabled: "已停用", error: "异常", pending: "待检测" }[channel.status] || "未检测"
  return [title, value, group, status].filter(Boolean).join(" / ")
}
</script>

<style scoped>
.channel-select {
  width: 100%;
}

.option-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-width: 0;
}

.option-row span {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
