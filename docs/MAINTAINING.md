# Running the tracker

This is the guide for whoever looks after the tracker. Everything here can be
done on the GitHub website or in the GitHub phone app. No code is needed.

## How it fits together

- Each breach is one small file in the `entries` folder.
- People submit a breach by filling in the website form or GitHub's "Report a
  breach" issue form, or by opening a pull request that adds one file. The
  "Report form" workflow turns a report from either form into that pull request
  for them (see "Form reports" below).
- A robot (the "Tracker" workflow on the Actions tab) checks open pull requests.
  One that passes every check is merged and published with a red **UNVERIFIED**
  marker. Anything else is left open with the label `needs-review` and a comment
  saying why.
- An entry shows a green **VERIFIED** marker only when its name is listed in
  `verified.txt`. The robot adds names to that file when you do one of the two
  things under "Turning an entry green" below.
- The website is rebuilt from the `entries` folder each time something changes.
  Each rebuild also writes a page for every report, a site map page, a stats
  page, a page of the reports that came through Yotpo, an RSS feed and a sitemap
  for search engines. The page of a report that is not verified yet asks search
  engines not to list it, and the sitemap leaves it out until it is verified.

## One-time setup

Do these once, in this order.

1. **Make the repository public** (Settings, General, Danger Zone, Change
   visibility), or stay private if your GitHub plan includes Pages for private
   repositories. On the free plan, Pages only works for public repositories.
2. **Switch on Pages.** Settings, then Pages in the sidebar. Under "Build and
   deployment", under "Source", choose **GitHub Actions**.
3. **Publish once by hand.** Actions tab, choose "Tracker" on the left, press
   **Run workflow**, then the green **Run workflow** button. When it finishes,
   open Settings, Pages to find the address of the site.
4. **Switch on the protections** listed under "Settings to switch on" below.
5. **Switch on automatic running.** Settings, then "Secrets and variables" in
   the sidebar, then Actions. Open the **Variables** tab, press **New repository
   variable**, and enter the name `TRACKER_AUTORUN` and the value `on`.

Until step 5 is done, the robot does nothing by itself. Scheduled runs are still
listed on the Actions tab every 15 minutes, but their jobs are skipped. That is
expected.

To host the site on Cloudflare as well, see the next section.

## Hosting the site on Cloudflare

This is optional. Cloudflare can build the website from this repository and
host it. The robot stays on GitHub, and nothing here needs a password or key to
be kept in the repository.

Do the one-time setup above first. The GitHub workflow still publishes a copy
to GitHub Pages, and that step fails unless Pages is switched on. The site is
then at two addresses: the GitHub Pages one and the Cloudflare one.

You need a Cloudflare account. The free plan includes 3,000 build minutes a
month and runs one build at a time.

1. **Start a new Worker from the repository.** In the Cloudflare dashboard, open
   **Workers & Pages**, press **Create application** and choose **GitHub**.
   Sign in to GitHub when asked. When GitHub asks which repositories Cloudflare
   may use, choose **Only select repositories** and pick this one.
2. **Fill in the project settings.**

   | Setting | What to enter |
   | --- | --- |
   | Name | `ausbreachtracker`. It must match `name` in `wrangler.jsonc`. |
   | Git branch | `main` |
   | Build command | `python3 -m tracker.build --out _site --repo OWNER/REPO --branch main` |
   | Deploy command | `npx wrangler deploy`, which is already filled in. |
   | Root directory | Leave empty. |

   In the build command, put this repository's own name in place of
   `OWNER/REPO`, as it appears in its address on GitHub.

   Under **Build variables and secrets**, add two variables:

   | Name | Value |
   | --- | --- |
   | `PYTHONPATH` | `tools` |
   | `PYTHONSAFEPATH` | `1` |

3. **Press Save and Deploy.** Cloudflare builds the site and shows a log. In
   the log, look for the line saying how many entries were published, and the
   line "Both safety services answered and passed their own test."
4. **Build `main` only.** Open the Worker, then **Settings**, **Build**,
   **Branch control**, and untick **Enable Preview Builds**. With it ticked,
   Cloudflare also builds other branches, and a build runs the tools from the
   branch it is building.
