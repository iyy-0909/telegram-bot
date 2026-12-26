// Both apps compile the shared SFCs with their own pinned Vue compiler.
// Keep Element Plus imports local to the view that actually uses the tag.
export function elementImports(parse) {
  return {
    name: "element-template-imports",
    enforce: "pre",
    transform(code, id) {
      if (!id.endsWith(".vue") || id.includes("/node_modules/") || !code.includes("<el-")) return
      const { descriptor: { scriptSetup, template } } = parse(code, { filename: id })
      if (!scriptSetup || !template?.ast) return
      const components = new Set()
      function visit(node) {
        if (node.tag?.startsWith("el-")) {
          const name = node.tag.split("-").map(word => word[0].toUpperCase() + word.slice(1)).join("")
          components.add(name)
        }
        if (Array.isArray(node.children)) node.children.forEach(visit)
      }
      visit(template.ast)
      // An explicit local binding (e.g. for a dynamic component) takes priority.
      const names = [...components].filter(name => !new RegExp("\\b" + name + "\\b").test(scriptSetup.content))
      if (!names.length) return
      const end = scriptSetup.loc.end.offset
      const statement = '\nimport { ' + names.join(", ") + ' } from "element-plus"\n'
      return { code: code.slice(0, end) + statement + code.slice(end), map: null }
    },
  }
}
