<template>
  <div class="runtime-dashboard">
    <OperationsOverview :dashboard="dashboard" :loading="loading" :error="error"
      :open="open" :refresh="refreshAll" :reload="refresh" />
    <slot :revision="revision" />
  </div>
</template>

<script setup>
import { ref } from "vue"
import OperationsOverview from "../../../frontend-shared/OperationsOverview.vue"

const props = defineProps({
  dashboard: Object,
  loading: Boolean,
  error: String,
  refresh: { type: Function, required: true },
  open: { type: Function, required: true },
})
const revision = ref(0)
function refreshAll() {
  revision.value++
  return props.refresh()
}
</script>

<style scoped>
.runtime-dashboard { display: grid; gap: 16px; grid-template-columns: minmax(0, 1fr); }
</style>
