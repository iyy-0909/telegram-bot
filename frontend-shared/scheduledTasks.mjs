// Dates and times are wall-clock values in Beijing, even for overseas operators.
function beijingMinute(ms) {
  return new Date(ms + 8 * 3600_000).toISOString().slice(0, 16).replace("T", " ")
}

export const intervalUnits = [
  { minutes: 1, label: "分钟" },
  { minutes: 60, label: "小时" },
  { minutes: 1440, label: "天" },
]

function intervalParts(minutes) {
  const unit = intervalUnits.findLast(option => minutes % option.minutes === 0)
  return { intervalValue: String(minutes / unit.minutes), intervalUnit: unit.minutes }
}

export function intervalLabel(minutes) {
  const { intervalValue, intervalUnit } = intervalParts(minutes)
  return `每 ${intervalValue} ${intervalUnits.find(unit => unit.minutes === intervalUnit).label}`
}

export function intervalMinutes({ intervalValue, intervalUnit }) {
  if (!/^[0-9]+$/.test(intervalValue) || !intervalUnits.some(unit => unit.minutes === intervalUnit)) return null
  const minutes = Number(intervalValue) * intervalUnit
  return minutes > 0 && minutes <= 2147483647 ? minutes : null
}

export function scheduleDraft(task, now = Date.now()) {
  const [date, time] = beijingMinute(now + 10 * 60_000).split(" ")
  return {
    my_channel_id: task?.my_channel_id ?? null,
    repeat: task?.repeat ?? "once",
    ...intervalParts(task?.interval_minutes || 30),
    schedule_date: task?.schedule_date ?? date,
    send_time: task?.send_time ?? time,
    end_time: task?.end_time ?? "",
    content: task?.content ?? "",
    content_is_html: !!task?.content_is_html,
    buttons: task?.buttons?.map(({ text, url }) => ({ text, url })) ?? [],
    enabled: task?.status !== "paused",
  }
}

export function sendsImmediately(draft) {
  return !!draft.clone && draft.repeat === "once" && draft.send_now === true
}

export function nextSchedule(draft, now = Date.now()) {
  if (sendsImmediately(draft)) return ""
  const { schedule_date, send_time, repeat } = draft
  const minutes = repeat === "interval" ? intervalMinutes(draft) : 1440
  if (!minutes) return ""
  const first = Date.parse(`${schedule_date}T${send_time}:00+08:00`)
  if (!Number.isFinite(first) || beijingMinute(first) !== `${schedule_date} ${send_time}`) return ""
  if (first > now) return beijingMinute(first)
  if (repeat === "once") return ""
  const step = minutes * 60_000
  return beijingMinute(first + (Math.floor((now - first) / step) + 1) * step)
}

export function deadlineError({ send_time, end_time }) {
  return send_time && end_time && end_time <= send_time ? "须晚于当天发送时间" : ""
}

