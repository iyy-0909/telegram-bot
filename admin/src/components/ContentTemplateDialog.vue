<template>
  <el-dialog
    :model-value="visible"
    @update:model-value="emit('update:visible', $event)"
    :title="localForm.type === 'link' ? (isEdit ? '编辑链接配置' : '新增链接配置') : (isEdit ? '编辑内容规则模板' : '添加内容规则模板')"
    :width="localForm.type === 'link' ? 'min(560px, calc(100vw - 24px))' : 'min(780px, calc(100vw - 24px))'"
  >
    <el-form label-width="110px" :label-position="localForm.type === 'link' ? 'top' : 'right'">
      <el-form-item label="规则类型">
        <el-select v-model="localForm.type">
          <el-option
            v-for="option in ruleTypeOptions"
            :key="option.value"
            :label="option.value === 'link' ? '链接配置' : `${option.label} ${option.value}`"
            :value="option.value"
          />
        </el-select>
      </el-form-item>

      <el-form-item label="规则名称" required :error="nameError">
        <el-input
          v-model="localForm.name"
          :placeholder="localForm.type === 'link' ? '例如：天津频道链接' : '例如：A规则 / 上海 footer / 通用过滤词'"
          @input="nameError = ''"
        />
      </el-form-item>

      <el-form-item label="启用">
        <el-switch v-model="localForm.enabled" />
      </el-form-item>

      <el-divider content-position="left">{{ contentTitle }}</el-divider>

      <PostLinkOptions v-if="localForm.type === 'link'" v-model="unmatchedAction" />

      <div v-else-if="localForm.type === 'contact'" class="contact-rule-config">
        <div class="contact-rule-switches">
          <el-checkbox v-model="contactConfig.remove_phone">删除手机号</el-checkbox>
          <el-checkbox v-model="contactConfig.remove_links">删除链接</el-checkbox>
          <el-checkbox v-model="contactConfig.remove_usernames">删除 @用户名</el-checkbox>
          <el-checkbox v-model="contactConfig.remove_keywords">删除命中关键词的整行</el-checkbox>
        </div>
        <el-form-item label="关键词">
          <el-input
            v-model="contactKeywordText"
            type="textarea"
            :rows="6"
            placeholder="一行一个关键词，例如：微信、vx、电话、客服"
          />
        </el-form-item>
        <el-form-item label="自定义正则">
          <el-input
            v-model="contactRegexText"
            type="textarea"
            :rows="4"
            placeholder="一行一个正则，留空即可。高级用户使用"
          />
        </el-form-item>
      </div>
      <div v-else class="content-list">
        <div
          v-for="(item, index) in localForm.items"
          :key="item.local_key"
          class="content-item"
        >
          <div class="content-item-head">
            <span>{{ localForm.type === "filter" ? "关键词组" : "内容" }} {{ index + 1 }}</span>
            <div class="content-actions">
              <el-switch v-model="item.enabled" active-text="启用" />
              <el-input-number
                v-model="item.weight"
                :min="1"
                :step="1"
                controls-position="right"
                class="weight-input"
              />
              <request-button type="danger" text @click="removeItem(index)">
                删除
              </request-button>
            </div>
          </div>

          <TelegramEditor v-if="showRichToolbar" v-model="item.content" target="template"
            :rows="4" :aria-label="'内容 ' + (index + 1)" :placeholder="contentPlaceholder" />
          <el-input v-else v-model="item.content" type="textarea" :rows="5" :placeholder="contentPlaceholder" />
        </div>
      </div>

      <request-button v-if="!['link', 'contact'].includes(localForm.type)" class="add-content-button" @click="addItem">
        添加一条{{ localForm.type === "filter" ? "关键词组" : "内容" }}
      </request-button>
    </el-form>

    <template #footer>
      <request-button @click="emit('update:visible', false)">取消</request-button>
      <request-button type="primary" @click="submit">保存规则</request-button>
    </template>
  </el-dialog>
</template>

<script setup>
import TelegramEditor from "../../../frontend-shared/TelegramEditor.vue"
import PostLinkOptions from '../../../frontend-shared/PostLinkOptions.vue'
import { linkFallback, postLinkConfig } from '../../../frontend-shared/linkRules.mjs'
import { useRequestEmit } from '../../../frontend-shared/requestActions.mjs'

import { computed, reactive, ref, watch } from "vue"
import { CONTENT_RULE_TYPE_META } from "../config/contentRuleSections"

const props = defineProps({
  requestActions: { type: Object, default: () => ({}) },
  visible: Boolean,
  form: Object,
  isEdit: Boolean,
})

const rawEmit = defineEmits(["update:visible", "submit"])
const emit = useRequestEmit(rawEmit, props)
const ruleTypeOptions = Object.entries(CONTENT_RULE_TYPE_META).map(([value, meta]) => ({ value, label: meta.label }))

let localKeySeed = 1


const localForm = reactive({
  id: null,
  name: "",
  type: "footer",
  enabled: true,
  items: [],
})

const unmatchedAction = ref("keep")
const nameError = ref("")

const DEFAULT_CONTACT_CONFIG = {
  remove_phone: true,
  remove_links: true,
  remove_usernames: true,
  remove_keywords: true,
  keywords: [
    "微信",
    "微信号",
    "微",
    "vx",
    "v信",
    "wechat",
    "we chat",
    "wx",
    "电话",
    "手机",
    "联系",
    "联系方式",
    "客服",
    "tg",
    "telegram",
    "纸飞机",
    "飞机",
  ],
  custom_regex: [],
}

