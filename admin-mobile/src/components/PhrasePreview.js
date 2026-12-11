import { h } from "vue"

export function escapePhraseText(text) {
  return text.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;")
}

const allowed = new Set(["b", "strong", "i", "em", "u", "s", "del", "code", "pre"])
function previewNodes(parent) {
  return Array.from(parent.childNodes, node => {
    if (node.nodeType === 3) return node.textContent
    if (node.nodeType !== 1) return ""
    const tag = node.localName
    const children = previewNodes(node)
    if (allowed.has(tag)) return h(tag, children)
    if (tag === "a") return h("u", { title: node.getAttribute("href") }, children)
    return children
  })
}

export default {
  props: { text: { type: String, default: "" } },
  setup(props) {
    return () => {
      const template = document.createElement("template")
      template.innerHTML = props.text
      return h("span", { style: "white-space:pre-wrap;overflow-wrap:anywhere" }, previewNodes(template.content))
    }
  },
}
