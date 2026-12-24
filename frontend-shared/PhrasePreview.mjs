import { h } from "vue"
import { parseTelegramPreview } from "./telegramPreview.mjs"
export { escapeText as escapePhraseText } from "./telegramFormat.mjs"

function render(nodes) {
  return nodes.map(node => node.type === "text"
    ? node.text
    : h(node.kind === "a" ? "u" : node.tag, render(node.children)))
}

export default {
  props: { text: { type: String, default: "" } },
  setup(props) {
    return () => h("span", { style: "white-space:pre-wrap;overflow-wrap:anywhere" },
      render(parseTelegramPreview(props.text, true)))
  },
}
