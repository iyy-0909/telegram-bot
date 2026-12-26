export function scanProgress(plan) {
  const { scanned_from: first, scanned_through: last, scan_count: count } = plan
  const range = first != null && last != null ? "（#" + first + " 至 #" + last + "）" : ""
  const scanned = count == null ? "" : "本次已检查 " + count + " 条源消息" + range
  return [scanned, plan.has_more ? "还有消息待检查" : ""].filter(Boolean).join("，")
}

export function selectedCatchupItems(plan, limit) {
  if (!limit || !plan.items) return []
  return plan.selection_order === "latest" ? plan.items.slice(-limit) : plan.items.slice(0, limit)
}

function message(error, fallback) {
  const data = error?.response?.data
  return data?.message || (typeof data?.detail === "string" && data.detail) || error?.message || fallback
}

// Keep each preview and its cursor together. A failed next-page request must
// not advance the cursor or discard the current selection.
export function createCatchup(state, { check, enqueue, confirmNext, notify }) {
  let generation = 0
  function reset() {
    generation++
    Object.assign(state, {
      visible: false, checkingId: null, submitting: false, taskId: null,
      plan: {}, error: "", form: { limit: 0, interval_seconds: 60 },
    })
  }
  reset()

  function display(plan, cursor, previousLimit) {
    state.plan = { ...plan, scan_cursor: plan.scan_cursor ?? cursor }
    state.form.limit = Math.min(previousLimit ?? plan.catchup_count, plan.catchup_count) || 0
    state.error = plan.has_more && !plan.next_cursor ? "缺少下一页进度，请关闭后重新检查" : ""
    state.visible = true
  }

  async function scan(id, cursor) {
    if (state.checkingId !== null || state.submitting) return
    const ticket = generation
    state.checkingId = id
    try {
      if (cursor && state.plan.catchup_count && !await confirmNext(state.plan.catchup_count)) return
      if (ticket !== generation) return
      state.error = ""
      const { data: plan } = cursor ? await check(id, cursor) : await check(id)
      if (ticket !== generation) return
      if (!plan?.ok) throw new Error(plan?.message || "补齐检查失败")
      if (!cursor && !plan.catchup_count && !plan.has_more) {
        notify("success", plan.message || "未检测到需要补齐的内容")
        return
      }
      state.taskId = id
      display(plan, cursor)
    } catch (error) {
      if (ticket !== generation) return
      const reason = message(error, "补齐检查失败，请重试")
      if (cursor) state.error = reason
      else notify("error", reason)
    } finally {
      if (ticket === generation) state.checkingId = null
    }
  }

  async function submit(validate) {
    if (!state.visible || !state.plan.catchup_count || state.submitting || state.checkingId !== null) return
    const ticket = generation
    state.submitting = true
    state.error = ""
    try {
      if (!await validate() || ticket !== generation) return
      const { plan, form } = state
      const { data } = await enqueue(state.taskId, {
        background: true, plan_id: plan.plan_id, scan_cursor: plan.scan_cursor,
        limit: form.limit, interval_seconds: form.interval_seconds,
      })
      if (ticket !== generation) return
      if (!data?.ok) {
        if (data?.plan) {
          display(data.plan, plan.scan_cursor, form.limit)
          if (!data.plan.catchup_count && data.plan.has_more) {
            state.error ||= "本页待补清单已变化，请继续检查"
            return
          }
        }
        throw new Error(data?.message || "补齐任务提交失败")
      }
      reset()
      notify("success", "补齐任务已加入队列，内容间隔 " + form.interval_seconds + " 秒")
    } catch (error) {
      if (ticket === generation) state.error = message(error, "补齐任务提交失败，请重试")
    } finally {
      if (ticket === generation) state.submitting = false
    }
  }

  return {
    open: id => { if (!state.visible) return scan(id, "") },
    next: () => {
      if (state.visible && state.plan.has_more && state.plan.next_cursor) {
        return scan(state.taskId, state.plan.next_cursor)
      }
    },
    submit, reset,
  }
}
