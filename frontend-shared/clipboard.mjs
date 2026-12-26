export async function copyText(text, { preserveWhitespace = false } = {}) {
  const raw = String(text || "")
  const value = preserveWhitespace ? raw : raw.trim()

  if (!value || (!preserveWhitespace && value === "-")) {
    return false
  }

  if (navigator.clipboard && window.isSecureContext) {
    try {
      await navigator.clipboard.writeText(value)
      return true
    } catch {
      // Fall through to the textarea fallback for HTTP deployments.
    }
  }

  const textarea = document.createElement("textarea")
  textarea.value = value
  textarea.setAttribute("readonly", "")
  textarea.style.position = "fixed"
  textarea.style.left = "-9999px"
  textarea.style.top = "0"
  document.body.appendChild(textarea)

  try {
    textarea.focus()
    textarea.select()
    textarea.setSelectionRange(0, textarea.value.length)
    return document.execCommand("copy")
  } finally {
    document.body.removeChild(textarea)
  }
}
