<template>
  <section class="usage-guide" :class="{ 'is-mobile': mobile }" aria-label="使用教程" @keydown.esc="closeDirectory">
    <div class="guide-tools">
      <h1 v-if="!mobile">使用教程</h1>
      <request-button class="directory-toggle" :aria-expanded="expanded" aria-controls="guide-chapters"
        :icon="Menu" @click="expanded = !expanded">{{ expanded ? '收起' : '目录' }}</request-button>
      <el-input v-model="query" :prefix-icon="Search" placeholder="搜索教程，如二维码、403" clearable
        aria-label="搜索使用教程" maxlength="60" @focus="expanded = true" @input="expanded = true"
        @keydown.enter.prevent="openFirstMatch" />
    </div>

    <div class="guide-layout">
      <nav id="guide-chapters" ref="directory" class="guide-nav" :class="{ expanded }" aria-label="教程目录">
        <div v-if="query.trim()" class="search-summary" role="status">
          <span>找到 {{ matches.length }} 篇教程</span>
          <request-button text type="primary" @click="reset">清空搜索</request-button>
        </div>
        <el-empty v-if="!matches.length" description="换个关键词试试，如「监听」或「绑定」" :image-size="52" />
        <template v-for="(chapter, index) of matches" :key="chapter.id">
          <h2 v-if="!query.trim() && matches[index - 1]?.group !== chapter.group">{{ chapter.group }}</h2>
          <request-button native class="chapter-link" :aria-current="current.id === chapter.id ? 'page' : undefined"
            @click="read(chapter.id)">
            <span>{{ chapter.label }}</span>
            <el-icon v-if="current.id === chapter.id" aria-hidden="true"><ArrowRight /></el-icon>
          </request-button>
        </template>
      </nav>

      <article :key="current.id" ref="article" class="guide-article" aria-labelledby="guide-question">
        <header class="chapter-head">
          <div class="chapter-meta">
            <span>{{ current.group }}</span><el-icon aria-hidden="true"><ArrowRight /></el-icon>
            <b>{{ current.label }}</b>
            <el-tag v-if="current.paid" type="warning" effect="plain">付费版</el-tag>
            <el-tag v-if="current.page === 'inbox'" type="info" effect="plain">手机端</el-tag>
          </div>
          <h2 id="guide-question" tabindex="-1">{{ current.title }}</h2>
          <p>{{ current.intro }}</p>
          <div class="guide-path">
            <span><el-icon aria-hidden="true"><Location /></el-icon>{{ current.path }}</span>
            <request-button v-if="action" type="primary" @click="navigate(action)">打开{{ targets[action] }}</request-button>
          </div>
        </header>

        <ol v-if="current.flow" class="guide-flow" aria-label="功能关系图">
          <li v-for="([name, detail], i) in current.flow" :key="name">
            <el-icon aria-hidden="true" class="node-icon"><component :is="flowIcons[i]" /></el-icon>
            <div><strong>{{ name }}</strong><span>{{ detail }}</span></div>
            <el-icon v-if="i < current.flow.length - 1" class="from-to" aria-hidden="true"><Right /></el-icon>
          </li>
        </ol>
        <dl v-if="current.example" class="guide-example" aria-label="操作示例">
          <div v-for="[name, text] of current.example" :key="name">
            <dt>{{ name }}</dt><dd>{{ text }}</dd>
          </div>
        </dl>
        <div v-if="current.prompt" class="guide-prompt">
          <CopyText text="复制示例提示词" :value="current.prompt" success-message="示例提示词已复制" />
          <p>{{ current.prompt }}</p>
        </div>

        <h3>操作步骤</h3>
        <ol class="guide-steps">
          <li v-for="([title, text, page], i) in current.steps" :key="title">
            <span class="number" aria-hidden="true">{{ i + 1 }}</span>
            <div class="step-copy">
              <div class="step-title">
                <strong>{{ title }}</strong>
                <request-button v-if="canOpen(page) && page !== action" link type="primary" @click="navigate(page)">
                  {{ targets[page] }}<el-icon aria-hidden="true"><Right /></el-icon>
                </request-button>
              </div>
              <p>{{ text }}</p>
            </div>
          </li>
        </ol>

        <aside class="guide-note"><el-icon aria-hidden="true"><InfoFilled /></el-icon><p>{{ current.result }}</p></aside>
        <footer v-if="related.length">
          <h3>相关教程</h3>
          <div class="related">
            <request-button v-for="chapter in related" :key="chapter.id" plain @click="read(chapter.id)">
              {{ chapter.label }}
            </request-button>
          </div>
        </footer>
      </article>
    </div>
  </section>
