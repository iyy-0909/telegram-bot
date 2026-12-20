<template>
  <div class="mobile-shell" :class="{ 'mobile-shell--detail': detailTitle, 'mobile-shell--chat': active === 'inbox' && detailTitle }" :style="headerHeight ? { '--mobile-header-height': headerHeight + 'px' } : undefined">
    <header v-show="active !== 'inbox' || detailTitle" ref="header" class="top-bar">
      <request-button v-if="detailTitle || sectionTitle" circle text :aria-label="sectionTitle ? '返回更多' : '返回列表'" @click="emit('back')">
        <el-icon><ArrowLeft /></el-icon>
      </request-button>
      <div class="top-title">
        <strong>{{ detailTitle || sectionTitle || currentTitle }}</strong>
        <span v-if="detailTitle && detailSubtitle">{{ detailSubtitle }}</span>
        <span v-else-if="active === 'more' && !sectionTitle && user?.username">{{ user.username }}</span>
      </div>
      <div class="top-actions">
        <request-button
          v-if="!refreshDisabled"
          circle text
          aria-label="刷新当前页面"
          title="刷新当前页面"
          @click="emit('refresh')"
        >
          <el-icon><Refresh /></el-icon>
        </request-button>
        <request-button v-if="active === 'more' && !sectionTitle" circle text aria-label="退出登录" title="退出登录" @click="emit('logout')">
          <el-icon><SwitchButton /></el-icon>
        </request-button>
      </div>
    </header>

    <main>
      <slot />
    </main>

    <nav
      v-if="!detailTitle"
      class="bottom-nav"
      aria-label="主要导航"
      :style="{ gridTemplateColumns: `repeat(${Math.max(navItems.length, 1)}, minmax(0, 1fr))` }"
    >
      <request-button native
        v-for="item in navItems"
        :key="item.key"
        type="button"
        class="nav-item"
        :class="{ active: active === item.key }"
        :aria-label="item.key === 'channels' && previewChannel ? '频道管理，付费版' : undefined"
        :aria-current="active === item.key ? 'page' : undefined"
        @click="emit('change', item.key)"
      >
        <el-icon><component :is="item.icon" /></el-icon>
        <el-icon v-if="item.key === 'channels' && previewChannel" class="paid-lock" aria-hidden="true"><Lock /></el-icon>
        <span>{{ item.label }}</span>
      </request-button>
    </nav>
  </div>
</template>

<script setup>
import { PRODUCT_NAME } from "../../../frontend-shared/branding.mjs"
import { useRequestEmit } from '../../../frontend-shared/requestActions.mjs'

import { computed, onBeforeUnmount, onMounted, ref } from "vue"
import {
  ArrowLeft,
  ChatDotRound,
  Collection,
  Grid,
  House,
  Lock,
  MoreFilled,
  Refresh,
  Switch,
  SwitchButton,
} from "@element-plus/icons-vue"

const props = defineProps({
  requestActions: { type: Object, default: () => ({}) },
  active: {
    type: String,
    required: true,
  },
  navKeys: {
    type: Array,
    default: () => ["home", "listeners", "clones", "channels", "inbox", "more"],
  },
  previewChannel: Boolean,
  user: {
    type: Object,
    default: null,
  },
  refreshDisabled: {
    type: Boolean,
    default: false,
  },
  detailTitle: { type: String, default: "" },
  sectionTitle: { type: String, default: "" },
  detailSubtitle: { type: String, default: "" },
})

const rawEmit = defineEmits(["change", "refresh", "logout", "back"])
const emit = useRequestEmit(rawEmit, props)

const header = ref(null)
const headerHeight = ref(0)
let headerObserver
onMounted(() => {
  const measure = () => { headerHeight.value = header.value.offsetHeight }
  measure()
  headerObserver = new ResizeObserver(measure)
  headerObserver.observe(header.value)
})
onBeforeUnmount(() => headerObserver?.disconnect())

const allNavItems = [
  { key: "home", label: "首页", title: PRODUCT_NAME, icon: House },
  { key: "listeners", label: "监听", title: "监听任务", icon: Switch },
  { key: "clones", label: "克隆", title: "克隆任务", icon: Collection },
  { key: "channels", label: "频道", title: "我的频道", icon: Grid },
  { key: "inbox", label: "账号", title: "账号私信", icon: ChatDotRound },
  { key: "more", label: "更多", title: "更多功能", icon: MoreFilled },
]

const navItems = computed(() => {
  const allowed = new Set(props.navKeys)
  if (props.previewChannel) allowed.add("channels")
  return allNavItems.filter((item) => allowed.has(item.key))
})

const activeItem = computed(() => navItems.value.find((item) => item.key === props.active) || navItems.value[0] || allNavItems[4])
const currentTitle = computed(() => activeItem.value.title)
</script>

<style scoped>
.nav-item { position: relative; }
.nav-item[aria-busy="true"] :deep(.request-button-spinner) {
  display: block;
  margin: 0 auto 4px;
  font-size: 20px;
}
.nav-item[aria-busy="true"] > .el-icon:not(.paid-lock) { display: none; }
.nav-item .paid-lock {
  position: absolute;
  left: calc(50% + 9px);
  top: 3px;
  font-size: 14px;
  color: var(--el-color-warning-dark-2);
  background: var(--el-bg-color);
}

.mobile-shell--chat {
  display: grid;
  grid-template-rows: auto minmax(0, 1fr);
  height: 100vh;
  height: 100dvh;
  min-height: 0;
  padding-bottom: 0;
  overflow: hidden;
}

.mobile-shell--chat main {
  min-height: 0;
  overflow: hidden;
}

.top-actions {
  display: flex;
  flex: 0 0 auto;
  gap: 6px;
}

.top-bar > :deep(.el-button) {
  flex: 0 0 44px;
  width: 44px;
  height: 44px;
  margin-left: 0;
  font-size: 20px;
  color: var(--primary);
}

.top-actions :deep(.el-button) {
  width: 44px;
  height: 44px;
  margin-left: 0;
  font-size: 19px;
  color: var(--primary);
}
</style>
