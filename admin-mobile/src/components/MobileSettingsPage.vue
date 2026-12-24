<template>
  <div class="mobile-settings">
    <el-tabs v-if="showSystem && showAi" v-model="panel" stretch class="settings-tabs">
      <el-tab-pane label="发送设置" name="send" />
      <el-tab-pane label="AI 改写" name="ai" />
      <el-tab-pane label="内容规则" name="rules" />
    </el-tabs>
    <section v-if="showSystem" v-show="!showAi || panel === 'send'" class="settings-section">
      <div class="section-head">
        <div>
          <h2>发送设置</h2>
          <p>控制所有任务共享的 Bot API 发送节奏</p>
        </div>
      </div>
      <el-form label-position="top">
        <el-form-item label="全局发送间隔秒">
          <el-input-number v-model="sendForm.global_send_delay" :min="0" controls-position="right" />
        </el-form-item>
        <el-form-item label="发送异常重试次数">
          <el-input-number v-model="sendForm.send_retry_count" :min="0" controls-position="right" />
        </el-form-item>
        <el-form-item label="重试等待秒">
          <el-input-number v-model="sendForm.send_retry_delay" :min="0" controls-position="right" />
        </el-form-item>
        <request-button type="primary" class="full-button" :loading="saving" @click="emit('save-settings', { ...sendForm })">保存发送设置</request-button>
      </el-form>
    </section>

    <MobileAiSettings v-if="showAi && aiOpened" v-show="!showSystem || panel === 'ai'"
      :settings="aiSettings" :saving="saving"
      :request-actions="{ submit: payload => emit('save-ai-settings', payload) }"
    />

    <el-collapse v-if="showSystem" v-show="!showAi || panel === 'rules'" v-model="openSections" class="settings-collapse">
      <el-collapse-item
        v-for="section in visibleSections"
        :key="section.key"
        :name="section.key"
      >
        <template #title>
          <div class="collapse-title">
            <strong>{{ section.title }}</strong>
            <span>{{ section.subtitle }}</span>
          </div>
        </template>

        <el-tabs v-if="section.types.length > 1" v-model="activeTypes[section.key]" stretch>
          <el-tab-pane
            v-for="type in section.types"
            :key="type"
            :label="typeLabel(type)"
            :name="type"
          />
        </el-tabs>

        <div class="section-actions">
          <span>共 {{ rulesFor(section).length }} 条</span>
          <request-button
            circle
            type="primary"
            :icon="Plus"
            aria-label="新增配置"
            title="新增配置"
            @click="emit('create-template', activeType(section))"
          />
        </div>

        <TableSearch v-model="keywords[section.key]" :label="`搜索${section.title}`" placeholder="搜索名称 / 内容 / ID / 状态" :count="rulesFor(section).length" />
        <div v-if="rulesFor(section).length" class="rule-list">
          <article v-for="rule in rulesFor(section)" :key="rule.id" class="rule-item">
            <div class="rule-head">
              <div>
                <strong>{{ rule.name || `${typeLabel(rule.type)}配置` }}</strong>
                <span>{{ ruleSummary(rule) }}</span>
              </div>
              <request-switch :model-value="rule.enabled" @change="emit('toggle-template', rule)" />
            </div>
            <div class="icon-actions">
              <request-button circle plain :icon="Edit" aria-label="编辑配置" title="编辑配置" @click="emit('edit-template', rule)" />
              <request-button circle plain type="danger" :icon="Delete" aria-label="删除配置" title="删除配置" @click="emit('delete-template', rule)" />
            </div>
          </article>
        </div>
        <el-empty v-else :image-size="56" :description="keywords[section.key]?.trim() ? '没有匹配的配置，请调整或清空搜索。' : `暂无${typeLabel(activeType(section))}配置`" />
      </el-collapse-item>
    </el-collapse>
  </div>
</template>

<script setup>
import { linkSummary } from "../../../frontend-shared/linkRules.mjs"
import { useRequestEmit } from '../../../frontend-shared/requestActions.mjs'

import { computed, reactive, ref, watch } from "vue"
import MobileAiSettings from "./MobileAiSettings.vue"
import { Delete, Edit, Plus } from "@element-plus/icons-vue"
import { searchRows } from "../utils/search"

const props = defineProps({
  initialPanel: { type: String, default: "send" },
  requestActions: { type: Object, default: () => ({}) },
  settings: { type: Object, required: true },
  aiSettings: { type: Object, default: () => ({ providers: {} }) },
  templates: { type: Array, default: () => [] },
  saving: { type: Boolean, default: false },
  showSystem: { type: Boolean, default: true },
  showAi: { type: Boolean, default: true },
})

const rawEmit = defineEmits(["save-settings", "save-ai-settings", "create-template", "edit-template", "delete-template", "toggle-template"])
const emit = useRequestEmit(rawEmit, props)