</template>

<script setup>
import { computed, nextTick, ref, watch } from "vue"
import {
  ArrowRight, Bell, Calendar, ChatDotRound, Check, Collection, Connection, Document,
  Edit, Files, Filter, InfoFilled, Link, Location, Menu, Message, Picture, Position,
  Promotion, Right, Search, Select, Setting, Timer, User, VideoCamera,
} from "@element-plus/icons-vue"
import CopyText from "./CopyText.vue"
import { guideChapters, searchGuide } from "./usageGuide.mjs"
import { useRequestEmit } from "./requestActions.mjs"

const props = defineProps({
  mobile: Boolean,
  admin: Boolean,
  contentProcessingEnabled: Boolean,
  canNotify: Boolean,
  allowedMenus: { type: Array, required: true },
  requestActions: { type: Object, default: () => ({}) },
})
const rawEmit = defineEmits(["navigate"])
const emit = useRequestEmit(rawEmit, props)

const targets = computed(() => ({
  accounts: "账号管理", bots: "Bot 管理", "my-channels": "频道管理", bindings: "目标频道绑定",
  home: "首页", rules: "监听任务", clone: "多条克隆",
  "scheduled-tasks": "定时任务", "ai-settings": props.mobile ? "AI 改写" : "AI 配置",
  "content-settings": "内容规则", settings: props.mobile ? "发送设置" : "系统设置",
  inbox: "账号私信", plan: "我的套餐",
  support: "客服机器人", alerts: "系统告警", "bulk-replace": "批量替换", "user-access": "后台管理",
}))
const diagrams = {
  listen: [Promotion, User, Position, Collection],
  binding: [Connection, Select, Link],
  clone: [Files, Position, Bell],
  single: [Link, Collection, Calendar],
  images: [Picture, Filter, Picture],
  video: [Setting, VideoCamera, Check],
  douyin: [VideoCamera, Edit, Document],
  missing: [Search, Setting, Check, Timer],
  inbox: [Message, Bell, ChatDotRound],
}
const query = ref("")
const expanded = ref(false)
const article = ref(null)
const directory = ref(null)
const selected = ref("listen")
const chapters = computed(() => guideChapters({
  mobile: props.mobile, channels: canOpen("my-channels"), admin: props.admin,
}))
const matches = computed(() => searchGuide(chapters.value, query.value))
const current = computed(() => chapters.value.find(chapter => chapter.id === selected.value) || chapters.value[0])
const related = computed(() => current.value.related.map(id => chapters.value.find(chapter => chapter.id === id)))
const flowIcons = computed(() => diagrams[current.value.id])
const action = computed(() => {
  const { id, page, paid } = current.value
  // A basic task or account page can be available without these extra controls.
  const processing = paid && (page === "rules" || page === "clone")
  const available = (!processing || props.contentProcessingEnabled) && (id !== "push" || props.canNotify)
  if (available && canOpen(page) && (id !== "single" || canOpen("clone"))) return page
  return paid && canOpen("plan") ? "plan" : ""
})
function canOpen(page) {
  return Boolean(targets.value[page]) && props.allowedMenus.includes(page)
}
function navigate(page) {
  if (!canOpen(page)) return
  window.scrollTo(0, 0)
  return emit("navigate", page)
}
function reset() {
  query.value = ""
  expanded.value = true
}
function closeDirectory() {
  expanded.value = false
  query.value = ""
}
function openFirstMatch(event) {
  if (!event.isComposing && matches.value.length) read(matches.value[0].id)
}
function read(id) {
  selected.value = id
  closeDirectory()
  nextTick(() => {
    const heading = article.value?.querySelector("h2")
    heading?.focus({ preventScroll: true })
    const nav = directory.value
    const link = nav?.querySelector('[aria-current="page"]')
    if (link && nav.clientHeight) {
      const rect = link.getBoundingClientRect()
      const bounds = nav.getBoundingClientRect()
      if (rect.top < bounds.top || rect.bottom > bounds.bottom) {
        nav.scrollTop += rect.top - bounds.top - nav.clientHeight / 2
      }
    }
    window.scrollTo(0, 0)
  })
}
watch(query, () => { if (directory.value) directory.value.scrollTop = 0 })
</script>

