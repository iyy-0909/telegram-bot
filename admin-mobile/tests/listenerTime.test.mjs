import assert from "node:assert/strict"
import test from "node:test"
import { formatDate, formatListenerTime } from "../src/utils/format.js"

test("naive listener timestamps represent UTC and explicit offsets are preserved", () => {
  const expected = formatDate("2026-12-14T02:26:00Z")
  assert.equal(formatListenerTime("2026-12-14 02:26:00.123456"), expected)
  assert.equal(formatListenerTime("2026-12-14T10:26:00+08:00"), expected)
  assert.equal(formatListenerTime(null), "-")
})
