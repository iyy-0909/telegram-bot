import { ElMessageBox } from "element-plus"

export async function confirmAccountChange(loadImpact, id, deleting = false) {
  const { data } = await loadImpact(id)
  const references = data.listeners + data.clones + data.search_bots
  const summary = "关联 " + data.listeners + " 个监听（启用 " + data.active_listeners + "）、" +
    data.clones + " 个克隆（运行中 " + data.active_clones + "）、" + data.search_bots + " 个搜索机器人。" +
    (data.push_enabled ? "该账号已开启消息推送。" : "")
  if (deleting && references) {
    await ElMessageBox.alert(summary + "请先解除关联，或改为停用。", "账号仍在使用", { type: "warning" })
      .catch(() => {})
    return false
  }
  const action = deleting ? "删除" : "停用"
  const note = (data.is_default ? "默认账号会重新分配。" : "") +
    (data.active_listeners || data.active_clones ? "关联的运行中任务将停止，不会自动换号或恢复。" : "已有任务不会自动换号。")
  return ElMessageBox.confirm(summary + note, "确认" + action + "账号 #" + id, {
    type: "warning", confirmButtonText: "确认" + action, cancelButtonText: "取消",
  }).then(() => true, () => false)
}
