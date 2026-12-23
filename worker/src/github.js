// Talks to GitHub as the tracker's own GitHub App ("ausbreachtracker-form").
//
// The App can only read and write issues on the tracker's repository, so the
// key the Worker holds cannot change code or entries. Each send:
//   1. signs a short-lived token with the App's private key,
//   2. looks up where the App is installed on the repository, and swaps the
//      token for an installation token that lasts up to an hour,
//   3. counts the App's issues in the last day, reads the open ones to look for
//      the same breach, and opens the new issue.
// Changing a report with an edit code reads that one issue and rewrites its text.
// Nothing about the person sending the report is passed to GitHub.

const API = "https://api.github.com";
const USER_AGENT = "ausbreachtracker-form";

export class GitHubError extends Error {
  constructor(message, status = 0) {
    super(message);
    this.status = status;
  }
}

const encoder = new TextEncoder();

function base64url(bytes) {
  let text = "";
  for (const byte of bytes) text += String.fromCharCode(byte);
  return btoa(text).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function derLength(length) {
  if (length < 0x80) return [length];
  const bytes = [];
  for (let rest = length; rest > 0; rest >>= 8) bytes.unshift(rest & 0xff);
  return [0x80 | bytes.length, ...bytes];
}

function der(tag, content) {
  return [tag, ...derLength(content.length), ...content];
}

/**
 * The private key as GitHub hands it over, as bytes WebCrypto can read.
 * GitHub's key file is "BEGIN RSA PRIVATE KEY" (PKCS#1); WebCrypto only reads
 * PKCS#8, so a PKCS#1 key is wrapped in the few bytes PKCS#8 adds. A key that
 * is already PKCS#8 ("BEGIN PRIVATE KEY") is used as it is.
 */
export function pkcs8FromPem(pem) {
  const text = String(pem).trim();
  const pkcs1 = text.includes("BEGIN RSA PRIVATE KEY");
  const body = text.replace(/-----(BEGIN|END)[A-Z ]+-----/g, "").replace(/\s+/g, "");
  const raw = Uint8Array.from(atob(body), (ch) => ch.charCodeAt(0));
  if (!pkcs1) return raw;
  const version = [0x02, 0x01, 0x00];
  const rsaEncryption = [0x30, 0x0d, 0x06, 0x09, 0x2a, 0x86, 0x48, 0x86, 0xf7, 0x0d, 0x01, 0x01, 0x01, 0x05, 0x00];
  return Uint8Array.from(der(0x30, [...version, ...rsaEncryption, ...der(0x04, [...raw])]));
}

/** A token that proves to GitHub this is the App. It lasts 9 minutes. */
export async function appToken(appId, pem, nowSeconds) {
  const key = await crypto.subtle.importKey(
    "pkcs8", pkcs8FromPem(pem), { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" }, false, ["sign"],
  );
  const header = base64url(encoder.encode(JSON.stringify({ alg: "RS256", typ: "JWT" })));
  const now = Math.floor(nowSeconds);
  const claims = base64url(encoder.encode(JSON.stringify({ iat: now - 60, exp: now + 540, iss: String(appId) })));
  const signed = new Uint8Array(await crypto.subtle.sign("RSASSA-PKCS1-v1_5", key, encoder.encode(`${header}.${claims}`)));
  return `${header}.${claims}.${base64url(signed)}`;
}

async function call(fetcher, path, token, method = "GET", body = undefined) {
  const response = await fetcher(`${API}${path}`, {
    method,
    headers: {
      Accept: "application/vnd.github+json",
      Authorization: `Bearer ${token}`,
      "User-Agent": USER_AGENT,
      "X-GitHub-Api-Version": "2022-11-28",
      ...(body ? { "Content-Type": "application/json" } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!response.ok) throw new GitHubError(`${method} ${path}: ${response.status}`, response.status);
  return response.json();
}

export class GitHub {
  /** `env` holds GITHUB_REPO, GITHUB_APP_ID and GITHUB_APP_PRIVATE_KEY. */
  constructor(env, fetcher = fetch, nowSeconds = Date.now() / 1000) {
    this.env = env;
    this.fetcher = fetcher;
    this.now = nowSeconds;
    this.token = null;
  }

  async installationToken() {
    if (!this.token) {
      const jwt = await appToken(this.env.GITHUB_APP_ID, this.env.GITHUB_APP_PRIVATE_KEY, this.now);
      const installation = await call(this.fetcher, `/repos/${this.env.GITHUB_REPO}/installation`, jwt);
      const id = encodeURIComponent(String(installation.id));
      const result = await call(this.fetcher, `/app/installations/${id}/access_tokens`, jwt, "POST");
      this.token = result.token;
    }
    return this.token;
  }

  /** How many issues `login` opened in the last 24 hours (one page of 100 recent
   *  issues). `counts` picks which ones, from their text. */
  async issuesInLastDay(login, counts) {
    const since = new Date((this.now - 24 * 60 * 60) * 1000).toISOString().replace(/\.\d{3}Z$/, "Z");
    const items = await call(
      this.fetcher,
      `/repos/${this.env.GITHUB_REPO}/issues?state=all&since=${since}&sort=created&direction=desc&per_page=100`,
      await this.installationToken(),
    );
    return items.filter((item) => !item.pull_request
      && String(item.user?.login ?? "").toLowerCase() === login.toLowerCase()
      && String(item.created_at ?? "") >= since
      && counts(item.body)).length;
  }

  /** The open issues, newest first (one page of 100). */
  async openIssues() {
    const items = await call(
      this.fetcher,
      `/repos/${this.env.GITHUB_REPO}/issues?state=open&sort=created&direction=desc&per_page=100`,
      await this.installationToken(),
    );
    return items.filter((item) => !item.pull_request);
  }

  /** One issue. */
  async issue(number) {
    return call(this.fetcher, `/repos/${this.env.GITHUB_REPO}/issues/${number}`, await this.installationToken());
  }

  /** Replace an issue's title and text. */
  async updateIssue(number, title, body) {
    await call(this.fetcher, `/repos/${this.env.GITHUB_REPO}/issues/${number}`,
      await this.installationToken(), "PATCH", { title, body });
  }

  /** Open the issue. Returns { number, url }. */
  async openIssue(title, body) {
    const issue = await call(this.fetcher, `/repos/${this.env.GITHUB_REPO}/issues`,
      await this.installationToken(), "POST", { title, body });
    return { number: issue.number, url: issue.html_url };
  }
}