const sectionRegistry = [
  { key: "contact", title: "联系方式配置", subtitle: "手机号、链接、用户名和关键词删除", types: ["contact"] },
  { key: "filter", title: "关键词过滤配置", subtitle: "任务可选择的通用过滤关键词", types: ["filter"] },
  { key: "content", title: "内容模板", subtitle: "头部、正文和底部内容", types: ["head", "body", "footer"] },
  { key: "link", title: "链接配置", subtitle: "将源频道帖子链接替换为对应的目标帖链接", types: ["link"] },
]

const sendForm = reactive({
  global_send_delay: 3,
  send_retry_count: 2,
  send_retry_delay: 5,
})
const panel = ref(props.initialPanel)
const aiOpened = ref(false)
watch(() => props.showAi && (!props.showSystem || panel.value === "ai"), active => {
  if (active) aiOpened.value = true
}, { immediate: true })
const openSections = ref(["contact"])
const keywords = reactive({})
const activeTypes = reactive(Object.fromEntries(sectionRegistry.map((section) => [section.key, section.types[0]])))

watch(
  () => props.settings,
  (settings) => {
    sendForm.global_send_delay = nonNegative(settings?.global_send_delay, 3)
    sendForm.send_retry_count = nonNegative(settings?.send_retry_count, 2)
    sendForm.send_retry_delay = nonNegative(settings?.send_retry_delay, 5)
  },
  { immediate: true, deep: true },
)

const visibleSections = computed(() => {
  const known = new Set(sectionRegistry.flatMap((section) => section.types))
  const otherTypes = Array.from(new Set(props.templates.map((rule) => rule.type).filter((type) => type && !known.has(type))))
  return otherTypes.length
    ? [...sectionRegistry, { key: "other", title: "其他配置", subtitle: "尚未归类的新配置", types: otherTypes }]
    : sectionRegistry
})

function activeType(section) {
  if (!activeTypes[section.key]) activeTypes[section.key] = section.types[0] || ""
  return activeTypes[section.key]
}

function rulesFor(section) {
  const type = activeType(section)
  return searchRows(props.templates.filter((rule) => rule.type === type), keywords[section.key], "templates", rule => [ruleSummary(rule)])
}

function typeLabel(type) {
  return ({ head: "头部", body: "正文", footer: "底部", filter: "过滤", link: "链接", contact: "联系方式" })[type] || type || "其他"
}

function ruleSummary(rule) {
  const contents = (rule.items || []).map((item) => String(item.content || "").trim()).filter(Boolean)
  if (!contents.length) return "暂无内容"
  if (rule.type === "contact") {
    const config = parseJson(contents[0])
    const count = Array.isArray(config.keywords) ? config.keywords.length : 0
    return `已配置 ${count} 个关键词`
  }
  if (rule.type === "link") {
    return linkSummary(contents[0])
  }
  if (rule.type === "filter") {
    const count = contents.flatMap((content) => content.split(/\r?\n/).filter((item) => item.trim())).length
    return `${count} 个过滤关键词`
  }
  return `${contents.length} 条内容`
}

function parseJson(value) {
  try {
    const parsed = JSON.parse(value || "{}")
    return parsed && typeof parsed === "object" ? parsed : {}
  } catch {
    return {}
  }
}

function nonNegative(value, fallback) {
  const number = Number(value)
  return Number.isFinite(number) && number >= 0 ? Math.floor(number) : fallback
}
</script>

<style scoped>
.mobile-settings { display: flex; flex-direction: column; gap: 12px; padding-bottom: 12px; }
.settings-section { padding: 14px; border: 1px solid var(--el-border-color-light); border-radius: 8px; background: var(--el-bg-color); }
.section-head h2 { margin: 0; font-size: 16px; }
.section-head p { margin: 4px 0 14px; color: var(--el-text-color-secondary); font-size: 12px; }
.full-button, :deep(.el-input-number) { width: 100%; }
.settings-tabs :deep(.el-tabs__header) { margin: 0; }
.settings-tabs :deep(.el-tabs__item) { padding-inline: 8px; min-height: 44px; }
.settings-collapse { border: 1px solid var(--el-border-color-light); border-radius: 8px; background: var(--el-bg-color); overflow: hidden; }
.settings-collapse :deep(.el-collapse-item__header) { min-height: 58px; height: auto; padding: 8px 14px; line-height: 1.35; }
.settings-collapse :deep(.el-collapse-item__content) { padding: 0 12px 14px; }
.collapse-title { display: flex; flex-direction: column; min-width: 0; }
.collapse-title span { margin-top: 3px; color: var(--el-text-color-secondary); font-size: 11px; }
.section-actions { display: flex; align-items: center; justify-content: space-between; margin: 8px 0; color: var(--el-text-color-secondary); font-size: 12px; }
.rule-list { display: flex; flex-direction: column; gap: 8px; }
.rule-item { padding: 10px; border: 1px solid var(--el-border-color-lighter); border-radius: 6px; }
.rule-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 10px; }
.rule-head > div { min-width: 0; }
.rule-head strong, .rule-head span { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.rule-head span { margin-top: 4px; color: var(--el-text-color-secondary); font-size: 12px; }
.icon-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 10px; padding-top: 10px; border-top: 1px solid var(--el-border-color-extra-light); }
.icon-actions .el-button { margin-left: 0; }
</style>
