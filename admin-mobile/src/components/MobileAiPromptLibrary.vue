<template>
  <div class="prompt-library" :aria-busy="loading || busy">
    <div class="toolbar">
      <el-input v-model="keyword" clearable aria-label="搜索提示词" placeholder="搜索名称、类型或内容" />
      <request-button type="primary" :disabled="loading || busy || forbidden" @click="edit()">新增提示词</request-button>
    </div>
    <p class="help">固定模式可在任务中选择模板，分类模式优先使用同类型中最近保存且已启用的模板。两种模式都会应用供应商的专属要求。</p>
    <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" />
    <request-button v-if="error && !forbidden" :loading="loading" :disabled="busy" @click="load">重新加载提示词</request-button>
    <el-skeleton v-if="loading && !prompts.length" :rows="5" animated />
    <template v-else-if="!forbidden && prompts.length">
      <div v-if="filtered.length" class="list">
        <article v-for="row in visible" :key="row.id" class="prompt">
          <header>
            <strong>{{ row.name }}</strong>
            <el-tag size="small" :type="row.enabled ? 'success' : 'info'">
              {{ row.is_default ? "系统默认" : row.enabled ? "已启用" : "已停用" }}
            </el-tag>
          </header>
          <p class="meta">{{ contentTypeLabel(row.content_type) }} · 固定引用 {{ promptUsageLabel(row) }}</p>
          <p class="excerpt">{{ row.content }}</p>
          <p v-if="row.updated_at" class="meta">更新于 {{ row.updated_at.replace("T", " ").slice(0, 19) }}</p>
          <div class="actions">
            <request-button text type="primary" :disabled="busy || loading" @click="edit(row)">编辑</request-button>
            <request-button text :disabled="busy || loading" @click="edit(row, true)">复制</request-button>
            <template v-if="!row.is_default">
              <request-button text type="primary" :loading="pending === 'default-' + row.id"
                :disabled="busy || loading || !row.enabled" @click="setDefault(row)">设为默认</request-button>
              <el-popconfirm title="确定删除这个提示词吗？删除后无法恢复。" width="224"
                :disabled="busy || loading || !!row.usage_count" @confirm="remove(row)">
                <template #reference>
                  <request-button text type="danger" :disabled="busy || loading || !!row.usage_count"
                    :loading="pending === 'delete-' + row.id">删除</request-button>
                </template>
              </el-popconfirm>
            </template>
          </div>
        </article>
        <request-button v-if="filtered.length > visible.length" @click="limit += pageSize">显示更多（还有 {{ filtered.length - visible.length }} 条）</request-button>
      </div>
      <el-empty v-else :image-size="54" description="没有匹配的提示词，请调整或清空搜索。">
        <request-button @click="keyword = ''">清空搜索</request-button>
      </el-empty>
    </template>
    <el-empty v-else-if="!error" :image-size="54" description="暂无提示词，请点击“新增提示词”创建。" />
    <AiPromptDialog v-model:visible="open" compact :is-edit="!!current.id" :prompt="current"
      :load-presets="aiPromptsApi.getAiPromptPresets" :saving="pending === 'save'" :request-actions="{ submit: save }" />
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue"
import { ElMessage } from "element-plus"
import { aiPromptsApi } from "../api"
import { getErrorMessage, isCanceledRequest } from "../api/client"
import { searchRows } from "../utils/search"
import AiPromptDialog from "../../../frontend-shared/AiPromptDialog.vue"
import { contentTypeLabel, promptUsageLabel } from "../../../frontend-shared/aiContentTypes.mjs"

const props = defineProps({ refreshing: Boolean })
const pageSize = 12
const prompts = ref([])
const keyword = ref("")
const limit = ref(pageSize)
const filtered = computed(() => searchRows(prompts.value, keyword.value, "templates",
  row => [contentTypeLabel(row.content_type), row.is_default ? "系统默认" : ""]))
const visible = computed(() => filtered.value.slice(0, limit.value))
const loading = ref(false)
const error = ref("")
const forbidden = ref(false)
const current = ref({})
const open = ref(false)
const pending = ref("")
const busy = computed(() => !!pending.value)
let active = true

async function load() {
  if (loading.value || busy.value) return
  loading.value = true
  try {
    const { data } = await aiPromptsApi.getAiPrompts()
    prompts.value = data || []
    error.value = ""
    forbidden.value = false
  } catch (err) {
    if (!active || isCanceledRequest(err)) return
    forbidden.value = err.response?.status === 403
    error.value = forbidden.value ? "当前账号没有管理提示词的权限。" : getErrorMessage(err, "提示词加载失败，请重试。")
  } finally {
    loading.value = false
  }
}

function edit(row = {}, duplicate = false) {
  current.value = duplicate
    ? { ...row, id: null, name: row.name.slice(0, 97) + " 副本", is_default: false, enabled: false }
    : row
  open.value = true
}

async function change(action, request, success) {
  if (!active || busy.value || loading.value || forbidden.value) return
  pending.value = action
  try {
    await request()
    if (!active) return
    if (action === "save") {
      open.value = false
      keyword.value = ""
    }
    ElMessage.success(success)
  } catch (err) {
    if (active && !isCanceledRequest(err)) {
      forbidden.value = err.response?.status === 403
      const message = getErrorMessage(err, "操作失败，请重试。")
      if (forbidden.value) error.value = message
      ElMessage.error(message)
    }
    return
  } finally {
    pending.value = ""
  }
  await load()
}

function save({ id, ...data }) {
  return change("save", () => id ? aiPromptsApi.updateAiPrompt(id, data) : aiPromptsApi.createAiPrompt(data),
    id ? "提示词已保存" : "提示词已创建")
}
function setDefault(row) {
  return change("default-" + row.id, () => aiPromptsApi.setDefaultAiPrompt(row.id), "已设为系统默认提示词")
}
function remove(row) {
  if (row.is_default || row.usage_count) return
  return change("delete-" + row.id, () => aiPromptsApi.deleteAiPrompt(row.id), "提示词已删除")
}

watch(keyword, () => { limit.value = pageSize })
watch(() => props.refreshing, (value, previous) => { if (previous && !value && !open.value) load() })
onMounted(load)
onBeforeUnmount(() => { active = false })
</script>

<style scoped>
.prompt-library { min-width: 0; overflow-wrap: anywhere; }
.toolbar { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 8px; }
.toolbar .el-button { min-height: 44px; margin: 0; padding-inline: 12px; }
.help, .meta { color: var(--el-text-color-secondary); font-size: 12px; line-height: 1.5; }
.meta { margin: 4px 0; }
.list { display: grid; grid-template-columns: minmax(0, 1fr); gap: 10px; }
.prompt { background: var(--panel); border: 1px solid var(--border); border-radius: 8px; padding: 12px 12px 0; }
header { display: flex; justify-content: space-between; align-items: baseline; gap: 8px; }
header .el-tag { flex-shrink: 0; }
.excerpt { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; overflow: hidden; margin: 8px 0; line-height: 1.5; }
.actions { margin-top: 8px; display: flex; align-items: center; flex-wrap: wrap; border-top: 1px solid var(--border); }
.actions .el-button { min-height: 44px; padding-inline: 8px; margin: 0; }
.actions .el-button--danger { margin-left: auto; }
</style>
