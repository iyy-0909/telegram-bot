<template>
  <div class="watermark-editor">
    <div class="wm-toggle">
      <span>视频去水印</span>
      <el-switch :model-value="cfg.enabled" aria-label="视频去水印" :disabled="busy" @change="update({ enabled: $event })" />
    </div>
    <div v-if="cfg.enabled" class="wm-body">
      <div class="wm-options">
        <el-radio-group :model-value="cfg.mode" aria-label="水印定位" :disabled="busy" @change="update({ mode: $event })">
          <el-radio-button value="auto">自动识别</el-radio-button>
          <el-radio-button value="manual">手动框选</el-radio-button>
        </el-radio-group>
        <p v-if="transparent">{{ auto ? "从视频中查找位置固定的半透明文字。识别不准时请手动框选。" : "紧贴水印框住整行文字。只修复重复出现的笔画，保留框内其他细节。" }}</p>
        <p v-else-if="textMode">{{ auto ? "在全片抽帧查找重复文字，默认避开底部居中的字幕。" : "拖动框选文字可能出现的范围，最多 5 处。只在框内查找和修复笔画。" }}</p>
        <p v-else-if="auto">逐个视频抽帧识别四角的固定水印。未识别时保留原片，移动水印可能漏掉。</p>
        <p v-else>在画面上拖动框选，最多 5 处。选区可移动，按比例应用到任务中每个视频的全程。</p>
        <label>处理方式</label>
        <el-select :model-value="cfg.method" aria-label="处理方式" :disabled="busy" @change="update({ method: $event })">
          <el-option v-for="(name, key) in methods" :key="key" :label="name" :value="key" />
        </el-select>
        <template v-if="textMode">
          <label>指定水印文字（选填）</label>
          <el-input type="textarea" :model-value="cfg.target_text" aria-label="指定水印文字"
            :autosize="{ minRows: 2, maxRows: 4 }" maxlength="256" :disabled="busy"
            placeholder="每行一个关键词，最多 8 行" @input="update({ target_text: $event })" />
          <p>填写后只处理含关键词的整行文字，包括字幕。忽略空格和大小写。未匹配时保留原片。</p>
          <p v-if="transparent">适合位置不变的半透明文字。请用视频预览，检查人物经过和镜头切换处。</p>
          <p v-else-if="fixedText">请框住整行固定水印。匹配后会还原半透明笔画下的背景，再用相邻帧修补残影。</p>
          <p v-else>固定文字会按透明度还原背景，再用相邻帧修补残影。</p>
        </template>
        <p v-if="cfg.method === 'crop'">从最近的边缘裁去整条画面，视频尺寸会改变。</p>
        <p v-if="cfg.method === 'repair'">用周围画面填补选区，复杂背景可能留下痕迹。</p>
        <p v-if="cfg.method === 'blur'">模糊选区内的画面，保留原尺寸。</p>
        <template v-if="cfg.method === 'replace'">
          <el-input v-model="label" aria-label="覆盖文字" placeholder="输入覆盖文字" maxlength="24" :disabled="busy"
            @input="update({ replacement: $event.trim() ? textOverlay($event.trim()) : '' })" />
          <div class="wm-actions">
            <el-button :disabled="busy" @click="logoInput.click()">选择覆盖图</el-button>
            <input ref="logoInput" hidden type="file" accept="image/png,image/jpeg,image/webp" @change="loadLogo" />
            <img v-if="cfg.replacement" class="wm-logo" :src="cfg.replacement" alt="覆盖内容" />
          </div>
          <p>文字或图片将铺满每个选区，随任务保存。</p>
        </template>
        <label>处理失败时</label>
        <el-select :model-value="cfg.failure" aria-label="视频处理失败时" :disabled="busy" @change="update({ failure: $event })">
          <el-option label="仅跳过失败的视频" value="skip" />
          <el-option label="发送原片" value="original" />
        </el-select>
        <div class="wm-actions">
          <el-button link type="primary" :disabled="busy || !!issue" @click="exportTemplate">导出模板</el-button>
          <el-button link type="primary" :disabled="busy" @click="templateInput.click()">导入模板</el-button>
          <input ref="templateInput" type="file" hidden accept=".json,application/json" @change="loadTemplate" />
        </div>
      </div>
      <div class="wm-preview">
        <div class="wm-actions">
          <el-button v-if="sourceForm" :disabled="busy || !!sourceIssue" :loading="downloading"
            @click="downloadVideo">下载源视频</el-button>
          <el-button :disabled="busy" @click="referenceInput.click()">{{ reference ? "更换参考文件" : auto || transparent ? "选择参考视频" : "选择视频或截图" }}</el-button>
          <input ref="referenceInput" type="file" hidden :accept="auto || transparent ? 'video/*' : 'video/*,image/png,image/jpeg,image/webp'" @change="loadReference" />
          <el-button type="primary" :disabled="!reference || !!issue || ((auto || transparent) && !reference.duration)"
            :loading="busy && !downloading" @click="preview()">{{ reference?.duration ? "预览视频" : "预览效果" }}</el-button>
          <el-button v-if="reference?.duration" link type="primary" :disabled="busy || !!issue"
            @click="preview(true)">{{ auto && !transparent ? "全片抽帧" : "预览当前帧" }}</el-button>
        </div>
        <p v-if="sourceForm" role="status">
          <template v-if="downloading">
            {{ transfer || "服务器正在读取源视频…" }}
            <el-button link type="primary" @click="cancelDownload">取消下载</el-button>
          </template>
          <template v-else-if="reference?.downloadName">
            已加载源视频。{{ auto ? "切换到手动框选即可定位水印。" : "拖动画面框选水印。" }}
            <a :href="reference.url" :download="reference.downloadName">保存到本机</a>
          </template>
          <template v-else>{{ sourceIssue || sourceHint }}</template>
        </p>
        <p v-if="transparent && reference && !reference.duration" role="alert">请更换为视频，以便从多帧学习固定笔画。</p>
        <p>参考文件可不选。预览只发送缩小的画面，本系统不保存原文件。</p>
        <template v-if="reference?.duration">
          <div class="wm-seek">
            <input v-model.number="position" aria-label="参考视频进度" type="range" min="0"
              :max="Math.max(0, reference.duration - 0.05)" step="0.05" :disabled="busy" @input="reset" @change="seek" />
            {{ position.toFixed(1) }} 秒
          </div>
          <p>拖动选择片段，预览约 2 秒的无声视频。实际处理会对整段视频重新抽帧。</p>
        </template>
        <p v-if="auto && reference && !reference.duration">自动识别需要视频，请更换参考文件。</p>
        <div v-if="!auto || original" class="wm-pair" :class="{ compared: result?.image || result?.video }">
          <div>
            <div class="wm-stage" :class="{ drawable: !auto && !busy }" :style="stageStyle" aria-label="水印选区"
              @pointerdown="begin" @pointermove="move" @pointerup="finish" @pointercancel="drag = null"
              @lostpointercapture="drag = null">
              <img v-if="original" alt="参考画面" :src="clipFrames[frameIndex] || original" draggable="false" />
              <span v-else class="wm-grid-hint">拖动框选</span>
              <span v-for="(box, i) in boxes" :key="i" class="wm-box" :data-index="i" :style="boxStyle(box)">{{ boxes.length > 1 ? i + 1 : "" }}</span>
            </div>
            <p v-if="result?.image || result?.video">处理前</p>
          </div>
          <div v-if="result?.image || result?.video">
            <video v-if="result.video" class="wm-after" :src="result.video" aria-label="处理后视频"
              controls muted playsinline loop @play="syncFrame" @seeked="syncFrame"
              @error="warning = '视频预览无法播放，请更换浏览器后重试'" />
            <img v-else class="wm-after" :src="result.image" alt="处理后预览" />
            <p>{{ result.video ? "处理后 · 播放对比" : "处理后" }}</p>
          </div>
        </div>
        <template v-if="!auto">
          <div class="wm-actions">
            <el-button v-if="!reference" link type="primary" :disabled="busy" @click="ratio = 1 / ratio">切换横竖屏</el-button>
            <span>已选 {{ cfg.regions.length }}/5</span>
            <el-button v-for="(_, i) in cfg.regions" :key="i" link type="danger" :disabled="busy"
              @click="update({ regions: cfg.regions.filter((_, n) => i !== n) })">移除 {{ i + 1 }}</el-button>
          </div>
        </template>
        <p v-if="warning || issue" class="wm-warning" role="alert">{{ warning || issue }}</p>
        <p v-else-if="result?.message" role="status">{{ result.message }}</p>
        <el-button v-if="auto && result?.regions?.length" link type="primary" :disabled="busy"
          @click="update({ mode: 'manual', regions: result.regions })">转为手动调整</el-button>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, inject, onBeforeUnmount, ref, shallowRef, watch } from "vue"
