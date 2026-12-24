<template>
  <section class="page bindings">
    <div class="toolbar">
      <span>按目标频道选择发送 Bot</span>
      <request-button type="primary" :disabled="loading || !!error || !usable.length" @click="open()">新增绑定</request-button>
    </div>
    <el-skeleton v-if="loading" :rows="4" animated />
    <el-alert v-else-if="error" :title="error" type="error" :closable="false">
      <request-button link @click="refresh">重新加载</request-button>
    </el-alert>
    <template v-else>
      <el-alert v-if="!usable.length" title="请先在 Bot 管理中添加并启用 Bot" type="warning" :closable="false" />
      <el-empty v-if="!rows.length" description="暂无目标频道绑定" :image-size="76" />
      <article v-for="item in rows" :key="item.id" class="data-card">
        <div>
          <strong>{{ item.target_channel }}</strong>
          <p>{{ usable.find(bot => bot.id === item.bot_id)?.name || "Bot 不可用" }} · {{ item.enabled ? "已启用" : "已停用" }}</p>
        </div>
        <request-button @click="open(item)">编辑</request-button>
      </article>
    </template>
    <el-drawer v-model="visible" direction="btt" size="70%" :title="draft.id ? '编辑绑定' : '新增绑定'" :before-close="close">
      <el-form label-position="top" :disabled="saving" @submit.prevent>
        <el-form-item label="目标频道" required>
          <el-input v-model.trim="draft.target_channel" placeholder="@用户名、频道链接或频道 ID" />
        </el-form-item>
        <el-form-item label="绑定 Bot" required>
          <el-select v-model="draft.bot_id" placeholder="选择已启用的 Bot" filterable>
            <el-option v-for="bot in usable" :key="bot.id" :label="bot.name" :value="bot.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="启用"><el-switch v-model="draft.enabled" /></el-form-item>
      </el-form>
      <template #footer>
        <request-button :disabled="saving" @click="visible = false">取消</request-button>
        <request-button type="primary" :disabled="loading || !draft.target_channel || !draft.bot_id" @click="save">保存</request-button>
      </template>
    </el-drawer>
  </section>
</template>

<script setup>
import { onMounted, ref } from "vue"
import { ElMessage } from "element-plus"
import { getBots } from "../api"
import { getErrorMessage, http } from "../api/client"

const rows = ref([])
const usable = ref([])
const visible = ref(false)
const loading = ref(false)
const saving = ref(false)
const error = ref("")
const draft = ref({})
const path = "/api/bot-bindings"
async function refresh() {
  if (loading.value) return
  loading.value = true
  error.value = ""
  try {
    const [bots, bindings] = await Promise.all([getBots(), http.get(path)])
    usable.value = bots.data.filter(bot => bot.enabled)
    rows.value = bindings.data
  } catch (e) {
    error.value = getErrorMessage(e, "无法加载频道绑定")
  } finally {
    loading.value = false
  }
}
function open(item) {
  draft.value = item ? { ...item } : { target_channel: "", bot_id: null, enabled: true }
  visible.value = true
}
function close(done) {
  if (!saving.value) done()
}
async function save() {
  saving.value = true
  try {
    const { id, ...data } = draft.value
    const response = id ? await http.put(path + "/" + id, data) : await http.post(path, data)
    if (!response.data?.id) throw new Error("绑定已失效，请刷新后重试")
    visible.value = false
    ElMessage.success("频道绑定已保存")
    await refresh()
  } finally {
    saving.value = false
  }
}
onMounted(refresh)
defineExpose({ refresh })
</script>

<style scoped>
.bindings { display: grid; gap: 12px; }
.toolbar, article { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
article > div { min-width: 0; overflow-wrap: anywhere; }
p { margin: 4px 0 0; color: var(--el-text-color-regular); font-size: 13px; }
</style>