<style scoped>
.usage-guide {
  container-type: inline-size;
  --guide-accent: var(--el-color-primary-dark-2);
  --guide-border: var(--el-border-color-light);
  --guide-bg: var(--el-bg-color);
  color: var(--el-text-color-primary);
  margin: 0 auto;
  max-width: 1280px;
  line-height: 1.6;
  font-size: var(--el-font-size-base);
}
.guide-tools, .guide-path, .guide-path > span, .chapter-meta, .chapter-link,
.search-summary, .guide-note, .step-title, .related {
  display: flex;
  align-items: center;
  gap: 10px;
}
.guide-tools, .search-summary, .step-title, .chapter-link, .guide-path { justify-content: space-between; }
.guide-tools { margin-bottom: 16px; }
.guide-tools .el-input { width: min(380px, 55%); }
.directory-toggle { display: none; }
.guide-layout {
  display: grid;
  grid-template-columns: 224px minmax(0, 1fr);
  align-items: start;
  gap: 16px;
}
.guide-nav, .guide-article {
  background: var(--guide-bg);
  border: 1px solid var(--guide-border);
  border-radius: 8px;
  min-width: 0;
}
.guide-nav {
  position: sticky;
  top: 16px;
  max-height: calc(100dvh - 156px);
  overflow-y: auto;
  overscroll-behavior: contain;
  scrollbar-width: thin;
  padding: 8px;
}
.usage-guide :is(h1, h2, h3, p, ol, dl, dd) { margin: 0; }
.usage-guide ol { padding: 0; list-style: none; }
.guide-tools h1 { font-size: var(--el-font-size-extra-large); }
.guide-nav h2 {
  color: var(--el-text-color-regular);
  font-size: var(--el-font-size-small);
  font-weight: 600;
  margin: 16px 10px 4px;
}
.guide-nav h2:first-child { margin-top: 6px; }
.chapter-link {
  padding: 9px 10px;
  background: none;
  border-radius: var(--el-border-radius-base);
  border: 0;
  color: var(--el-text-color-regular);
  line-height: 1.5;
  font-size: inherit;
  text-align: left;
  cursor: pointer;
  width: 100%;
}
.chapter-link:hover { background: var(--el-fill-color-light); }
.chapter-link[aria-current] {
  background: var(--el-color-primary-light-9);
  color: var(--guide-accent);
  font-weight: 600;
}
.chapter-link:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: -2px; }
.search-summary {
  padding: 0 6px 6px;
  margin-bottom: 6px;
  border-bottom: 1px solid var(--guide-border);
  color: var(--el-text-color-regular);
  font-size: var(--el-font-size-small);
}
.guide-article { padding: 24px 28px; overflow-wrap: anywhere; }
.guide-article p { color: var(--el-text-color-regular); line-height: 1.8; }
.chapter-meta { font-size: var(--el-font-size-small); color: var(--el-text-color-regular); flex-wrap: wrap; gap: 6px; }
.chapter-meta b { color: var(--guide-accent); }
.chapter-head h2 { font-size: 22px; line-height: 1.45; margin: 8px 0; text-wrap: balance; }
.chapter-head h2:focus { outline: none; }
.guide-article h3 { font-size: var(--el-font-size-medium); margin: 22px 0 12px; }
.guide-path { margin-top: 16px; flex-wrap: wrap; }
.guide-path > span { color: var(--guide-accent); gap: 6px; font-weight: 500; }
.guide-path .el-icon, .guide-note .el-icon, .chapter-link .el-icon { flex: none; }
.guide-article .guide-flow {
  display: flex;
  gap: 36px;
  background: var(--el-color-primary-light-9);
  border-radius: 8px;
  margin-top: 18px;
  padding: 18px 20px;
}
.guide-flow li { flex: 1; position: relative; text-align: center; min-width: 0; }
.guide-flow strong, .guide-flow span { display: block; }
.guide-flow span { color: var(--el-text-color-regular); font-size: var(--el-font-size-small); margin-top: 2px; }
.node-icon { font-size: 22px; color: var(--guide-accent); }
.from-to { position: absolute; right: -28px; top: calc(50% - 10px); font-size: 20px; color: var(--guide-accent); }
.guide-article .guide-example {
  margin-top: 18px;
  padding: 4px 18px;
  background: var(--el-fill-color-lighter);
  border: 1px solid var(--guide-border);
  border-radius: 8px;
}
.guide-example > div { display: grid; grid-template-columns: minmax(130px, 22%) 1fr; gap: 10px; padding: 12px 0; }
.guide-example > div + div { border-top: 1px solid var(--guide-border); }
.guide-example dt { color: var(--guide-accent); font-weight: 600; }
.guide-example dd { white-space: pre-line; }
.guide-prompt { margin-top: 14px; }
.guide-prompt p { margin-top: 8px; }
.guide-steps li { display: flex; gap: 12px; align-items: flex-start; }
.guide-steps li + li { margin-top: 15px; }
.number {
  display: grid;
  place-items: center;
  width: 26px;
  height: 26px;
  flex: none;
  font-weight: 600;
  border: 1px solid var(--el-color-primary-light-5);
  background: var(--el-color-primary-light-9);
  color: var(--guide-accent);
  border-radius: 50%;
}
.step-copy { flex: 1; min-width: 0; }
.step-title { min-height: 26px; flex-wrap: wrap; gap: 4px 12px; }
.step-title .el-button { color: var(--guide-accent); }
.step-title .el-icon { margin-left: 4px; }
.step-copy p { margin-top: 3px; }
.guide-note { margin-top: 20px; background: var(--el-fill-color-light); padding: 12px 16px; border-radius: 6px; align-items: flex-start; }
.guide-note .el-icon { color: var(--guide-accent); margin-top: 4px; font-size: 17px; }
.guide-article footer { position: static; margin-top: 20px; border-top: 1px solid var(--guide-border); }
.guide-article footer h3 { margin-top: 16px; }
.related { flex-wrap: wrap; }
.related .el-button { margin: 0; }
.is-mobile.usage-guide { padding: 12px; }
@media (max-width: 1120px) {
  .guide-layout { grid-template-columns: 204px minmax(0, 1fr); gap: 12px; }
  .guide-article { padding: 18px; }
  .guide-article .guide-flow { padding-inline: 10px; gap: 22px; }
  .from-to { right: -19px; font-size: 16px; }
}
@media (max-width: 900px) {
  .usage-guide:not(.is-mobile) .guide-nav { max-height: calc(100dvh - 210px); }
}
@container (max-width: 755px) {
  .guide-tools { flex-wrap: wrap; gap: 8px; margin-bottom: 10px; }
  .guide-tools h1 { width: 100%; font-size: var(--el-font-size-large); }
  .directory-toggle { display: inline-flex; min-height: 42px; padding-inline: 12px; }
  .guide-tools .el-input { flex: 1; width: auto; min-width: 0; }
  .guide-tools :deep(.el-input__wrapper) { min-height: 42px; }
  .guide-layout { display: block; }
  .guide-nav { display: none; position: static; max-height: min(56dvh, 490px); margin-bottom: 10px; }
  .guide-nav.expanded { display: block; }
  .chapter-link, .related .el-button { min-height: 42px; }
  .guide-article { padding: 16px; }
  .chapter-head h2 { font-size: var(--el-font-size-large); }
  .guide-path { margin-top: 12px; }
  .guide-path .el-button { width: 100%; min-height: 40px; }
  .step-title .el-button { min-height: 34px; }
  .guide-article .guide-flow { flex-direction: column; padding: 12px 14px; gap: 18px; }
  .guide-flow li, .guide-flow li > div { display: flex; align-items: center; gap: 10px; text-align: left; }
  .guide-flow li > div { flex: 1; justify-content: space-between; }
  .guide-flow span { font-size: 13px; margin: 0; text-align: right; }
  .from-to { left: 2px; bottom: -17px; top: auto; right: auto; transform: rotate(90deg); }
  .node-icon { font-size: 20px; flex: none; }
  .guide-article .guide-example { padding: 3px 14px; }
  .guide-example > div { grid-template-columns: 1fr; gap: 4px; padding: 10px 0; }
  .guide-steps li { gap: 9px; }
  .guide-steps li + li { margin-top: 13px; }
  .guide-steps .number { width: 24px; height: 24px; margin-top: 2px; }
  .guide-note { padding: 12px; }
}
</style>
