// Shared bits for the Worker's tests. All organisations and links are made up.
import { generateKeyPairSync } from "node:crypto";

export const NOW = Date.parse("2026-12-18T03:00:00Z");
export const SECRET = "test-secret";

export const { privateKey: PRIVATE_PEM, publicKey: PUBLIC_KEY } = generateKeyPairSync("rsa", {
  modulusLength: 2048,
  privateKeyEncoding: { type: "pkcs1", format: "pem" },
  publicKeyEncoding: { type: "spki", format: "pem" },
});

export const GOOD = {
  organisation: "Sample Widgets",
  sector: "Shops and online stores (retail)",
  disclosed: "2026-12-17",
  sources: "https://www.abc.net.au/news/2026-12-17/sample-widgets-breach/1",
  data_exposed: ["Names", "Email addresses"],
  privacy: "yes",
};

/** A FormData from plain answers. Lists become repeated fields, like ticked boxes. */
export function formData(answers) {
  const form = new FormData();
  for (const [name, value] of Object.entries(answers)) {
    for (const item of Array.isArray(value) ? value : [value]) form.append(name, item);
  }
  return form;
}

export function env(overrides = {}) {
  return {
    FORM_SECRET: SECRET,
    GITHUB_REPO: "owner/tracker",
    GITHUB_APP_ID: "12345",
    GITHUB_APP_PRIVATE_KEY: PRIVATE_PEM,
    APP_LOGIN: "ausbreachtracker-form[bot]",
    DAILY_LIMIT: "10",
    UPDATES_DAILY_LIMIT: "10",
    RATE_LIMITER: { limit: async () => ({ success: true }) },
    ...overrides,
  };
}

/** A stand-in for GitHub's API, and for the tracker's own data, that records each call. */
export function fakeGitHub({ recent = [], open = [], entries = [], issues = {}, fail = false } = {}) {
  const calls = [];
  const fetcher = async (url, init = {}) => {
    calls.push({ url, method: init.method || "GET", headers: init.headers, body: init.body });
    if (url === "https://ausbreachtracker.com/data.json") {
      return entries === null ? new Response("no", { status: 503 }) : Response.json({ entries });
    }
    if (fail) return new Response("{}", { status: 500 });
    if (url.endsWith("/installation")) return Response.json({ id: 678 });
    if (url.endsWith("/access_tokens")) return Response.json({ token: "installation-token" });
    if (url.includes("/issues?state=open")) return Response.json(open);
    if (url.includes("/issues?")) return Response.json(recent);
    const one = /\/issues\/(\d+)$/.exec(url);
    if (one && issues[one[1]]) {
      if (init.method === "PATCH") Object.assign(issues[one[1]], JSON.parse(init.body));
      return Response.json(issues[one[1]]);
    }
    if (url.endsWith("/issues")) {
      return Response.json({ number: 123, html_url: "https://github.com/owner/tracker/issues/123" });
    }
    return new Response("{}", { status: 404 });
  };
  return { calls, fetcher };
}
