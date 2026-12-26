export function ruleEntries(group, templates) {
  const rows = templates.filter(item => item.parent_id === group.id)
  // The flat template endpoint is newest-first. Match the rule editor so a
  // second group appended on mobile stays second after the list reloads.
  return group.type === "filter" ? rows.sort((a, b) => a.id - b.id) : rows
}

// A filter entry is a group of lines, with its own ID, weight and enabled state.
// All editors read and write the same entries, including empty drafts.
export function templateItems(form) {
  return (form.items || [])
    .map((item, index) => ({
      id: item.id || null,
      name: item.name || (form.type === "filter" ? "关键词组 " : "内容 ") + (index + 1),
      content: item.content ?? "",
      enabled: item.enabled ?? true,
      weight: Number(item.weight || index + 1),
    }))
    .filter(item => item.content.trim())
}