import { defaults, fitFrames, methods, parseTemplate, rectangle, regionError, sourcePost, watermarkError } from "./videoWatermark.mjs"
import { openMedia, textOverlay } from "./watermarkReference.mjs"

import { validSource } from "./scheduledTasks.mjs"

const props = defineProps({ modelValue: Object, sourceForm: Object })
const fetchSource = inject("sourceVideo")
const sourceUrl = computed(() => sourcePost(props.sourceForm))
const account = computed(() => Number(props.sourceForm?.account_id) || null)
const single = computed(() => !!props.sourceForm && "source_url" in props.sourceForm)
const sourceHint = computed(() => {
  const origin = single.value ? "源帖子" : props.sourceForm?.start_message_url?.trim() ? "开始内容链接" : "结束内容链接"
  return "从" + origin + "下载视频用于框选，单个文件最大 2000 MB。"
})
const sourceIssue = computed(() => {
  if (!validSource(sourceUrl.value)) return single.value ? "填写源帖子链接后可下载视频。" : "填写开始或结束内容链接后可下载视频。"
  if (single.value && !account.value) return "选择采集账号后可下载视频。"
  return ""
})
const downloading = ref(false)
const transfer = ref("")
const emit = defineEmits(["update:modelValue"])
const api = inject("videoPreview")
const cfg = computed(() => ({ ...defaults, ...(props.modelValue ?? { method: "text" }) }))
const transparent = computed(() => cfg.value.method === "fixed")
const textMode = computed(() => transparent.value || cfg.value.method === "text")
const auto = computed(() => cfg.value.mode === "auto")
const fixedText = computed(() => transparent.value || (textMode.value && !auto.value && !!cfg.value.target_text?.trim()))
const issue = computed(() => watermarkError(cfg.value))
const templateInput = ref(), referenceInput = ref(), logoInput = ref()
const busy = ref(false), warning = ref(""), label = ref("")
const reference = shallowRef(null), original = ref(""), position = ref(0)
const ratio = ref(16 / 9), result = ref(null), drag = ref(null)
const stageStyle = computed(() => ({ aspectRatio: String(ratio.value), maxWidth: 340 * ratio.value + "px" }))
const clipFrames = shallowRef([]), frameIndex = ref(0)
let disposed = false, animation, download
onBeforeUnmount(() => {
  disposed = true
  download?.abort()
  cancelAnimationFrame(animation)
  reference.value?.dispose()
})
watch([sourceUrl, account], () => {
  download?.abort()
  if (!reference.value?.downloadName) return
  reference.value.dispose()
  reference.value = null
  original.value = ""
  position.value = 0
  reset()
})

