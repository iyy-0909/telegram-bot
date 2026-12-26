<template>
  <section class="check-summary" aria-label="频道检测与权限">
    <el-alert v-if="channel.last_error" :title="channel.last_error" show-icon type="error" :closable="false" />
    <dl>
      <div><dt>最后检测</dt><dd>{{ formatTime(channel.last_check_at) }}</dd></div>
      <div><dt>最近更新</dt><dd>{{ formatTime(channel.last_content_at) }}</dd></div>
      <div><dt>成员数</dt><dd>{{ memberCountText(channel) }}</dd></div>
      <div><dt>频道创建者</dt><dd>{{ creator }}</dd></div>
      <div><dt>克隆状态</dt><dd>{{ channel.clone_status || '—' }}</dd></div>
      <div><dt>更新状态</dt><dd>{{ activityLabels[channel.update_status] || activityLabels.unknown }}</dd></div>
    </dl>
    <div class="rights">
      <span>Bot 权限</span>
      <el-tag v-for="[key, label, missing] in rights" :key="key" size="small"
        :type="channel[key] ? 'success' : missing">
        {{ label }} {{ channel[key] ? '是' : '否' }}
      </el-tag>
    </div>
    <div class="rights">
      <span>查看能力</span>
      <el-tag v-for="[key, label] in visibility" :key="key" size="small"
        :type="channel[key] ? 'success' : 'warning'">
        {{ label }} {{ channel[key] ? '可查看' : '不可查看' }}
      </el-tag>
    </div>
  </section>
</template>

<script setup>
import { computed } from "vue"
import { activityLabels, memberCountText } from "../../../frontend-shared/channelCard.mjs"

const props = defineProps({
  channel: { type: Object, required: true },
  formatTime: { type: Function, required: true },
})
const rights = [
  ["bot_is_member", "在频道", "danger"], ["bot_is_admin", "管理员", "info"],
  ["can_post_messages", "发帖", "warning"], ["can_edit_messages", "编辑", "info"],
  ["can_delete_messages", "删除", "info"], ["can_manage_topics", "话题", "info"],
]
const visibility = [["can_view_member_count", "频道人数"], ["can_view_creator", "频道创建者"]]
const creator = computed(() => {
  const row = props.channel
  if (!row.can_view_creator) return "不可查看"
  const fields = [row.creator_name, row.creator_username, row.creator_user_id && `ID ${row.creator_user_id}`]
  return fields.filter(Boolean).join(" / ") || "不可查看"
})
</script>

<style scoped>
.check-summary { overflow-wrap: anywhere; }
dl { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; margin: 12px 0; }
dl div { display: flex; flex-wrap: wrap; gap: 4px; }
dt, .rights > span:first-child { width: 78px; flex: none; color: var(--el-text-color-regular); }
dd { margin: 0; min-width: 0; color: var(--el-text-color-primary); }
.rights { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 10px; }
@media (max-width: 640px) {
  dl { grid-template-columns: 1fr; }
  .rights > span:first-child { width: 100%; }
}
</style>
