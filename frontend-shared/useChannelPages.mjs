import { computed, onScopeDispose, reactive, ref, watch } from "vue"
import { channelCache } from "./channelCache.mjs"

export function useChannelPages({ view, scope, filters, fetchPage, describeError, cache = channelCache(), continuous = false }) {
  const rows = ref([])
  const groups = ref([])
  const loading = ref(false)
  const error = ref("")
  const paging = reactive({ page: 1, total: 0, pageSize: 10 })
  const pages = new Map()
  const hasMore = computed(() => continuous && paging.page * paging.pageSize < paging.total)
  let feedKey
  let resumeUntil = 0
  let timer
  let sequence = 0
  const query = computed(() => {
    if (!view()) return null
    const params = { compact: true, disabled: view() === "disabled", ...filters() }
    return Object.fromEntries(Object.entries(params).filter(([, value]) => value != null && value !== ""))
  })

  function clear() {
    clearTimeout(timer)
    sequence++
    cache.clear()
    pages.clear()
    feedKey = null
    rows.value = []
    groups.value = []
    error.value = ""
    loading.value = false
    Object.assign(paging, { page: 1, total: 0, pageSize: 10 })
  }

  async function load(page = pages.get(view()) || 1, refresh = false) {
    clearTimeout(timer)
    const id = ++sequence
    const owner = scope()
    if (refresh) {
      cache.clear()
      feedKey = null
    }
    if (!query.value || !owner) {
      loading.value = false
      return
    }
    const params = { ...query.value, page, page_size: paging.pageSize }
    const append = continuous && page > 1
    const current = () => id === sequence && scope() === owner
    loading.value = true
    error.value = ""
    try {
      const data = await cache.read(owner, params, fetchPage)
      if (!current()) return
      if (append) {
        // Recent activity can move a channel across a batch boundary.
        const byId = new Map(rows.value.map(item => [item.id, item]))
        for (const item of data.items) byId.set(item.id, item)
        rows.value = [...byId.values()]
      } else {
        rows.value = data.items
      }
      groups.value = data.groups
      if (!continuous) pages.set(view(), data.page)
      else if (!append) {
        feedKey = JSON.stringify(query.value)
        resumeUntil = Date.now() + 30000
      }
      Object.assign(paging, { page: data.page, total: data.total })
    } catch (err) {
      if (!current()) return
      if ([401, 403].includes(err.response?.status)) clear()
      if (!append) {
        rows.value = []
        paging.total = 0
      }
      error.value = describeError(err)
    } finally {
      if (current()) loading.value = false
    }
  }

  watch([view, scope, query], ([tab, owner, params], [previous, oldOwner, last]) => {
    if (oldOwner !== undefined && oldOwner !== owner) clear()
    clearTimeout(timer)
    sequence++
    if (!tab || !owner) {
      loading.value = false
      return
    }
    if (continuous) {
      // Keep the loaded rows in place when returning from a channel detail.
      if (!previous && feedKey === JSON.stringify(params) && Date.now() < resumeUntil) return
      feedKey = null
      error.value = ""
      paging.page = 1
    }
    if (continuous || tab !== previous) {
      rows.value = []
      groups.value = []
      paging.total = 0
    }
    if (tab === previous) {
      if (!continuous) pages.set(tab, 1)
      if (params.keyword && params.keyword !== last?.keyword) {
        loading.value = true
        timer = setTimeout(() => load(1), 250)
        return
      }
    }
    load()
  }, { immediate: true })
  onScopeDispose(() => {
    clearTimeout(timer)
    sequence++
  })
  return {
    rows, groups, paging, loading, error, clear, hasMore,
    loadMore() {
      if (!hasMore.value || loading.value || !view()) return
      return load(paging.page + 1)
    },
    refresh: () => load(undefined, true),
    change(page, size) {
      if (paging.pageSize !== size) {
        pages.clear()
        paging.pageSize = size
        page = 1
      }
      return load(page)
    },
  }
}