5. **Find the address.** Open the Worker, then **Domains** (on some accounts
   it is under **Settings**, **Domains & Routes**). The address looks like
   `ausbreachtracker.YOUR-SUBDOMAIN.workers.dev`. The subdomain belongs to
   your Cloudflare account and is part of the public address. `wrangler.jsonc`
   keeps this address switched on and keeps Cloudflare's extra preview
   addresses switched off, whatever the switches on that page are set to.

From then on, Cloudflare rebuilds the site after each change to `main`.
Cloudflare's GitHub app also adds a check to commits, and may comment on pull
requests with the state of the build.

Two things differ from the GitHub Pages copy:

- Cloudflare sends the security rules in `site/_headers` with every file.
- A report's "Added" time comes from the repository's history. If Cloudflare
  builds from a copy that holds only part of the history, the builder leaves
  the "Added" line off every report, and the build log says so. The RSS feed
  then goes by the date each breach was disclosed, not the time it was added.

## Turning an entry green

Either of these marks an entry as checked by a person:

- **Add the `verified` label after the robot has accepted the entry.** Check the
  published entry against its source first, then add the label to its pull
  request.
- **Merge the pull request yourself.** Use this for a pull request the robot
  held for review. The robot then adds the `verified` label for you.

A `verified` label put on a pull request before the robot accepts it does not
count, because the submitter could change the pull request after you looked. The
robot takes such a label off when it accepts, and says so in its comment.

The green marker appears after the robot's next run, within about 15 minutes.
Press **Run workflow** on the Actions tab if you want it sooner.

To take the green marker off again, edit `verified.txt` and delete the line
with that entry's name. The robot leaves it off from then on. To turn the entry
green again, add the line back yourself.

## Reviewing a held pull request

Open the pull request and read the robot's comment.

- If the comment opens with a warning in bold about a harmful website, do not
  open that link. See "The known-bad-site check" below.
- If the entry is good, merge it. It is published as VERIFIED.
- If it is rubbish, close it.
- If the submitter needs to fix something, they can update the pull request and
  the robot checks it again.

## Form reports

The "Report a Breach" button on the site opens the website form, which is
covered under "Reports from the website form" below. That form links to GitHub's
issue form, for people with a GitHub account. When someone sends GitHub's form,
it opens an issue, and the "Report form" workflow (`tools/tracker/intake.py`)
reads the answers, writes the entry file, pushes it on a branch named
`form/issue-N` and opens a pull request as `github-actions[bot]`. The robot then checks that
pull request like any other, with the blocked list, the 24-hour rule and the
3-a-day rule applied to the person who filled in the form, and posts its
accept or hold comment on their issue as well. Merging the pull request closes
the issue.

What you may see:

- **An issue labelled `needs-fix`.** The answers could not be turned into an
  entry, usually a date in the wrong shape or a missing link. The person was
  told what to fix and asked to send the report again. Close the issue once a
  corrected report arrives, or make the entry yourself if it is worth listing.
- **An issue labelled `needs-review` with no pull request.** The account is on
  the blocked list, has sent more than 3 reports in a day, or the organisation
  is already listed for that date. Read the robot's note on the issue and
  decide. Close the issue when you are done.
- **A held pull request from the form.** Review it as under "Reviewing a held
  pull request". The person cannot change this pull request themselves (one from
  the website form can be changed with an edit code, see below), so fix the file
  on its branch yourself if it is nearly right, then merge. Closing the pull
  request without merging closes the issue as well, with a note pointing at
  the pull request, so put your reason on the pull request.
- **A pull request that says "This may be the same breach as #N".** An earlier
  pull request that is still open uses the same link, or names the same
  organisation within 7 days. Compare the two, merge the better one and close
  the other.
- **An issue titled "Mistake: ..." or "Update: ..."**, about a report that is
  already listed. See "Mistakes and updates" below.
- **Any other issue that is not a report.** The workflow leaves those alone.

The form makes people say what information was leaked. Someone who chooses
"The notice or article doesn't say" gets an entry with an empty list, which
waits for you like a hand-made one would.

The workflow turns reports into pull requests only while `TRACKER_AUTORUN` is
`on`, like the robot. A form report sent while it is off stays an ordinary
issue; opening and closing it again does not re-run the workflow, so make such
an entry yourself. Closing a form pull request closes its issue whatever the
switch says.

### Reports from the website form

The website form at report.ausbreachtracker.com (code in `worker/`) is for
people without a GitHub account. It asks the same questions and opens the same
kind of issue, as the tracker's own GitHub App, so the "Report form" workflow
turns it into a pull request in the same way. What is different:

