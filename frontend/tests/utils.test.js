import assert from "node:assert/strict";
import test from "node:test";

import { githubBranch, normalizeGithubUrl } from "../src/lib/utils.js";

test("normalizes a GitHub branch URL without dropping the branch", () => {
  assert.equal(
    normalizeGithubUrl(
      "https://github.com/farhansyedAli/CodeSense/tree/prototype_1"
    ),
    "https://github.com/farhansyedAli/CodeSense/tree/prototype_1"
  );
});

test("normalizes repository URLs and preserves encoded slash branches", () => {
  assert.equal(
    normalizeGithubUrl("owner/repo.git"),
    "https://github.com/owner/repo"
  );
  assert.equal(
    normalizeGithubUrl("github.com/owner/repo/tree/feature%2Fsearch"),
    "https://github.com/owner/repo/tree/feature%2Fsearch"
  );
});

test("extracts branch names for display, including encoded slashes", () => {
  assert.equal(
    githubBranch("https://github.com/owner/repo/tree/prototype_1"),
    "prototype_1"
  );
  assert.equal(
    githubBranch("https://github.com/owner/repo/tree/feature%2Fsearch"),
    "feature/search"
  );
  assert.equal(githubBranch("https://github.com/owner/repo"), null);
});

test("rejects GitHub paths that are not repository or branch-root URLs", () => {
  assert.equal(
    normalizeGithubUrl("https://github.com/owner/repo/tree/main/src"),
    null
  );
});