const contactConfig = reactive({ ...DEFAULT_CONTACT_CONFIG })
const contactKeywordText = ref(DEFAULT_CONTACT_CONFIG.keywords.join("\n"))
const contactRegexText = ref("")

const contentTitle = computed(() => {
  if (localForm.type === "filter") return "过滤关键词"
  if (localForm.type === "link") return "链接处理配置"
  if (localForm.type === "contact") return "联系方式删除配置"
  return "规则内容"
})

const contentPlaceholder = computed(() => (
  localForm.type === "filter"
    ? "每行填写一个过滤关键词。任务选择该规则后，命中任意关键词都会跳过整条内容。"
    : "填写这条模板内容，可以使用上方富文本按钮插入 Telegram HTML 标签。"
))

const showRichToolbar = computed(() => !["filter", "link", "contact"].includes(localForm.type))

watch(
  () => props.form,
  (val) => {
    if (!val) return

    Object.assign(localForm, {
      id: val.id || null,
      name: val.name || "",
      type: val.type || "footer",
      enabled: val.enabled ?? true,
      items: normalizeItems(val.items || []),
    })

    if (!localForm.items.length) {
      addItem()
    }

    nameError.value = ""
    unmatchedAction.value = linkFallback(localForm.items[0]?.content || val.content)
    Object.assign(contactConfig, parseContactConfig(localForm.items[0]?.content))
    contactKeywordText.value = (contactConfig.keywords || []).join("\n")
    contactRegexText.value = (contactConfig.custom_regex || []).join("\n")
  },
  { immediate: true, deep: true },
)

function addItem() {
  localForm.items.push({
    id: null,
    local_key: localKeySeed++,
    content: "",
    enabled: true,
    weight: 1,
  })
}

function removeItem(index) {
  localForm.items.splice(index, 1)

  if (!localForm.items.length) {
    addItem()
  }
}

function submit() {
  if (!localForm.name?.trim()) {
    nameError.value = "请填写规则名称"
    return
  }
  const items = ["link", "contact"].includes(localForm.type)
    ? [{
        id: normalizeTemplateId(localForm.items[0]?.id),
        name: localForm.type === "contact" ? "联系方式删除配置" : "链接配置",
        content: JSON.stringify(
          localForm.type === "contact"
            ? normalizeContactConfig(contactConfig)
            : postLinkConfig(unmatchedAction.value),
          null,
          2,
        ),
        enabled: true,
        weight: 1,
      }]
    : localForm.items.map((item, index) => ({
        id: normalizeTemplateId(item.id),
        name: `${localForm.type === "filter" ? "关键词组" : "内容"} ${index + 1}`,
        content: item.content || "",
        enabled: item.enabled ?? true,
        weight: toPositiveNumber(item.weight, 1),
      }))

  return emit("submit", {
    id: localForm.id,
    name: (localForm.name || "").trim(),
    type: localForm.type,
    enabled: localForm.enabled,
    items,
  })
}

function parseContactConfig(value) {
  try {
    const parsed = JSON.parse(value || "{}")
    return {
      ...DEFAULT_CONTACT_CONFIG,
      ...parsed,
      keywords: splitLines(parsed.keywords),
      custom_regex: splitLines(parsed.custom_regex),
    }
  } catch {
    return { ...DEFAULT_CONTACT_CONFIG }
  }
}

function normalizeContactConfig(value) {
  return {
    ...DEFAULT_CONTACT_CONFIG,
    remove_phone: Boolean(value?.remove_phone ?? true),
    remove_links: Boolean(value?.remove_links ?? true),
    remove_usernames: Boolean(value?.remove_usernames ?? true),
    remove_keywords: Boolean(value?.remove_keywords ?? true),
    keywords: splitLines(contactKeywordText.value || value?.keywords),
    custom_regex: splitLines(contactRegexText.value || value?.custom_regex),
  }
}

function splitLines(value) {
  if (Array.isArray(value)) {
    return value.map((item) => String(item || "").trim()).filter(Boolean)
  }

  return String(value || "")
    .split(/\r?\n/)
    .map((item) => item.trim())
    .filter(Boolean)
}

function normalizeItems(items) {
  return (items || []).map((item) => ({
    id: normalizeTemplateId(item.id),
    local_key: localKeySeed++,
    content: item.content || "",
    enabled: item.enabled ?? true,
    weight: toPositiveNumber(item.weight, 1),
  }))
}

function normalizeTemplateId(value) {
  if (value === null || value === undefined || value === "") {
    return null
  }

  const numberValue = Number(value)
  return Number.isInteger(numberValue) && numberValue > 0 ? numberValue : null
}

function toPositiveNumber(value, fallback) {
  const numberValue = Number(value)

  if (!Number.isFinite(numberValue) || numberValue < 1) {
    return fallback
  }

  return Math.floor(numberValue)
}
</script>

<style scoped>
.content-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.content-item {
  border: 1px solid #e4e7ed;
  border-radius: 8px;
  padding: 12px;
  background: #fafafa;
}

.content-item-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  margin-bottom: 8px;
  font-size: 13px;
  font-weight: 600;
  color: #303133;
}

.content-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.content-actions {
  flex-wrap: wrap;
  justify-content: flex-end;
}

.weight-input {
  width: 96px;
}

.add-content-button {
  margin-top: 12px;
}

.contact-rule-config {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.contact-rule-switches {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 16px;
  padding: 12px;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  background: #f9fafb;
}

@media (max-width: 820px) {
  .content-item-head {
    flex-wrap: wrap;
  }

}
</style>