- The issue and the pull request name no person. The pull request says it came
  from the website form.
- The form warns people before they send when the same breach is already on the
  tracker or waiting in an open form report. They can still send it.
- The blocked list and the per-account limits do not apply, because there is
  no account. Instead, at most `max_reports_per_day` website reports in a day
  (under `website_form` in `config/settings.json`) become pull requests. Any
  more are labelled `needs-review` and wait for you, with no pull request.
- The robot still runs every check, then always holds the pull request for a
  person with the note "This report was sent through the website form, without
  a GitHub account". Review it like any held form report and merge it if it is
  right.
- The person who sent it can change it with an edit code until you merge it,
  close it or change its wording. The robot comments on the pull request each
  time, so check it again before merging. See "Edit codes" in
  [WEBSITE-FORM.md](WEBSITE-FORM.md).

`app_login` under `website_form` must be the GitHub App's name as GitHub shows
it on the issues it opens, ending in `[bot]`. Only issues opened by that App,
as a robot account, are treated as website reports.

### Mistakes and updates

Every report has a **Report a mistake or update** link, which opens
report.ausbreachtracker.com/update. What people send there becomes an issue
titled "Mistake: ..." or "Update: ...", with a link to the report it is about.
New information always comes with a public link. A mistake may not.

- Nothing changes by itself. The workflow and the robot leave these issues
  alone, and there is no pull request at first.
- Change the entry as under "Correct an entry" or "Add new information to an
  entry" in "Everyday jobs" below, after checking the source. Put `Closes #N` in
  the pull request, with the issue's number, and merging it closes the issue.
- If the source doesn't support it, close the issue and say why there.
- These have a daily limit of their own, so they never use up the one for new
  reports. See "Changing things" in [WEBSITE-FORM.md](WEBSITE-FORM.md).

## Everyday jobs

| Job | How |
| --- | --- |
| Remove an entry | Delete its file from the `entries` folder. |
| Correct an entry | Edit its file in the `entries` folder. If the date or organisation changes, rename the file to match. In the same change, put the new name in place of the old one in `verified.txt`, and rename the entry's file in `notices` if it has one. Otherwise the report loses its green marker and the wording of its notice. |
| Add new information to an entry | Edit its file in the `entries` folder, and add a line under `disclosed` with today's date, such as `"updated": "2026-12-22",`. The RSS feed then lists the report again as an update. If the line is already there, change its date. Leave the line alone when you only correct a mistake. |
| Trust another news site | Add its website name on a new line in `config/trusted-sources.txt`. |
| Stop trusting a site | Delete its line from `config/trusted-sources.txt`. |
| Stop a spammer | Add their GitHub username on a new line in `config/blocked-users.txt`. Their submissions then always wait for you, and the robot does not even download them. |
| Hold names that contain a certain word | Add the word on a new line in `config/crude-words.txt`. To stop holding names for a word, delete its line. |
| Pause the robot | Change the `TRACKER_AUTORUN` variable to `off`. This also pauses the "Report form" workflow. |
| Change the site title | Edit `title` or `tagline` in `config/settings.json`. |
| Change the site's address | Edit `url` in `config/settings.json`. It must be the full `https` address, ending in `/`. The feed, the sitemap and link previews use it, and are left out without it. |
| Change the advice link | Edit `advice_link` in `config/settings.json`. It needs a short `label` and an `https` `url`. Delete `advice_link` to take the link off the page. |
| Stop the privacy law counter | Delete `law_counter` under `stats_page` in `config/settings.json`. The stats page then leaves the counter out. Do this once the bill is introduced to Parliament, because the page says it hasn't been. |
| Change the well-known names on the stats page | Edit `well_known_names` under `stats_page` in `config/settings.json`. A name comes off the page by itself once a report's organisation, parent or supplier includes it, or anything in its `also` list, such as its owner, a sister brand or another spelling. |
| Show what a notice said | See "Adding the wording of a notice" below. |
| Change the limits | Edit the numbers under `limits` in `config/settings.json`. |
| Change the website form's daily limit | Edit `max_reports_per_day` under `website_form` in `config/settings.json`. |

Changes you make to `main` are published within a minute or two when automatic
running is on.

## Adding the wording of a notice