function syncFrame({ target }) {
  cancelAnimationFrame(animation)
  function tick() {
    frameIndex.value = Math.min(clipFrames.value.length - 1, Math.floor(target.currentTime * 8))
    if (!target.paused && !disposed) animation = requestAnimationFrame(tick)
  }
  tick()
}

function reset() {
  cancelAnimationFrame(animation)
  clipFrames.value = []
  frameIndex.value = 0
  warning.value = ""
  result.value = null
  drag.value = null
}
function update(fields) {
  reset()
  emit("update:modelValue", { ...cfg.value, ...fields })
}
function boxStyle(r) {
  return { left: r.x * 100 + "%", top: r.y * 100 + "%", width: r.w * 100 + "%", height: r.h * 100 + "%" }
}
const boxes = computed(() => {
  if (auto.value) return result.value?.regions || []
  const values = [...cfg.value.regions]
  if (drag.value) values[drag.value.index] = drag.value.box
  return values
})
function point(e) {
  const bounds = e.currentTarget.getBoundingClientRect()
  return { x: (e.clientX - bounds.left) / bounds.width, y: (e.clientY - bounds.top) / bounds.height }
}
function begin(e) {
  if (busy.value || auto.value || !e.isPrimary || e.button !== 0) return
  const index = Number(e.target.dataset.index ?? cfg.value.regions.length)
  if (index >= 5) { warning.value = "最多 5 处，请先移除选区"; return }
  e.currentTarget.setPointerCapture(e.pointerId)
  const start = point(e)
  drag.value = { start, index, box: cfg.value.regions[index] || rectangle(start, start) }
}
function move(e) {
  if (!drag.value || !e.isPrimary) return
  const { start, index } = drag.value
  const pos = point(e), r = cfg.value.regions[index]
  drag.value.box = r ? {
    ...r, x: Math.max(0, Math.min(1 - r.w, r.x + pos.x - start.x)),
    y: Math.max(0, Math.min(1 - r.h, r.y + pos.y - start.y)),
  } : rectangle(start, pos)
}
function finish(e) {
  if (!drag.value || !e.isPrimary) return
  move(e)
  const regions = boxes.value
  const error = regionError(drag.value.box)
  drag.value = null
  if (error) { warning.value = error; return }
  update({ regions })
}

