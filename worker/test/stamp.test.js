import { test } from "node:test";
import assert from "node:assert/strict";
import { makeStamp, checkStamp, MIN_SECONDS, MAX_SECONDS } from "../src/stamp.js";

const T = 1_800_000_000;

test("a stamp is fine after a person's time to fill in the form", async () => {
  const stamp = await makeStamp("s", T);
  assert.equal(await checkStamp("s", stamp, T + 60), "ok");
});

test("too quick or too old is caught", async () => {
  const stamp = await makeStamp("s", T);
  assert.equal(await checkStamp("s", stamp, T + MIN_SECONDS - 1), "too-fast");
  assert.equal(await checkStamp("s", stamp, T + MAX_SECONDS + 1), "too-old");
});

test("a made-up or changed stamp is refused", async () => {
  const stamp = await makeStamp("s", T);
  assert.equal(await checkStamp("other secret", stamp, T + 60), "bad");
  assert.equal(await checkStamp("s", stamp.replace(/^\d+/, String(T - 3600)), T + 60), "bad");
  assert.equal(await checkStamp("s", "", T + 60), "bad");
  assert.equal(await checkStamp("s", null, T + 60), "bad");
});