A report can show the wording the organisation sent to the people affected,
folded away under "What the notice said". Only you can add it. The robot never
merges a pull request that adds one.

1. Copy the wording into a plain text file. Never upload the email itself, a
   PDF of it or a screenshot.
2. Take out every personal detail: names, email addresses, links, website
   addresses, and any account, order or reference number. Leave a note in
   square brackets where something came out, such as `[name removed]` or
   `[web address removed]`. Drop the unsubscribe lines and the footer.
3. Save the file in the `notices` folder with the same name as the entry,
   ending in `.txt`. For `entries/2026-01-31-example-shop.json` that is
   `notices/2026-01-31-example-shop.txt`.

The wording is shown only while the entry is verified. As a safety net, the
site builder leaves out any notice that contains an @ sign or a web address, is
over 6,000 bytes, or has no entry with the same name. Each one left out is
listed on the run's summary page, marked NOTICE LEFT OUT. The safety net cannot
recognise a name or a phone number, so read the file again before you save it.

To take the wording off again, delete the file.

## What the robot checks before accepting

Before it downloads anything:

- The submitter is an ordinary user account and is not on the blocked list.
- GitHub's own summary of the pull request says it is one changed file, with no
  deletions, at most 200 added lines and at most 20 commits.

Form of the submission:

- The pull request adds exactly one new file in `entries` and touches nothing
  else. A pull request that changes any other file is never merged by the robot.
- The file is an ordinary text file under 4 KB, and valid JSON.
- Only the known fields are present. A submission cannot mark itself verified.
- Names use plain letters, numbers and simple punctuation, with no web
  addresses, code or line breaks.
- No name in the entry (organisation, parent company or third party) contains
  a word or phrase listed in `config/crude-words.txt`. Only whole words count,
  so a listed word inside a longer word does not hold a name. A real
  organisation whose name happens to contain one waits for you.
- The sector and the kinds of data exposed come from the fixed lists in
  `config/settings.json`.
- The entry lists at least one kind of data exposed. One that lists none waits
  for a person, because the robot cannot tell an outage from a hack or a leak.
  The robot does not compare the list with the article.
- The date is real and not in the future, and the file name matches the date
  and organisation.

Sources:

- One to four links, all `https`, with no @ sign in them, all on websites in
  `config/trusted-sources.txt`. The report forms take up to three.
- Each link is a plain article address. A link with a question mark in it, or
  one that points to a search page, waits for a person. A search page repeats
  whatever was searched for, so it could make any organisation look reported.
- The robot opens each link once. It obeys the website's robots.txt, refuses
  any redirect to a website that is not on the trusted list, and reads at most
  2 MB.
- Each page must name the organisation close to a word about a breach: either
  the name is in the page title and a breach word is somewhere on the page, or
  the name sits within about 400 characters of a breach word in the text. The
  breach words are listed under `breach_keywords` in `config/settings.json`.
- A parent company or third party given in the entry must appear on a source
  page close to the organisation's name: either both are in the page title, or
  they sit within about 400 characters of each other in the text. A name that
  only appears somewhere else on the page, such as in a list of other stories,
  does not count.
- If a page states the day it was published, the disclosed date in the entry
  may not be later than that day, with one day's leeway for time zones. This
  stops an old article being used to report a breach as if it were new.

Duplicates and spam:

- No existing entry uses the same link, or has the same organisation within
  7 days.
- No earlier pull request that is still open does either. Strangers' drafts do
  not count. The robot reads at most 30 open pull requests a run for this, the
  newest first.
- No entry with the same file name was published before and later removed.
  Otherwise a removed entry could be put back with different contents.
- The submitting account is at least 24 hours old.
- The same account has sent no more than 3 submissions in the last day,
  counting this one.
- No more than 30 entries are accepted automatically in any 24 hours. Past that,
  good submissions simply wait and are accepted later. The count is taken from
  the history of `main`, which nobody outside can change.

Three more protections apply on the website itself:

- The free-text summary of an entry is only shown once the entry is verified.
- The wording of a notice is only shown once the entry is verified, and never
  when it contains an @ sign or a web address.
- The page shows every entry as plain text and only draws `https` links.

## What the robot cannot judge

The robot confirms that a trusted page mentions the organisation near words
about a breach, and that the page is not older than the entry's date when the
page states its date. It cannot tell:

- whether the details in the entry match the article
- whether the name is the organisation the article is about, or only a word
  that happens to appear in it
