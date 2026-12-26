<template>
  <div class="scheduled-video" role="group" aria-label="视频附件">
    <input ref="picker" type="file" accept=".mp4,video/mp4" hidden :disabled="disabled" @change="choose" />
    <div v-if="current" class="filename">{{ current.name }} · {{ size }}</div>
    <div class="video-actions">
      <request-button :icon="VideoCamera" :disabled="disabled" @click="picker.click()">
        {{ current ? "更换视频" : "选择视频" }}
      </request-button>
      <template v-if="file">
        <request-button link :disabled="disabled" @click="file = null">
          {{ task?.video ? "取消替换" : "取消选择" }}
        </request-button>
      </template>
      <template v-else-if="removed">
        <request-button link type="primary" :disabled="disabled" @click="removed = false">撤销移除</request-button>
      </template>
      <template v-else-if="current">
        <request-button link type="primary" :disabled="disabled" :loading="loading" @click="togglePreview">
          {{ preview ? "收起视频" : "预览视频" }}
        </request-button>
        <request-button link type="danger" :disabled="disabled" @click="removed = true">移除视频</request-button>
      </template>
      <span v-else class="hint">可选，单个 MP4，最大 50 MB</span>
    </div>
    <p v-if="fileError" class="problem" role="alert">{{ fileError }}</p>
    <p v-else-if="file" class="hint">保存时上传{{ task?.video ? "并替换原视频" : "" }}。</p>
    <p v-else-if="removed" class="hint" role="status">保存后将移除原视频，仅发送文字和按钮。</p>
    <video v-if="preview" :key="preview" :src="preview" controls playsinline preload="metadata"
      aria-label="视频预览" @error="previewError = '当前浏览器无法播放此视频，请检查文件或更换编码格式。'" />
    <p v-if="previewError" class="problem" role="alert">{{ previewError }}</p>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from "vue"
import { VideoCamera } from "@element-plus/icons-vue"
import { scheduleError, videoFileError } from "./scheduledTasks.mjs"

const props = defineProps({ api: { type: Object, required: true }, task: Object, disabled: Boolean })
const file = defineModel("file")
const removed = defineModel("removed", { type: Boolean })
const current = computed(() => file.value || (!removed.value && props.task?.video))
const size = computed(() => current.value.size < 1024 ** 2
  ? Math.ceil(current.value.size / 1024) + " KB"
  : (current.value.size / 1024 ** 2).toFixed(1) + " MB")
const picker = ref()
const fileError = computed(() => videoFileError(file.value))
const preview = ref("")
const previewError = ref("")
const loading = ref(false)
let request

function choose(event) {
  const next = event.target.files[0]
  event.target.value = ""
  if (!next || props.disabled) return
  removed.value = false
  file.value = next
}

function release() {
  request?.abort()
  request = null
  loading.value = false
  if (preview.value) URL.revokeObjectURL(preview.value)
  preview.value = ""
  previewError.value = ""
}

watch([file, removed, () => props.task], () => {
  release()
  if (file.value && !fileError.value) preview.value = URL.createObjectURL(file.value)
}, { immediate: true })
onBeforeUnmount(release)

async function togglePreview() {
  if (preview.value) return release()
  const controller = new AbortController()
  request = controller
  loading.value = true
  previewError.value = ""
  try {
    const { data } = await props.api.previewVideo(props.task.id, controller.signal)
    if (controller.signal.aborted) return
    if (!data?.size || data.type !== "video/mp4") {
      previewError.value = "视频不可用，请检查附件或更换视频。"
      return
    }
    preview.value = URL.createObjectURL(data)
  } catch (error) {
    let body = error.response?.data
    if (body instanceof Blob) {
      try { body = JSON.parse(await body.text()) } catch { body = null }
    }
    if (controller.signal.aborted) return
    previewError.value = typeof body?.detail === "string" ? body.detail : scheduleError(error, true)
  } finally {
    if (request === controller) {
      request = null
      loading.value = false
    }
  }
}
</script>

<style scoped>
.scheduled-video { width: 100%; min-width: 0; line-height: 1.5; }
.filename { margin-bottom: 6px; overflow-wrap: anywhere; }
.video-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; }
.video-actions .el-button { margin: 0; }
.hint, .problem { font-size: var(--el-font-size-small); color: var(--el-text-color-regular); }
p { margin: 6px 0 0; }
.problem { color: var(--el-color-danger-dark-2); }
video { display: block; margin-top: 8px; width: 100%; max-height: 26dvh; background: var(--el-fill-color-light); }
@media (max-width: 768px) {
  .video-actions .el-button { min-height: 40px; }
}
</style>
