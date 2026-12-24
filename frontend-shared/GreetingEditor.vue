<template>
  <div class="greetings">
    <div class="greeting-title">
      <span>首次私聊时按顺序发送一次</span>
      <span>{{ items.length }} / {{ MAX_GREETINGS }} 条</span>
    </div>
    <section v-for="(item, i) in items" :key="rowKey(item)" class="greeting-row">
      <div class="row-heading">
        <strong>消息 {{ i + 1 }}</strong>
        <div class="tools">
          <el-tooltip :content="item.media ? '更换附件' : '添加附件'" placement="top">
            <request-button :icon="Paperclip" :loading="item.uploading" :disabled="locked || !accountId"
                       :aria-label="item.media ? '更换附件' : '添加附件'" @click="pick(item)">
              {{ item.uploading ? "上传中" : item.media ? "更换" : "附件" }}
            </request-button>
          </el-tooltip>
          <request-button :icon="ArrowUp" title="上移" aria-label="上移" :disabled="locked || !i" @click="move(i, -1)" />
          <request-button :icon="ArrowDown" title="下移" aria-label="下移" :disabled="locked || i === items.length - 1" @click="move(i, 1)" />
          <request-button :icon="Delete" title="删除消息" aria-label="删除消息" type="danger" plain
                     :disabled="locked || items.length === 1" @click="remove(item, i)" />
        </div>
      </div>
      <div v-if="item.media" class="attached">
        <el-icon><Document /></el-icon>
        <span>{{ item.media.name }}</span>
        <request-button text :icon="Close" aria-label="移除附件" title="移除附件" :disabled="locked" @click="remove(item, i, true)" />
      </div>
      <TelegramEditor v-model="item.text" target="account" :disabled="saving" :rows="2"
                :aria-label="'消息 ' + (i + 1) + ' 文字'" maxlength="4096"
                :show-word-limit="!item.media" @blur="item.touched = true"
                :placeholder="item.media ? '附件说明（选填，最多 1024 个字符）' : '填写问候文字，例如：您好，很高兴为您服务！'" />
      <div v-if="!item.uploading && (item.error || item.touched || showErrors) && greetingError(item)" role="alert" class="item-error">
        {{ greetingError(item) }}
        <request-button v-if="item.error" link type="primary" @click="item.error = ''">取消本次上传</request-button>
      </div>
    </section>
    <div class="greeting-footer">
      <request-button type="primary" plain :icon="Plus" :disabled="locked || items.length >= MAX_GREETINGS"
                 @click="items.push({ text: '', media: null })">添加消息</request-button>
      <span>{{ accountId ? "图片、视频、音频或文件，每条 1 个，最大 50 MB" : "添加账号后可上传附件" }}</span>
    </div>
    <input ref="picker" type="file" hidden @change="uploadFile" />
  </div>
</template>

<script setup>
import TelegramEditor from "./TelegramEditor.vue"
import { computed, ref } from "vue"
import { ElMessageBox } from "element-plus"
import { ArrowDown, ArrowUp, Close, Delete, Document, Paperclip, Plus } from "@element-plus/icons-vue"
import { MAX_GREETINGS, greetingError } from "./greetings.mjs"

const props = defineProps({
  items: { type: Array, required: true },
  accountId: Number,
  upload: { type: Function, required: true },
  saving: Boolean,
  showErrors: Boolean,
})
const locked = computed(() => props.saving || props.items.some(item => item.uploading))
const picker = ref(null)
let selected = null
let nextKey = 0
const keys = new WeakMap()
function rowKey(item) {
  if (!keys.has(item)) keys.set(item, ++nextKey)
  return keys.get(item)
}

function move(index, step) {
  const [item] = props.items.splice(index, 1)
  props.items.splice(index + step, 0, item)
}

async function remove(item, index, attachment = false) {
  try {
    await ElMessageBox.confirm(
      attachment ? `移除消息 ${index + 1} 的附件？` : `删除第 ${index + 1} 条问候消息？`,
      "确认修改", { type: "warning", confirmButtonText: "确定", cancelButtonText: "取消" },
    )
  } catch { return }
  if (props.items[index] !== item || locked.value) return
  if (attachment) Object.assign(item, { media: null, error: "" })
  else props.items.splice(index, 1)
}

function pick(item) {
  selected = item
  picker.value.click()
}

async function uploadFile(event) {
  const item = selected
  const file = event.target.files[0]
  event.target.value = ""
  if (!file || !props.items.includes(item) || locked.value) return
  if (!file.size || file.size > 50 * 1024 * 1024) {
    item.error = "请选择非空且不超过 50 MB 的文件"
    return
  }
  item.uploading = true
  item.error = ""
  try {
    const { data } = await props.upload(props.accountId, file)
    if (!data?.ref) throw new Error("文件上传未完成")
    item.media = data
    item.touched = true
  } catch (error) {
    const detail = error.response?.data?.detail
    item.error = error.response?.status === 403 ? "没有上传权限" :
      typeof detail === "string" ? detail : "附件上传失败，请重新选择文件"
  } finally {
    item.uploading = false
  }
}
</script>

<style scoped>
.greetings { width: 100%; min-width: 0; line-height: 1.5; color: var(--el-text-color-regular); }
.greeting-title, .row-heading, .tools, .attached, .greeting-footer { display: flex; align-items: center; gap: 8px; }
.greeting-title, .row-heading { justify-content: space-between; font-size: 14px; }
.greeting-title { font-size: 13px; }
.greeting-row { padding: 12px 0; border-bottom: 1px solid var(--el-border-color-lighter); }
.row-heading, .attached { margin-bottom: 8px; }
.tools { gap: 6px; }
.tools .el-button { margin: 0; padding: 0 8px; min-width: 32px; }
.attached { background: var(--el-fill-color-light); border-radius: 4px; padding-left: 10px; font-size: 13px; }
.attached span { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.item-error { color: var(--el-color-danger); font-size: 13px; margin-top: 4px; }
.greeting-footer { margin-top: 12px; flex-wrap: wrap; font-size: 12px; }
@media (max-width: 600px) {
  .tools { gap: 4px; }
  .tools .el-button, .attached .el-button, .greeting-footer .el-button { min-width: 40px; height: 40px; }
  .row-heading { flex-wrap: wrap; }
}
</style>
