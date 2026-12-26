import assert from "node:assert/strict"
import { readFileSync, readdirSync } from "node:fs"
import { join } from "node:path"
import { fileURLToPath } from "node:url"
import test from "node:test"
import { compileScript, compileTemplate, parse } from "vue/compiler-sfc"
import { elementImports } from "../../frontend-shared/elementImports.mjs"

const root = fileURLToPath(new URL("../../", import.meta.url))
const plugin = elementImports(parse)

test("the template importer handles nested tags, explicit imports and non-component text", () => {
  const file = `<template><el-form><template #default><el-input/><el-input/></template>
    <!-- <el-table/> --><el-form-item /></el-form></template>
    <script setup>import { ElForm } from "element-plus"</script>`
  const { code } = plugin.transform(file, "form.vue")
  assert.match(code, /import \{ ElInput, ElFormItem \} from "element-plus"/)
  assert.doesNotMatch(code, /ElTable/)
  assert.equal(plugin.transform(code, "form.vue"), undefined)
  assert.equal(plugin.transform(file, "form.vue?vue&type=style"), undefined)
})

test("all local Element template tags compile without a global component resolver", () => {
  for (const folder of ["admin/src", "admin-mobile/src", "frontend-shared"]) {
    const directory = join(root, folder)
    for (const filename of readdirSync(directory, { recursive: true })) {
      if (!filename.endsWith(".vue")) continue
      const id = join(directory, filename)
      const src = readFileSync(id, "utf8")
      if (!src.includes("<el-")) continue
      const { descriptor } = parse(plugin.transform(src, id)?.code || src, { filename: id })
      const { bindings } = compileScript(descriptor, { id })
      const { code, errors } = compileTemplate({
        source: descriptor.template.content, filename: id, id,
        compilerOptions: { bindingMetadata: bindings },
      })
      assert.deepEqual(errors, [], filename)
      assert.doesNotMatch(code, /_resolveComponent\("el-/, filename)
    }
  }
})

test("all mobile render-function controls are available before rendering a form", () => {
  const app = readFileSync(join(root, "admin-mobile/src/App.vue"), "utf8")
  const controls = readFileSync(join(root, "admin-mobile/src/editControls.mjs"), "utf8")
  const names = new Set([...app.matchAll(/resolve\("(el-[a-z-]+)"\)/g)].map(match => match[1]))
  assert.ok(names.has("el-upload"))
  for (const name of names) assert.ok((app + controls).includes('"' + name + '": El'), name)
})
