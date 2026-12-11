import assert from "node:assert/strict";
import test from "node:test";

import {
  buildNetworkErrorMessage,
  isRemoteApiOrigin,
  mapHttpErrorMessage,
  normalizeApiBaseUrl,
  resolveCandidateApiBaseUrls,
} from "../services/api-utils.ts";

test("normalizeApiBaseUrl strips trailing slashes and blanks", () => {
  assert.equal(normalizeApiBaseUrl("https://api.atlas.dev/// "), "https://api.atlas.dev");
  assert.equal(normalizeApiBaseUrl("   "), undefined);
  assert.equal(normalizeApiBaseUrl(undefined), undefined);
});

test("isRemoteApiOrigin distinguishes local dev URLs from deployed origins", () => {
  assert.equal(isRemoteApiOrigin("http://localhost:8000"), false);
  assert.equal(isRemoteApiOrigin("http://127.0.0.1:8001"), false);
  assert.equal(isRemoteApiOrigin("https://atlas-backend.onrender.com"), true);
});

test("resolveCandidateApiBaseUrls omits localhost fallbacks in production", () => {
  assert.deepEqual(
    resolveCandidateApiBaseUrls("https://atlas-backend.onrender.com/"),
    ["https://atlas-backend.onrender.com"],
  );
  const localCandidates = resolveCandidateApiBaseUrls("http://127.0.0.1:8000");
  assert.equal(localCandidates[0], "http://127.0.0.1:8000");
  assert.ok(localCandidates.includes("http://localhost:8001"));
});

test("buildNetworkErrorMessage adapts to remote vs local environment", () => {
  const remoteMsg = buildNetworkErrorMessage("https://atlas-api.example.com", true);
  assert.ok(remoteMsg.includes("https://atlas-api.example.com"));
  assert.ok(!remoteMsg.includes("run_backend.ps1"));

  const localMsg = buildNetworkErrorMessage("http://127.0.0.1:8000", false);
  assert.ok(localMsg.includes("run_backend.ps1"));
});

test("mapHttpErrorMessage handles 401, 403, 413, 429 and explicit server errors", () => {
  assert.equal(mapHttpErrorMessage(401), "Authentication is required to perform this action.");
  assert.equal(mapHttpErrorMessage(403), "You do not have permission to perform this action.");
  assert.equal(mapHttpErrorMessage(413), "Request payload exceeds maximum allowed size.");
  assert.equal(
    mapHttpErrorMessage(429, null, 12),
    "Rate limit reached. Please wait 12 seconds before trying again.",
  );
  assert.equal(mapHttpErrorMessage(503, "Custom maintenance message"), "Custom maintenance message");
});
