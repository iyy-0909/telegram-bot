<template>
  <section class="rewrite-comparison" aria-label="改写全文对比">
    <div class="comparison-heading">
      <el-tag :type="status.type">{{ status.label }}</el-tag>
      <strong>{{ rewriteSource(record) }}</strong>
      <span v-if="record.created_at">{{ rewriteTime(record.created_at) }}（北京时间）</span>
    </div>
    <dl class="model-info">
      <div><dt>供应商</dt><dd>{{ rewriteProvider(record.provider) }}</dd></div>
      <div><dt>模型</dt><dd>{{ record.model || "未记录" }}</dd></div>
      <div><dt>改写方式</dt><dd>{{ rewriteMode(record) }}</dd></div>
    </dl>
    <div class="comparison-grid">
      <section v-for="part in articles" :key="part.class" class="article">
        <div class="article-header">
          <strong>{{ part.title }}</strong>
          <request-button v-if="part.text" text type="primary" @click="copy(part.text, part.title)">复制全文</request-button>
        </div>
        <pre v-if="part.text" :class="part.class" :aria-label="part.title" tabindex="0">{{ part.text }}</pre>
        <p v-else class="no-text">{{ part.empty }}</p>
      </section>
    </div>
    <el-collapse v-if="hasInput || rounds.length" class="prompt-list">
      <el-collapse-item v-if="hasInput" name="input" title="查看实际送入 AI 的正文（与原文不同）">
        <div class="message-header">
          <strong>实际输入</strong>
          <request-button text type="primary" @click="copy(record.input_text, '输入正文')">复制全文</request-button>
        </div>
        <pre tabindex="0" class="rewrite-input">{{ record.input_text }}</pre>
      </el-collapse-item>
      <el-collapse-item v-for="(round, index) in rounds" :key="index" :name="index" class="rewrite-prompt">
        <template #title>
          <span class="prompt-title">
            <strong>{{ index + 1 }} · {{ round.title }}</strong>
            <el-tag v-if="round.selected" type="success" size="small">已采用</el-tag>
            <span>{{ round.model || record.model || "模型未记录" }}</span>
          </span>
        </template>
        <div v-for="(message, i) in round.messages" :key="i">
          <div class="message-header">
            <strong>{{ roles[message.role] || message.role }}</strong>
            <request-button text type="primary" @click="copy(message.content, '提示词')">复制提示词</request-button>
          </div>
          <pre tabindex="0">{{ message.content }}</pre>
        </div>
        <p v-if="!round.messages?.length" class="no-text">本轮未记录提示词。</p>
      </el-collapse-item>
    </el-collapse>
    <p v-if="!rounds.length && !record.rewrite_prompt" class="no-text">本次没有可查看的模型请求。</p>
  </section>
</template>

<script setup>
import { computed } from "vue"
import { ElMessage } from "element-plus"
import { copyText } from "./clipboard.mjs"
import { promptRounds, rewriteMode, rewriteProvider, rewriteSource, rewriteStatus, rewriteTime } from "./aiRewriteComparison.mjs"

const props = defineProps({ record: { type: Object, required: true } })
const roles = { system: "系统提示词", user: "用户提示词", assistant: "助手消息", developer: "开发者提示词" }
const status = computed(() => rewriteStatus(props.record.status))
const rounds = computed(() => promptRounds(props.record.calls))
const hasInput = computed(() => props.record.input_text && props.record.input_text !== props.record.original_text)
const articles = computed(() => {
  const { status, original_text, rewritten_text } = props.record
  const preserved = status === "preserved"
  return [
    { title: "改写前原文", class: "rewrite-original", text: original_text, empty: "未记录原文。" },
    {
      title: preserved ? "按规则保留" : "改写后全文",
      class: "rewrite-output",
      text: status === "rewritten" || preserved ? rewritten_text : "",
      empty: preserved ? "本次保留原文，未生成新稿。" : "本次没有可用的改写稿。",
    },
  ]
})

async function copy(text, label) {
  if (await copyText(text, { preserveWhitespace: true })) ElMessage.success(label + "已复制")
  else ElMessage.warning("复制失败，请选中内容手动复制。")
}
</script>

<style scoped>
.rewrite-comparison { min-width: 0; overflow-wrap: anywhere; color: var(--el-text-color-regular); }
.comparison-heading, .model-info, .model-info > div, .article-header, .message-header, .prompt-title {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 10px;
}
strong { color: var(--el-text-color-primary); }
.comparison-heading > span:last-child { font-size: var(--el-font-size-small); }
.model-info { margin: 12px 0 16px; gap: 6px 20px; }
.model-info > div { gap: 4px 8px; }
dd { margin: 0; color: var(--el-text-color-primary); font-weight: 500; }
.comparison-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }
.article { border: 1px solid var(--el-border-color); border-radius: var(--el-border-radius-base); overflow: hidden; }
.article-header, .message-header { justify-content: space-between; min-height: 42px; }
.article-header { padding: 0 12px; background: var(--el-fill-color-light); }
.article pre, .no-text { padding: 12px; }
.no-text { margin: 0; line-height: 1.6; }
pre {
  margin: 0;
  overflow: auto;
  max-height: 40vh;
  font: inherit;
  font-size: var(--el-font-size-base);
  line-height: 1.75;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  color: var(--el-text-color-primary);
  user-select: text;
}
pre:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: -2px; }
.prompt-list { margin-top: 16px; }
.prompt-list :deep(.el-collapse-item__header) { height: auto; min-height: 48px; line-height: 1.5; }
.prompt-title { min-width: 0; padding-block: 8px; }
.prompt-title > span:last-child { color: var(--el-text-color-regular); }
.prompt-list pre { background: var(--el-fill-color-lighter); padding: 12px; }
@media (max-width: 700px) {
  .comparison-grid { grid-template-columns: minmax(0, 1fr); gap: 12px; }
  .model-info { margin: 10px 0; }
  .rewrite-comparison .el-button { min-height: 40px; padding: 0 6px; }
  .article pre { max-height: 32vh; }
}
</style>