async function run(action) {
  if (busy.value) return
  reset()
  busy.value = true
  try {
    await action()
  } catch (error) {
    const detail = error.response?.data?.detail
    warning.value = typeof detail === "string" ? detail :
      error.isAxiosError ? "预览失败，请检查网络后重试" : error.message
  } finally {
    busy.value = false
  }
}
function selected(event) {
  const file = event.target.files[0]
  event.target.value = ""
  return file
}
function showFrame(canvas) {
  original.value = canvas.toDataURL("image/png")
  ratio.value = canvas.width / canvas.height
}
async function useReference(file, signal) {
  const media = await openMedia(file)
  try {
    const first = await media.frame(0, 960)
    if (disposed || signal?.aborted) return
    if (signal) {
      const ext = { "video/quicktime": "mov", "video/webm": "webm" }[file.type] || "mp4"
      media.downloadName = "source-video." + ext
    }
    showFrame(first)
    reference.value?.dispose()
    reference.value = media
    position.value = 0
  } finally {
    if (reference.value !== media) media.dispose()
  }
}
function loadReference(event) {
  const file = selected(event)
  if (file) run(() => useReference(file))
}
function cancelDownload() {
  download?.abort()
}
function downloadVideo() {
  if (sourceIssue.value) return
  run(async () => {
    download = new AbortController()
    const { signal } = download
    transfer.value = ""
    downloading.value = true
    try {
      const blob = await fetchSource(sourceUrl.value, account.value, signal, ({ loaded, total }) => {
        if (signal.aborted) return
        const mb = n => (n / 1048576).toFixed(1)
        transfer.value = "正在接收 " + mb(loaded) + (total ? " / " + mb(total) : "") + " MB"
      })
      transfer.value = "正在打开视频…"
      if (!signal.aborted) await useReference(blob, signal)
    } catch (error) {
      if (!signal.aborted) throw error
    } finally {
      downloading.value = false
      download = null
    }
  })
}
function seek() {
  run(async () => showFrame(await reference.value.frame(position.value, 960)))
}
function preview(still = false) {
  run(async () => {
    const media = reference.value
    if (media.duration && (!still || fixedText.value)) {
      const { frames, reference_frames, neighbor_frame, format, start } = await media.clip(position.value, {
        fixed: textMode.value, still,
      })
      if (disposed) return
      position.value = start
      showFrame(await media.frame(start, 960))
      result.value = await api({ settings: cfg.value, frames, format, reference_frames, neighbor_frame })
      if (result.value.video) clipFrames.value = frames
    } else {
      let frames
      if (auto.value) {
        frames = await media.samples()
        position.value = media.duration / 18
        showFrame(await media.frame(position.value, 960))
      } else {
        frames = fitFrames([await media.frame(position.value, 640)], 920000, 640)
      }
      if (!disposed) result.value = await api({ settings: cfg.value, frames })
    }
  })
}
function loadLogo(event) {
  const file = selected(event)
  if (!file) return
  run(async () => {
    const media = await openMedia(file)
    try {
      const [replacement] = fitFrames([await media.frame(0, 384)], 48000, 384)
      label.value = ""
      update({ replacement })
    } finally { media.dispose() }
  })
}
function exportTemplate() {
  const a = document.createElement("a")
  a.href = URL.createObjectURL(new Blob([JSON.stringify(cfg.value)], { type: "application/json" }))
  a.download = "视频去水印模板.json"
  a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 1000)
}
function loadTemplate(event) {
  const file = selected(event)
  if (!file) return
  run(async () => {
    if (file.size > 52000) throw Error("模板文件过大")
    const next = parseTemplate(await file.text().catch(() => "null"))
    label.value = ""
    if (!disposed) update(next)
  })
}
</script>

