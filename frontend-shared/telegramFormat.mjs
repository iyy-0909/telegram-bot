function tag(key, label, name, sample, symbol = label) {
  return { key, label, symbol, prefix: "<" + name + ">", suffix: "</" + name + ">", sample }
}

export const monospace = tag("code", "等宽", "code", "等宽文字")
export const formats = [
  tag("bold", "加粗", "b", "加粗文字", "B"),
  tag("italic", "斜体", "i", "斜体文字", "I"),
  tag("underline", "下划线", "u", "下划线文字", "U"),
  tag("strike", "删除线", "s", "删除线文字", "S"),
  monospace,
  tag("pre", "代码块", "pre", "代码"),
  tag("quote", "引用", "blockquote", "引用内容"),
  tag("spoiler", "剧透", "tg-spoiler", "隐藏文字"),
]

export function escapeText(value) {
  return value.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;")
}

export function linkAction(input, template = false) {
  const url = input.trim()
  let host
  try { host = new URL(url).hostname } catch { host = "" }
  if (!/^(https?|tg):\/\//i.test(url) || /[\s<>"'\\]/.test(url) || !host) {
    throw Error("请填写有效的 https://、http:// 或 tg:// 链接")
  }
  // Content templates are escaped by the template processor before sending.
  const href = template ? url : escapeText(url)
  return { key: "link", prefix: '<a href="' + href + '">', suffix: "</a>", sample: "链接文字" }
}

export function emojiAction(input, fallback) {
  const id = input.trim()
  if (!/^[1-9]\d{0,18}$/.test(id) || BigInt(id) > BigInt("9223372036854775807")) throw Error("请填写有效的会员表情 ID")
  if (!/^(?:\p{Regional_Indicator}{2}|[#*0-9]\uFE0F?\u20E3|\p{Extended_Pictographic}\uFE0F?\p{Emoji_Modifier}?(?:\u200D\p{Extended_Pictographic}\uFE0F?\p{Emoji_Modifier}?)*)$/u.test(fallback)) {
    throw Error("请填写一个普通表情作为备用")
  }
  return { key: "emoji", prefix: '<tg-emoji emoji-id="' + id + '">', suffix: "</tg-emoji>", sample: fallback }
}

export function formatSelection(value, textarea, action, rich = true) {
  const start = textarea?.selectionStart ?? value.length
  const end = textarea?.selectionEnd ?? start
  if (rich) {
    const stack = []
    for (const match of value.matchAll(/<\/?[a-z][^>]*>|&(?:#\d+|#x[\da-f]+|[a-z]+);/gi)) {
      const inside = pos => match.index < pos && pos < match.index + match[0].length
      if (inside(start) || inside(end)) throw Error("请选中文字，避开 HTML 标签和转义字符")
      if (start <= match.index && match.index < end) {
        const tag = /^<(\/?)([\w-]+)/.exec(match[0])
        if (!tag) continue
        const name = tag[2].toLowerCase()
        if (!tag[1]) stack.push(name)
        else if (stack.pop() !== name) throw Error("请完整选中带格式的文字")
      }
    }
    if (stack.length) throw Error("请完整选中带格式的文字")
  }
  const encode = rich ? text => text : escapeText
  const { prefix, suffix, sample } = action
  const selected = encode(value.slice(start, end))
  let before = encode(value.slice(0, start))
  let after = encode(value.slice(end))
  let inner = selected || sample
  if (action.key === "emoji") {
    before += prefix
    after = suffix + after
    inner = sample
  } else if (action.key === "clear") {
    if (start === end) {
      before = after = ""
      inner = value
    } else {
      inner = selected
      const wrap = /<(b|strong|i|em|u|ins|s|del|strike|code|pre|blockquote|a|tg-spoiler|tg-emoji|span)\b[^>]*>$/i
      let match
      while ((match = wrap.exec(before)) && after.toLowerCase().startsWith("</" + match[1].toLowerCase() + ">")) {
        before = before.slice(0, match.index)
        after = after.slice(match[1].length + 3)
      }
    }
    inner = inner.replace(/<\/?(?:b|strong|i|em|u|ins|s|del|strike|code|pre|blockquote|a|tg-spoiler|tg-emoji|span)\b[^>]*>/gi, "")
  } else if (rich && before.endsWith(prefix) && after.startsWith(suffix)) {
    before = before.slice(0, -prefix.length)
    after = after.slice(suffix.length)
    inner = selected
  } else if (rich && selected.startsWith(prefix) && selected.endsWith(suffix) &&
             !selected.slice(prefix.length, -suffix.length).includes(suffix)) {
    inner = selected.slice(prefix.length, -suffix.length)
  } else {
    before += prefix
    after = suffix + after
  }
  return { value: before + inner + after, start: before.length, end: before.length + inner.length }
}
