<template>
  <el-card class="provider-card" :class="{ compact }" shadow="never" :aria-busy="busy">
    <template #header>
      <div class="panel-header">
        <strong>模型供应商</strong>
        <request-button type="primary" :icon="Plus" :disabled="busy || forbidden || !rows.length" @click="edit()">
          新增供应商
        </request-button>
      </div>
      <p>每个供应商可单独设置频道改写、抖音文案和私信拟回复提示词。更换默认 AI 不会改变已有任务绑定的供应商。</p>
    </template>

    <el-alert v-if="forbidden" type="error" show-icon :closable="false"
      title="当前账号没有修改 AI 配置的权限，请联系管理员或刷新页面。" />
    <el-skeleton v-else-if="busy && !rows.length" :rows="4" animated />
    <el-alert v-else-if="!rows.length" type="error" show-icon :closable="false"
      title="模型配置未加载，请点击页面顶部刷新。" />
    <template v-else>
      <TableSearch v-model="keyword" label="搜索模型供应商" placeholder="搜索供应商、模型或密钥状态"
        :count="filtered.length" :total="rows.length" />
      <el-alert v-if="error" type="error" :title="error" :closable="false" show-icon />
      <template v-if="compact">
        <el-empty v-if="!filtered.length" :image-size="54" :description="emptyText" />
        <article v-for="row in filtered" :key="row.id">
          <div class="identity">
            <strong>{{ row.name }}</strong>
            <el-tag v-if="row.id === settings.default_provider">默认 AI</el-tag>
            <el-tag :type="row.configured ? 'success' : 'info'">{{ row.configured ? "已配置" : "未配置" }}</el-tag>
          </div>
          <p>{{ row.model }} · {{ promptStatus(row) }}</p>
          <div class="actions">
            <request-button type="primary" plain :disabled="busy" @click="edit(row)">编辑</request-button>
            <request-button v-if="row.id !== settings.default_provider" :disabled="busy || !row.configured"
              @click="setDefault(row)">设为默认</request-button>
          </div>
        </article>
      </template>
      <el-table v-else v-loading="loading" :data="filtered" max-height="450" row-key="id" :empty-text="emptyText">
        <el-table-column label="供应商" min-width="162" show-overflow-tooltip>
          <template #default="{ row }">
            <strong>{{ row.name }}</strong>
            <el-tag v-if="row.id === settings.default_provider" class="default-tag" size="small">默认 AI</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="model" label="默认模型" min-width="155" show-overflow-tooltip />
        <el-table-column label="密钥状态" width="104">
          <template #default="{ row }">
            <el-tag :type="row.configured ? 'success' : 'info'">{{ row.configured ? "已配置" : "未配置" }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="专属提示词" min-width="130" show-overflow-tooltip>
          <template #default="{ row }">{{ promptStatus(row) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="158" fixed="right">
          <template #default="{ row }">
            <request-button link type="primary" :disabled="busy" @click="edit(row)">编辑</request-button>
            <request-button v-if="row.id !== settings.default_provider" link type="primary"
              :disabled="busy || !row.configured" @click="setDefault(row)">设为默认</request-button>
          </template>
        </el-table-column>
      </el-table>
    </template>
    <AiProviderEditor v-if="editing" :row="editing" :settings="settings" :busy="busy"
      :save="submit" @close="editing = null" />
  </el-card>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from "vue"
import { Plus } from "@element-plus/icons-vue"
import { useRequestEmit } from "./requestActions.mjs"
import { searchRows } from "./search.mjs"
import { promptFields, providerError, providerProfiles } from "./aiProviders.mjs"
import AiProviderEditor from "./AiProviderEditor.vue"

const props = defineProps({
  requestActions: { type: Object, default: () => ({}) },
  settings: { type: Object, required: true },
  loading: Boolean,
  saving: Boolean,
  mobile: Boolean,
})
const rawEmit = defineEmits(["submit"])
const emit = useRequestEmit(rawEmit, props)

const media = window.matchMedia("(max-width: 1040px)")
const narrow = ref(media.matches)
const compact = computed(() => props.mobile || narrow.value)
const updateWidth = () => { narrow.value = media.matches }
onMounted(() => media.addEventListener("change", updateWidth))
onUnmounted(() => media.removeEventListener("change", updateWidth))

const keyword = ref("")
const error = ref("")
const editing = ref(null)
const pending = ref(false)
const forbidden = ref(false)
watch(() => props.settings, () => { forbidden.value = false })
const busy = computed(() => props.loading || props.saving || pending.value)
const rows = computed(() => providerProfiles(props.settings))
const emptyText = "没有匹配的供应商，请调整或清空搜索。"
const filtered = computed(() => searchRows(rows.value, keyword.value, ["name", "model", "kind"], row => [
  row.configured ? "已配置" : "未配置", row.id === props.settings.default_provider ? "默认 AI" : "",
]))

function promptStatus(row) {
  return promptFields.filter(field => row[field.value]).map(field => field.label).join("、") || "使用默认写法"
}

function edit(row = {}) {
  error.value = ""
  editing.value = row
}

async function submit(payload) {
  if (busy.value || forbidden.value) return false
  pending.value = true
  error.value = ""
  try {
    const saved = await emit("submit", payload)
    if (saved && (payload.profile || payload.remove_provider)) keyword.value = ""
    return saved
  } catch (err) {
    if (err?.response?.status === 403) {
      forbidden.value = true
      editing.value = null
      return false
    }
    throw err
  } finally {
    pending.value = false
  }
}

async function setDefault(row) {
  try {
    await submit({ default_provider: row.id })
  } catch (err) {
    error.value = providerError(err)
  }
}
</script>

<style scoped>
.provider-card { min-width: 0; overflow-wrap: anywhere; }
.panel-header, .identity, .actions { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.panel-header { justify-content: space-between; }
p { margin: 6px 0 0; color: var(--el-text-color-secondary); font-size: 13px; line-height: 1.6; }
.default-tag { margin-left: 8px; vertical-align: middle; }
.el-alert { margin-bottom: 12px; }
.compact { --el-card-padding: 14px; }
.compact .el-button { min-height: 40px; margin-left: 0; }
.compact :deep(.table-search .el-input__wrapper) { min-height: 40px; }
article { padding: 12px 0; border-top: 1px solid var(--el-border-color-lighter); }
article:last-of-type { padding-bottom: 0; }
.actions { margin-top: 8px; }
</style>
