# The website report form

The form at report.ausbreachtracker.com lets people report a breach without a
GitHub account. It is a small Cloudflare Worker, separate from the website,
with its code in `worker/`.

## How it works

1. The Worker shows the form. It asks the same questions as GitHub's
   "Report a breach" form, with no name, email or login.
2. When someone presses **Send report**, the Worker checks the answers and
   shows any mistakes on the page. It also turns away robots and floods:
   - a hidden field that people never see but simple robots fill in,
   - a form sent within 5 seconds of the page loading,
   - more than 3 sends a minute from one connection, and
   - more than 30 website reports in a day, all together.
3. The Worker looks for the same breach among the reports on the tracker and
   the form reports still open on GitHub: one with the same link, or the same
   organisation within 7 days. If it finds one, it shows "This may already be
   reported" with a link, and sends nothing until the person presses **Send
   anyway**. It can't see entries in pull requests that didn't come from a form,
   but the robot compares with those later. If the tracker can't be read at that
   moment, only the open reports are compared.
4. The Worker opens a public GitHub issue with the answers, signed in as the
   tracker's own GitHub App. The App can only read and write issues on this
   repository, nothing else.
5. The visitor sees a link to the issue, where the robot will reply. Reading
   it needs no account. They also see an edit code, once (see "Edit codes"
   below).
6. From the issue onwards, the report goes through the same steps as one from
   GitHub's form. The "Report form" workflow turns it into a pull request, and
   the robot checks it and holds it for a person. See "Reports from the website
   form" in [MAINTAINING.md](MAINTAINING.md).

Nothing about the visitor is kept: the form sets no cookies, Cloudflare's
request logs are switched off for this Worker (`observability` in
`worker/wrangler.jsonc`), and the issue holds only the answers and a
fingerprint of the edit code. The visitor's IP address is not part of the
report. Cloudflare does see it, as any website's host does: it counts sends from
each connection with it, and its dashboard may list addresses.

## Edit codes

A person can change a website report while it waits, at
report.ausbreachtracker.com/edit, with the code they were shown when they sent
it.

- **The code is random and is not kept.** The issue holds a SHA-256 fingerprint
  of it, in a hidden line. That can check a code, but nobody can get the code
  back from it. A lost code can't be looked up or made again. The person has to
  send a new report.
- **Saving rewrites the issue.** The "Report form" workflow then puts the new
  answers in the pull request and leaves a comment there, so you know to check
  it again. The robot checks it again too. GitHub keeps the earlier text in the
  issue's edit history, which anyone can read.
- **A code stops working** when the issue is closed, which happens when the
  report is merged or its pull request is closed; when anyone else pushes a
  change to the pull request; or after 10 edits. In the last two cases the issue
  is labelled `editing-closed`. Remove that label only if the pull request holds
  no changes but the robot's own. To stop edits to a report yourself, add it.
- **An edit that can't be added** to the pull request leaves the pull request as
  it was, and the robot says why on the issue.
- Reports sent before edit codes existed have none.

## Mistakes and updates

report.ausbreachtracker.com/update is for mistakes in, and new information
about, a report that is already on the tracker. Each report links to it with its
own name in the address (`?report=2026-01-31-example-shop`), which fills in which
one it is. Without that, people pick from a list, read from the tracker's
`data.json`.

- It asks whether it's a mistake or new information, what should change, for up
  to three links, and which kinds of data to add. New information needs a link.
- It has the same protections as the report form, and a daily limit of its own.
- The Worker opens an issue titled "Mistake: ..." or "Update: ...". The "Report
  form" workflow leaves it alone, so it waits for someone to act on it. See
  "Mistakes and updates" in [MAINTAINING.md](MAINTAINING.md).
- There is no edit code. Someone with more to add can send another.
- If the tracker can't be read at that moment, the page says so and asks people
  to try again.

## Setting it up

This is done once, in two dashboards. It needs the robot change that
recognises website reports (in `tools/tracker/intake.py`) to be on `main`
first.

### 1. Make the GitHub App

1. Signed in to GitHub as the account that owns this repository, open
   **Settings**, then **Developer settings**, **GitHub Apps**, and press
   **New GitHub App**.
2. Fill in:

   | Setting | What to enter |
   | --- | --- |
   | GitHub App name | `ausbreachtracker-form` |
   | Homepage URL | `https://ausbreachtracker.com/` |
   | Webhook | Untick **Active**. The App needs no webhook. |
   | Repository permissions | **Issues**: **Read and write**. Leave every other permission as **No access**. |
   | Where can this GitHub App be installed? | **Only on this account** |

