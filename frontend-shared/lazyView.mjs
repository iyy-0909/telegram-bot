import { defineAsyncComponent, h, nextTick, shallowRef, watch } from "vue"
import { ElAlert, ElButton, ElMessage, ElMessageBox } from "element-plus"

const loadingView = {
  inheritAttrs: false,
  render: () => h("div", { role: "status", class: "view-loading" }, "正在加载…"),
}

const failedView = {
  inheritAttrs: false,
  render: () => h(ElAlert, {
    title: "功能暂时无法加载，请检查网络后重新打开。若仍失败，请保存其他编辑内容再刷新页面。",
    type: "error", closable: false, showIcon: true,
  }, () => h(ElButton, { link: true, type: "primary", onClick: () => window.location.reload() }, () => "刷新页面")),
}

// Multiple control modules can fail together. Offer one retry for the script
// downloads only. Never replay form submissions or reload drafts automatically.
let retryPrompt
async function loadView(loader) {
  try {
    return await loader()
  } catch (error) {
    retryPrompt ??= ElMessageBox.confirm("请检查网络后重试。重新加载组件不会提交表单。", "功能加载失败", {
      confirmButtonText: "重试加载", cancelButtonText: "取消", type: "warning",
    }).then(() => true, () => false).finally(() => { retryPrompt = null })
    if (!await retryPrompt) throw error
    return loader()
  }
}

export const lazyView = loader => defineAsyncComponent({
  loader: () => loadView(loader), loadingComponent: loadingView, errorComponent: failedView,
})

// Only warm the scripts for an active, nonempty task list. No component is
// mounted and no form data is requested. The explicit action owns retry UI.
const prefetched = new WeakSet()
export function prefetchEditor(...loaders) {
  if (document.hidden || navigator.connection?.saveData) return
  for (const load of loaders) {
    if (prefetched.has(load)) continue
    prefetched.add(load)
    load().catch(() => {})
  }
}

// A parent may immediately need to call a child method (e.g. createTask)
// after switching tabs. Do not rely on nextTick alone to await a network load.
export function useLazyPage(loader, active) {
  const view = shallowRef(loadingView)
  let pending
  async function ready() {
    if (!pending) {
      view.value = loadingView
      pending = loadView(loader).then(module => {
        view.value = module.default
        return true
      }).catch(() => {
        view.value = failedView
        pending = null
        return false
      })
    }
    if (!await pending) return false
    await nextTick()
    return !active || active()
  }
  if (active) watch(active, visible => { if (visible) ready() }, { immediate: true })
  return [view, ready]
}

export async function prepareEditor(loader) {
  try {
    await loadView(loader)
    return true
  } catch {
    ElMessage.error("编辑器加载失败，请检查网络后重试。若仍失败，请刷新页面。")
    return false
  }
}
