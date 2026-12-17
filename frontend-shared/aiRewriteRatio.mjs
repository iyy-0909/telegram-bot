const grokLevels = [
  { max: 0, label: "仅排版", summary: "保留原句，只调整分段、加粗和装饰性表情。" },
  { max: 20, label: "轻微润色", summary: "保留句式和顺序，微调不通顺的词句。" },
  { max: 40, label: "优化措辞和语序", summary: "调整用词和句内顺序，保留原文结构。" },
  { max: 60, label: "明显改写", summary: "改写句子，调整段落衔接，让重点更清楚。" },
  { max: 99, label: "深度改写", summary: "重新组织段落和叙述顺序，用新的表达讲清原意。" },
  { max: 100, label: "保留事实，重新创作", summary: "基于原文事实重新构思全文，不虚构或删减信息。" },
]

export function rewriteRatioInfo(provider, ratio) {
  if (provider !== "deepseek") return grokLevels.find(level => ratio <= level.max)

  let label = "加强排版"
  if (ratio === 0) label = "只整理排版"
  else if (ratio <= 25) label = "轻度整理"
  else if (ratio <= 50) label = "适度整理"
  else if (ratio <= 75) label = "明显排版调整"
  return { label, summary: "保留原文大意，用表情分区、适当加粗，整理整篇版式。" }
}