export function buttonUrlValid(value) {
  const url = value.trim()
  const authority = /^(https?|tg):\/\/([^/?#]+)/i.exec(url)?.[2]
  if (!authority || authority.includes("@") || [...url].length > 2048 || /[\s\u0000-\u001f\u007f\\]/.test(url)) return false
  try {
    const parsed = new URL(url)
    return !!parsed.hostname && parsed.port !== "0"
  } catch {
    return false
  }
}

export function videoFileError(file) {
  if (!file) return ""
  if (!/\.mp4$/i.test(file.name)) return "请选择 MP4 格式的视频"
  if (!file.size) return "视频文件为空，请重新选择"
  if (file.size > 50 * 1024 ** 2) return "视频不能超过 50 MB，请压缩后重新选择"
  return ""
}

export function scheduleContentLimit(withVideo) {
  return withVideo ? 1024 : 4096
}

export function scheduleContentError(content, withVideo) {
  const label = withVideo ? "视频文案" : "消息内容"
  if (!content?.trim()) return "请填写" + label
  const max = scheduleContentLimit(withVideo)
  return content.length > max ? `${label}最多 ${max} 个字符，请缩短内容` : ""
}

export function schedulePayload(draft, removeVideo = false) {
  const { channelIds, intervalValue, intervalUnit, send_now, ...payload } = draft
  if (removeVideo && !draft.clone) payload.remove_video = true
  if (!payload.content_is_html || payload.clone) delete payload.content_is_html
  if (sendsImmediately(draft)) {
    payload.send_now = true
    payload.enabled = true
    delete payload.schedule_date
    delete payload.send_time
    payload.end_time = null
  }
  if (draft.repeat === "interval") {
    payload.interval_minutes = intervalMinutes({ intervalValue, intervalUnit })
    payload.end_time = null
  }
  if (draft.clone) {
    const [first, ...rest] = channelIds
    payload.content = ""
    payload.my_channel_id = first
    payload.clone = { ...draft.clone, source_url: draft.clone.source_url.trim(), additional_channel_ids: rest }
    for (const kind of ["head", "body", "footer"]) {
      if (!payload.clone["use_random_" + kind]) {
        payload.clone["selected_" + kind + "_template_group_id"] = null
        payload.clone["selected_" + kind + "_template_id"] = null
      }
    }
  }
  return {
    ...payload,
    end_time: payload.end_time || null,
    buttons: draft.buttons.map(({ text, url }) => ({ text: text.trim(), url: url.trim() })),
  }
}

export function scheduleError(error, withVideo = false) {
  const detail = error?.response?.data?.detail
  if (typeof detail === "string" && detail) return detail
  if (error?.response?.status === 413) return "视频太大，请选择 50 MB 以内的 MP4 文件"
  if (withVideo && error?.response?.status === 422) return "请检查视频文件、文案和发送计划"
  if (error?.response?.status === 422) return "请检查源链接、采集账号和内容处理设置"
  if (error?.response?.status === 403) return "当前账号没有定时任务权限"
  return "请求失败，请检查网络后重试"
}

export function cloneDraft(row, accounts, defaultProvider = "grok") {
  const clone = row?.clone
  return {
    // Reopening an immediate task must never opt the user into sending again.
    ...scheduleDraft(row?.send_now ? { ...row, schedule_date: null, send_time: null } : row),
    send_now: false,
    channelIds: row ? [row.my_channel_id, ...(clone.additional_channel_ids || [])] : [],
    clone: {
      source_url: "", name: "", account_id: accounts.find(a => a.is_default)?.id ?? accounts[0]?.id,
      target_delay: 2, filter_dates_holidays: false, blocked_keywords: "[]", replace_words: "{}",
      remove_contact_lines: true, filter_qr_code: false, filter_chat_screenshot: false, video_watermark: null,
      ai_rewrite_enabled: false, ai_rewrite_provider: defaultProvider, ai_rewrite_model: "", ai_rewrite_prompt: "",
      ai_prompt_mode: "auto", ai_prompt_template_id: null, ai_rewrite_ratio: 70,
      ai_rewrite_failure_mode: "fallback", ai_rewrite_max_chars: 800,
      footer_leading_blank_line: true,
      ...Object.fromEntries(["head", "body", "footer"].flatMap(key => [
        ["use_random_" + key, false], ["selected_" + key + "_template_group_id", null],
        ["selected_" + key + "_template_id", null],
      ])),
      ...clone,
    },
  }
}

export function validSource(value) {
  const match = /^(?:https?:\/\/)?(?:t\.me|telegram\.me)\/(?:(?:s\/)?[a-z][a-z0-9_]{3,31}|c\/[1-9]\d{0,13})\/([1-9]\d{0,9})\/?(?:\?(?:single|t=\d+|embed=1))?$/i.exec(value.trim())
  return !!match && Number(match[1]) <= 2147483647
}

export function scheduleRows(items, channels, canClone) {
  const names = new Map(channels.map(c => [c.id, c.title || c.username || c.chat_id]))
  return items.filter(row => canClone || !row.clone).map(row => {
    if (!row.clone) return {
      ...row, kind: row.video ? "自编消息 · 视频" : "自编消息", summary: row.content,
    }
    const extra = (row.clone.additional_channel_ids || []).map(id => names.get(id) || "频道不可用")
    return {
      ...row, kind: "单条克隆",
      summary: [row.clone.name, row.clone.source_url].filter(Boolean).join(" · "),
      channel_title: [row.channel_title, ...extra].join("、"),
    }
  })
}

// Both modes share the schedule and buttons. Keep the inactive draft local to this editor.
export function switchScheduleSource(draft, clone) {
  if (clone) {
    const extra = (draft.channelIds || []).slice(1).filter(id => id !== draft.my_channel_id)
    draft.channelIds = draft.my_channel_id ? [draft.my_channel_id, ...extra] : []
    draft.clone = clone
  } else {
    draft.my_channel_id = draft.channelIds[0] ?? null
    delete draft.clone
  }
  draft.send_now = false
}
