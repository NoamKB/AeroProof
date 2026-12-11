// Regression tests for the /api/* proxy's path check (M9 security review). Run: npm test
import assert from "node:assert/strict";
import { test } from "node:test";

import { apiTarget } from "./api-path.ts";

const API = "http://compliance-api:8000";

test("forwards an ordinary path with its query string", () => {
  assert.equal(apiTarget(API, ["runs", "3", "export"], "?x=1")?.href, `${API}/runs/3/export?x=1`);
});

test("encodes characters inside a segment", () => {
  assert.equal(apiTarget(API, ["documents", "a b?c"], "")?.href, `${API}/documents/a%20b%3Fc`);
});

test("never forwards /internal, in any letter case", () => {
  assert.equal(apiTarget(API, ["internal", "search"], ""), null);
  assert.equal(apiTarget(API, ["internal"], ""), null);
  assert.equal(apiTarget(API, ["INTERNAL", "search"], ""), null);
});

test("rejects dot segments that would climb to /internal", () => {
  assert.equal(apiTarget(API, ["runs", "..", "internal", "search"], ""), null);
  assert.equal(apiTarget(API, ["runs", ".", "1"], ""), null);
  assert.equal(apiTarget(API, [".."], ""), null);
});

test("rejects segments that hold a slash or backslash (decoded %2F, %5C)", () => {
  assert.equal(apiTarget(API, ["runs/../internal", "search"], ""), null);
  assert.equal(apiTarget(API, ["runs\\..\\internal", "search"], ""), null);
});

test("rejects empty paths and empty segments", () => {
  assert.equal(apiTarget(API, [], ""), null);
  assert.equal(apiTarget(API, ["", "internal"], ""), null);
});

test("an encoded dot segment stays literal and cannot reach /internal", () => {
  // The browser's %252e%252e arrives decoded once as "%2e%2e"; it must stay a literal name
  const target = apiTarget(API, ["%2e%2e", "internal", "search"], "");
  assert.equal(target?.pathname, "/%252e%252e/internal/search");
});

test("stays on the API's origin", () => {
  assert.equal(apiTarget(API, ["@evil.example", "x"], "")?.origin, API);
});
