import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import test from "node:test"
import { PRODUCT_NAME, DEFAULT_AD_TEXT } from "../../frontend-shared/branding.mjs"

const read = path => readFileSync(new URL(path, import.meta.url), "utf8")

test("desktop, mobile and installed app use the same product name", () => {
  const desktop = read("../index.html")
  const mobile = read("../../admin-mobile/index.html")
  for (const html of [desktop, mobile]) assert.ok(html.includes(`<title>${PRODUCT_NAME}</title>`))
  assert.ok(mobile.includes(`name="apple-mobile-web-app-title" content="${PRODUCT_NAME}"`))
  const manifest = JSON.parse(read("../../admin-mobile/public/manifest.webmanifest"))
  assert.equal(manifest.name, PRODUCT_NAME)
  assert.equal(manifest.short_name, PRODUCT_NAME)
  assert.ok(DEFAULT_AD_TEXT.includes(PRODUCT_NAME))
})