- whether the words on the page were written by the news site or by a member of
  the public, on a site that shows readers' comments
- how old a page is, when the page does not state its date in a form the robot
  can read

That is what the red UNVERIFIED marker is for.

## The known-bad-site check

Two free public services keep lists of websites known for malware or phishing:
Cloudflare (1.1.1.1 for Families) and Quad9. The tracker asks both about every
website it links to. Only the website name is sent, never the full link.

**When the robot sets a submission aside**, it looks up the websites the
submission links to. If either service lists one as harmful, the robot's
comment opens with a warning in bold. Do not open that link. If the check could
not be completed, the comment says so.

**When the website is built**, every link is looked up again:

- A link is published only when both services answered and neither lists its
  website.
- A link to a listed website is left out. An entry left with no link at all is
  left out as well. This applies to verified entries too.
- Each time, both services are first asked about their own test website, which
  they must refuse. If a service does not answer, or fails that test, the build
  stops with an error. Nothing is published and the website stays as it was.

The advice link set in `config/settings.json` is looked up the same way, and
left off the page unless both services clear its website.

Links left out are listed on the run's summary page (Actions tab, then open the
run), marked LINK LEFT OUT, ENTRY LEFT OUT or ADVICE LINK LEFT OUT.

**If a build stops**, the run shows as failed and its summary says which service
was not working. Nothing is lost. Press **Run workflow** on the Actions tab
later to try again. New entries appear once a build succeeds.

**What it cannot do.** It only knows websites that have already been reported to
those two services, so a brand-new harmful website passes. It judges the
website name, not the page, so it cannot see a harmful page on an otherwise
ordinary website.

## Keeping it safe

### What is already built in

- Code from a pull request is never run. Submitted files are only read as data,
  by tools that always come from `main`.
- The text of a form report is handed to the "Report form" workflow through
  the environment, never on a command line, and is only read as data. The
  workflow checks out `main` only, and can do nothing but push one entry file
  on a `form/` branch, open a pull request, and label, comment on and close
  issues.
- The robot treats a pull request as a form report only when all three hold:
  it was opened by `github-actions[bot]`, its branch is in this repository and
  named `form/issue-N`, and its text carries the workflow's hidden line naming
  the same issue and the submitter. For a report from the website form, the line
  says "website" instead of naming a submitter. Nobody outside can open a pull
  request as that account or edit one, and a copy of the line in someone's own
  pull request changes nothing: they are still checked as themselves.
- The robot can only merge a pull request that adds one valid entry file. It
  cannot merge a change to the tools, the website, the settings or the
  workflow. Those always need a person.
- The robot only runs the code in the `tools` folder on `main`. A file placed
  anywhere else cannot be picked up and run by it.
- Each pull request has 60 seconds to download. One that cannot be downloaded
  or read is set aside with a note and is not tried again unless it changes.
- The robot always reads the newest open pull requests, and handles new ones
  before ones already set aside. Drafts are never published. A draft only
  gets the duplicate check, with a comment if it may repeat a published entry:
  at most 20 drafts a run, after everything else, a maintainer's first. Each
  run settles at most 50 new pull requests, opens at most 150, and stops
  starting new work after 9 minutes. A backlog cannot hide a real submission.
- The robot checks any one pull request at most 5 times, comments on a draft
  at most 5 times, and stops altogether on one with 100 or more comments. It
  cannot be made to post comments without end.
- Only the robot's own comments tell it what it has already checked. Copying
  its hidden marker into a comment does nothing.
- The website is built only from real files in the `site` folder. A link to a
  file somewhere else is never published.
- The website loads nothing from other websites, and refuses to show itself
  inside a frame on someone else's page.
- The repository holds no passwords or keys, and nothing in it needs any. Do not
  add secrets to the repository settings. The website form needs three secrets,
  which are kept in its Worker's settings on Cloudflare (see
  [WEBSITE-FORM.md](WEBSITE-FORM.md)).

### Settings to switch on

These live in GitHub's settings, so they are yours to switch on. GitHub only
offers them once the repository is public (on the free plan).

