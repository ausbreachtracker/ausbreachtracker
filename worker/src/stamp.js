// A signed time stamp carried in a hidden field of the form page. It tells
// the Worker when the page was handed out, so a form sent back within a few
// seconds (a robot, not a person) can be turned away. No cookie is needed and
// nothing is stored: the stamp is the time plus a signature made with the
// FORM_SECRET secret, so it cannot be made up.

export const MIN_SECONDS = 5;          // quicker than this is not a person
export const MAX_SECONDS = 6 * 60 * 60; // older pages ask for a fresh send

const encoder = new TextEncoder();

async function signature(secret, text) {
  const key = await crypto.subtle.importKey(
    "raw", encoder.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign"],
  );
  const bytes = new Uint8Array(await crypto.subtle.sign("HMAC", key, encoder.encode(text)));
  return [...bytes].map((byte) => byte.toString(16).padStart(2, "0")).join("");
}

export async function makeStamp(secret, nowSeconds) {
  const time = String(Math.floor(nowSeconds));
  return `${time}.${await signature(secret, time)}`;
}

/** "ok", "too-fast", "too-old" or "bad". */
export async function checkStamp(secret, stamp, nowSeconds) {
  const match = /^(\d{1,12})\.([0-9a-f]{64})$/.exec(String(stamp ?? ""));
  if (!match) return "bad";
  const expected = await signature(secret, match[1]);
  let difference = 0;
  for (let i = 0; i < expected.length; i += 1) difference |= expected.charCodeAt(i) ^ match[2].charCodeAt(i);
  if (difference !== 0) return "bad";
  const age = nowSeconds - Number(match[1]);
  if (age < MIN_SECONDS) return "too-fast";
  if (age > MAX_SECONDS) return "too-old";
  return "ok";
}
