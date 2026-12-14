export function taskOverview(tasks, isRunning) {
  const totals = { running: 0, success: 0, skipped: 0, failed: 0 }
  for (const task of tasks) {
    if (isRunning(task)) totals.running++
    totals.success += task.today?.success ?? 0
    totals.skipped += task.today?.skipped ?? 0
    totals.failed += task.today?.failed ?? 0
  }
  return totals
}