3. Press **Create GitHub App**. On the page that opens, note the **App ID**.
4. On the same page, under **Private keys**, press **Generate a private key**.
   Your browser downloads a `.pem` file. Keep it private, and delete it from
   your computer once step 3 below is done.
5. In the menu on the left, press **Install App**, then **Install** next to the
   account. Choose **Only select repositories**, pick this repository, and
   press **Install**.

If GitHub would not accept the name `ausbreachtracker-form`, the App's name on
issues will be different. Then change `app_login` under `website_form` in
`config/settings.json` and `APP_LOGIN` in `worker/wrangler.jsonc` to the new
name followed by `[bot]`.

### 2. Make the Worker

1. In the Cloudflare dashboard, open **Workers & Pages**, press **Create
   application** and choose **GitHub**. Pick this repository.
2. Fill in:

   | Setting | What to enter |
   | --- | --- |
   | Name | `ausbreachtracker-report`. It must match `name` in `worker/wrangler.jsonc`. |
   | Git branch | `main` |
   | Build command | Leave empty. |
   | Deploy command | `npx wrangler deploy`, which is already filled in. |
   | Root directory | `worker` |

3. Press **Save and Deploy**. The deploy also sets up
   report.ausbreachtracker.com: Cloudflare makes its DNS record and
   certificate. This only works if no DNS record for `report` exists yet.
4. **Build `main` only.** Open the Worker, then **Settings**, **Build**,
   **Branch control**, and untick **Enable Preview Builds**.

### 3. Give the Worker its secrets

Open the Worker, then **Settings**, **Variables and Secrets**. Add three, each
of type **Secret**:

| Name | Value |
| --- | --- |
| `GITHUB_APP_ID` | The App ID from step 1. |
| `GITHUB_APP_PRIVATE_KEY` | Everything in the `.pem` file, from `-----BEGIN RSA PRIVATE KEY-----` to `-----END RSA PRIVATE KEY-----`. |
| `FORM_SECRET` | A long random password that is used nowhere else, for example one made by a password manager. |

Then delete the `.pem` file from your computer.

### 4. Try it

1. Open https://report.ausbreachtracker.com/ and send a report about a real
   breach that isn't listed yet.
2. The thank-you page should show a link to a new issue opened by
   `ausbreachtracker-form`.
3. Within a minute or two, the "Report form" workflow should open a pull
   request from it. Within about 15 minutes, the robot should hold that pull
   request with the note that it came from the website form.

## Changing things

- **The daily limit**: change `DAILY_LIMIT` in `worker/wrangler.jsonc` and
  `max_reports_per_day` under `website_form` in `config/settings.json`, to the
  same number.
- **The daily limit for mistakes and updates**: change `UPDATES_DAILY_LIMIT` in
  `worker/wrangler.jsonc`.
- **How close two dates can be to count as the same breach**: change
  `WINDOW_DAYS` in `worker/src/duplicates.js` and `duplicate_window_days` under
  `limits` in `config/settings.json`, to the same number.
- **How many times a report can be edited**: change `MAX_EDITS` in
  `tools/tracker/intake.py`, and the number in the `closed` message in
  `worker/src/index.js`, in `codeNote` in `worker/src/page.js` and in
  `README.md`.
- **The questions**: the questions and their choices must be word for word the
  same in `.github/ISSUE_TEMPLATE/report-a-breach.yml`,
  `worker/src/questions.js` and `tools/tracker/intake.py`. Change all three. The
  one exception is the kinds of organisation: `intake.py` reads only the word in
  brackets at the end of each. The tests check that they match. The questions on
  the mistakes and updates page are only in `worker/src/questions.js`, except
  that `UPDATE_QUESTION` in `intake.py` must match its `kind` question.
- **Turning the form off**: in the Cloudflare dashboard, open the Worker, then
  **Settings**, **Domains & Routes**, and remove report.ausbreachtracker.com.
  To stop it sending anything at once, delete the `GITHUB_APP_PRIVATE_KEY`
  secret or uninstall the GitHub App.
- **A key that may have leaked**: in the App's settings, generate a new
  private key, put it in the Worker's secret, then delete the old key there.

## Tests

`cd worker && npm test` runs the Worker's tests with Node's own test runner
(tested with Node 22; nothing to install). `worker/test/sample-issue.md` is the
issue text the report form writes, and `sample-update.md` is the one the
mistakes and updates page writes. The Worker's tests check that each is written
exactly so. `tools/tests/test_intake.py` checks that `intake.py` reads the first
and leaves the second alone.
