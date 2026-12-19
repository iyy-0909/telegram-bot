<template>
  <request-button text :circle="!conversation" :aria-label="conversation ? '常用语' : '私信设置'"
    :title="conversation ? '常用语' : '私信设置'" :disabled="disabled" :loading="drawer?.busy" @click="open">
    <template v-if="conversation"><el-icon><ChatLineRound /></el-icon>常用语</template>
    <el-icon v-else><Setting /></el-icon>
  </request-button>
  <ReplyPhraseDrawer ref="drawer" v-if="visible" mobile :api="api" :account-id="accountId" :account-label="accountLabel"
    :conversation="conversation" :draft="draft" :rich-draft="richDraft" :has-file="hasFile"
    :prompt-example="shanghaiExample ? shanghaiPrompt : ''"
    @insert="emit('insert', $event)" @closed="visible = false">
    <slot />
  </ReplyPhraseDrawer>
</template>

<script setup>
import { ref } from "vue"
import { ChatLineRound, Setting } from "@element-plus/icons-vue"
import { getInboxPreferences, saveInboxPreferences, uploadPhraseMedia } from "../api"
import ReplyPhraseDrawer from "../../../frontend-shared/ReplyPhraseDrawer.vue"

defineProps({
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
const visible = ref(false)
const drawer = ref(null)
const api = { getInboxPreferences, saveInboxPreferences, uploadPhraseMedia }
function open() {
  visible.value = true
}
const shanghaiPrompt = `你是上海商务 KTV 的预约客服。用自然、礼貌的中文短句，先回答客人刚问的事，再问一个推进预约的问题。客人只发“在吗”“1”或表情时，先接住话，例如“在的，您想了解包厢价格，还是约个时间？”语意不清时问清指的是哪件事，避免生硬反问。

预约先确认日期、开始时间、人数和上海的大致区域。客人已经说过的信息直接沿用。按需要再问时长、预算、包厢需求和称呼，不要一上来让客人填整张表。

询价时分清包厢费、酒水和最低消费。只引用当前对话中客服已确认且仍适用的信息。档期、价格、地址、订金或退款规则不明确时，说明哪项需要人工核实。没有确认结果前，不承诺订好、不催付款。

信息齐备时用一句话复述日期、时间、人数、区域和需求，请客人核对。只输出本次要发的一条回复。`
</script>
