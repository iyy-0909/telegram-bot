export const monospace = {
  key: "code", label: "等宽", prefix: "<code>", suffix: "</code>", sample: "等宽文字",
}

export function formatSelection(value, textarea, action) {
  let start = textarea?.selectionStart ?? value.length
  let end = textarea?.selectionEnd ?? start
  const { prefix, suffix, sample } = action
  const selected = value.slice(start, end)
  let inner = selected || sample
  let wrap = true
  if (action.key === "code") {
    // Repeating the action with the inner text still selected removes just this pair.
    if (value.slice(0, start).endsWith(prefix) && value.startsWith(suffix, end)) {
      start -= prefix.length
      end += suffix.length
      inner = selected
      wrap = false
    } else if (selected.startsWith(prefix) && selected.endsWith(suffix) &&
               !selected.slice(prefix.length, -suffix.length).includes(suffix)) {
      inner = selected.slice(prefix.length, -suffix.length)
      wrap = false
    }
  }
  const insert = wrap ? prefix + inner + suffix : inner
  const cursor = start + (wrap ? prefix.length : 0)
  return {
    value: value.slice(0, start) + insert + value.slice(end),
    start: cursor,
    end: cursor + inner.length,
  }
}