<style scoped>
.watermark-editor { container-type: inline-size; width: 100%; min-width: 0; margin-top: 10px; font-size: 14px; line-height: 1.5; color: var(--el-text-color-primary); }
.wm-toggle, .wm-actions, .wm-seek { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.wm-toggle { padding: 5px 10px; background: var(--el-fill-color-lighter); justify-content: space-between; border-radius: var(--el-border-radius-base); }
.wm-body { display: grid; grid-template-columns: minmax(228px, 1fr) minmax(0, 1.8fr); gap: 20px; padding: 14px 10px 4px; }
.wm-options, .wm-preview { min-width: 0; display: flex; flex-direction: column; gap: 9px; align-items: stretch; }
.wm-options label { font-weight: 500; }
.wm-options :deep(.el-select), .wm-options :deep(.el-textarea) { width: 100%; }
.wm-actions :deep(.el-button) { margin: 0; }
.wm-body p, .wm-actions span, .wm-seek { margin: 0; font-size: 13px; color: var(--el-text-color-regular); overflow-wrap: anywhere; }
.wm-preview a { color: var(--el-color-primary); text-decoration: underline; }
.wm-body .wm-warning { color: var(--el-color-danger); }
.wm-stage { position: relative; width: 100%; margin: auto; overflow: hidden; border-radius: 4px; user-select: none; -webkit-user-select: none; background-color: #243448;
  background-image: linear-gradient(#ffffff1a 1px, transparent 1px), linear-gradient(90deg,#ffffff1a 1px, transparent 1px); background-size: 10% 10%; }
.wm-stage.drawable { cursor: crosshair; touch-action: none; }
.wm-stage img, .wm-grid-hint { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; }
.wm-grid-hint { display: grid; place-items: center; color: #d5e2ee; }
.wm-box { box-sizing: border-box; position: absolute; cursor: move; border: 2px solid #ffc24d; background: #ffd16d33; color: white; text-shadow: 0 1px 2px #000; font-size: 12px; font-weight: 700; line-height: 1.2; text-align: left; }
.wm-pair { display: grid; grid-template-columns: minmax(0,1fr); text-align: center; gap: 10px; }
.wm-after { display: block; margin: auto; max-height: 340px; max-width: 100%; width: 100%; object-fit: contain; border-radius: 4px; }
.wm-logo { max-height: 34px; max-width: 130px; }
.wm-seek input { min-width: 0; flex: 1; }
@container (min-width: 760px) {
  .wm-pair.compared { grid-template-columns: repeat(2,minmax(0,1fr)); }
}
@container (max-width: 620px) {
  .wm-body { grid-template-columns: minmax(0,1fr); padding: 12px 0; gap: 12px; }
  .wm-toggle { min-height: 44px; padding: 0 6px; }
  .wm-actions :deep(.el-button) { min-height: 36px; padding-inline: 8px; }
  .wm-actions :deep(.el-button.is-link) { padding-inline: 0; }
  .wm-options :deep(.el-radio-button__inner) { min-height: 38px; display: flex; align-items: center; }
}
</style>
