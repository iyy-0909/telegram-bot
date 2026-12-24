<template>
  <UsageGuide
    :allowed-menus="allowedMenus"
    :admin="allowedMenus.includes('user-access')"
    :content-processing-enabled="contentProcessingEnabled"
    :can-notify="canNotify"
    :request-actions="{ navigate: menu => emit('navigate', menu) }"
  />
</template>

<script setup>
import UsageGuide from "../../../frontend-shared/UsageGuide.vue"
import { useRequestEmit } from "../../../frontend-shared/requestActions.mjs"

const props = defineProps({
  requestActions: { type: Object, default: () => ({}) },
  allowedMenus: { type: Array, required: true },
  contentProcessingEnabled: Boolean,
  canNotify: Boolean,
})
const rawEmit = defineEmits(["navigate"])
const emit = useRequestEmit(rawEmit, props)
</script>
