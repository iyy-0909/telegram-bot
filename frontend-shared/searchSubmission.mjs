export function nextSubmission(form, defaults) {
  return {
    ...defaults,
    submission_mode: "manual",
    my_channel_id: form.my_channel_id,
    account_id: form.account_id,
    manual_account_id: form.manual_account_id,
  }
}

export function collectionCell(record) {
  if (!record) return { text: "未提交", type: "primary" }
  if (record.block_status === "blocked") return { text: "已拉黑", type: "danger" }
  if (record.submit_status === "failed") return { text: "提交失败", type: "danger" }
  if (record.is_current) return { text: "已收录", type: "success" }
  if (record.review_status === "rejected") return { text: "已拒绝", type: "danger" }
  if (record.review_status === "reviewing") return { text: "审核中", type: "warning" }
  if (record.review_status === "pending") return { text: "待审核", type: "warning" }
  if (["queued", "submitting"].includes(record.submit_status)) return { text: "提交中", type: "warning" }
  return { text: record.collection_status === "not_collected" ? "未收录" : "已提交", type: "info" }
}

export function permissionPrompt(channel, bot, rights) {
  return "频道：" + channel + "；机器人：" + bot + "。确认在 Telegram 授予管理员权限：" +
    (rights.join("、") || "最小权限") + "？"
}
