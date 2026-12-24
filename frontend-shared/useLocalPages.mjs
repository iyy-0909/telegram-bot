import { computed, ref, watch } from "vue"

// Secondary tables already need their complete dataset for selectors and summaries.
export function useLocalPages(rows) {
  const page = ref(1)
  const pageSize = ref(10)
  watch(rows, () => { page.value = 1 })
  const pageRows = computed(() => rows.value.slice((page.value - 1) * pageSize.value, page.value * pageSize.value))
  const pager = computed(() => ({
    page: page.value, pageSize: pageSize.value, total: rows.value.length,
    change(next, size) {
      page.value = next
      pageSize.value = size
    },
  }))
  return { pageRows, pager }
}