1. **Protect `main` from being rewritten or deleted.** Settings, then find
   **Rulesets** in the sidebar under "Code, planning, and automation". Press
   **New ruleset**, then **New branch ruleset**. Give it a name, change
   **Disabled** to **Active**, and under "Target branches" press **Add a
   target** so that it covers `main`. Leave **Restrict deletions** and **Block
   force pushes** ticked, then press **Create**. Do not tick "Require a pull
   request before merging". That rule wants every change to `main` to come
   through a pull request, and the robot saves the verified list straight to
   `main`.
2. **Let people report security problems privately.** Settings, then **Advanced
   Security** in the sidebar under "Security and quality", then **Enable**
   beside "Private vulnerability reporting". This is what `SECURITY.md` points
   people to.
3. **Cap open pull requests per person.** Settings, then **Moderation options**,
   then **Interaction limits**. Under "Pull request limits", choose the most
   open pull requests someone without write access may have at once, and tick
   **Count draft pull requests toward the limit**.

### If someone floods the tracker

Use these in order, stopping when the flood stops.

1. Add the account to `config/blocked-users.txt`.
2. Settings, **Moderation options**, **Interaction limits**. Under "Temporary
   interaction limits", press **Enable** beside "Limit to existing users" or
   "Limit to prior contributors" and pick how long.
3. Change the `TRACKER_AUTORUN` variable to `off`. The site stays up. Nothing new
   is accepted until you switch it back on.

If the flood comes through the website form, step 1 does not help, because
there is no account to block. The form limits itself to 3 sends a minute from
one connection and `max_reports_per_day` reports a day in total. Step 3 stops
its reports becoming pull requests, but they still arrive as issues. To stop
them altogether, see "Turning the form off" in
[WEBSITE-FORM.md](WEBSITE-FORM.md).

### Only a person can stop these

- **A bad change you merge yourself.** Read any pull request that touches
  anything outside `entries` before merging it, above all `.github`, `tools`,
  `site` and `config`. Adding a website to `config/trusted-sources.txt` lets the
  robot accept links from it.
- **A wrong entry backed by a real article.** The robot cannot tell. Check the
  entry before adding `verified`.
- **Someone getting into your GitHub account.** They would control everything.
  Keep two-factor sign-in on.
- **Things done under your account count as you.** Anything that merges an entry
  pull request or adds `verified` while signed in as you turns the entry green,
  whoever or whatever pressed the button.

## Files

| Path | What it is |
| --- | --- |
| `entries/` | One file per breach. |
| `verified.txt` | Names of entries a person has checked. |
| `notices/` | The wording of an organisation's notice, one text file per entry, with personal details taken out. Added by a maintainer only. |
| `config/trusted-sources.txt` | Websites the robot will accept links from. |
| `config/blocked-users.txt` | Accounts the robot never accepts from. |
| `config/crude-words.txt` | Words that make a submission wait for a person when one of its names contains them. |
| `config/settings.json` | Site title and address, advice link, sectors, data types, the stats page's privacy law counter and well-known names, breach words, limits, and the website form's GitHub App name and daily limit. |
| `site/` | The main web page, and `preview.png`, the picture shown in link previews. `site/fonts/` holds the Overpass typeface and its licence. The report pages, the site map page, the stats page, the Yotpo page, the feed and the sitemap are written by the site builder. |
| `site/_headers` | For hosting on Cloudflare: the security rules Cloudflare sends with every file. They repeat the rules inside `site/index.html`. |
| `wrangler.jsonc` | For hosting on Cloudflare: the name of the site there, and which folder holds the built website. |
| `tools/tracker/` | The robot and the site builder. Python, with nothing to install. The known-bad-site check also uses the `curl` program. |
| `tools/tests/` | Checks for the tools. |
| `.github/workflows/tracker.yml` | Tells GitHub when to run the robot. |
| `.github/workflows/report-form.yml` | Tells GitHub to turn a form report into a pull request when it arrives, to update that pull request when the sender edits a website report, and to close its issue if that pull request is closed without being merged. |
| `SECURITY.md` | How to report a security problem privately. |
| `worker/` | The website report form, a Cloudflare Worker of its own. How it works and how to set it up: [WEBSITE-FORM.md](WEBSITE-FORM.md). |

## For anyone working on the tools

From the repository folder:

```
cd tools
python3 -m unittest discover -s tests -t .
```

The website form has its own tests, run with Node:

```
cd worker
npm test
```

To see what the robot would decide without changing anything:

```
PYTHONPATH=tools python3 -m tracker.sweep --repo OWNER/REPO --dry-run
```
