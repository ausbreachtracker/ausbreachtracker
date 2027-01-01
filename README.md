<p align="center">
  <img src="docs/logo.png" width="160" height="160" alt="Logo: a shield with a castle battlement along the top, cracked in two, with a seven-pointed star">
</p>

<h1 align="center">Australian Breach Tracker</h1>

<p align="center">
  <strong>A crowdsourced list of hacks and data leaks affecting Australians, newest first.</strong>
</p>

> [!NOTE]
> The tracker is new and is run by one volunteer. A report marked UNVERIFIED has passed the automatic checks but has
> not yet been checked by a person. Open the linked source before you rely on any report.

### Contents

- [What is this?](#what-is-this)
- [What you can do](#what-you-can-do)
- [How it works](#how-it-works)
- [Where the reports come from](#where-the-reports-come-from)
  - [Reporting a breach](#reporting-a-breach)
- [Who runs this](#who-runs-this)
- [Your privacy](#your-privacy)
- [For maintainers and developers](#for-maintainers-and-developers)
- [Reporting a security problem](#reporting-a-security-problem)

---

## What is this?

When an Australian organisation is hacked or leaks data, the news arrives in pieces: an email to customers, a notice
on a website, a line in a news story. This tracker puts those reports in one list, with the newest at the top, so
you can see quickly whether an organisation you deal with is on it.

It covers breaches made public from the second half of 2026 onwards. For older breaches, see
[CyberTrackerAU](https://cybertrackerau.com/).

Every report links to a public page, such as the organisation's own notice or a news article, so you can check it
yourself. The website is one main list, built to be read on a phone, with a stats page and a page of every report
that came through the supplier Yotpo. Each report also has its own page you can link to, and new reports and updates
can be followed through an RSS feed.

The tracker is specifically about hacks and leaked data. An outage on its own is not listed.

## What you can do

- **See the newest reports first.** Reports are ordered by the date each breach was made public. Where the source
  says so, a report also shows when the breach happened or was found, what kinds of data were exposed, and the
  outside supplier it came through. The list can also be put in A to Z order, under **Search and filter**.
- **Search and filter.** Search by organisation, parent company or supplier, and narrow the list by date, by sector,
  or to checked or unchecked reports. The search forgives punctuation and small spelling slips.
- **Switch to Compact View.** This shows one line per report, with the organisation, the date and the kind of data.
  Press **+** to open the full report, or a column heading to sort by organisation or date.
- **See the stats.** The [stats page](https://ausbreachtracker.com/stats/) charts the reports by month, day of the
  week, sector, kind of data and supplier, and shows how long breaches took to be made public.
- **Check the source.** Each report links to between one and three public pages.
- **Report a breach.** See [Reporting a breach](#reporting-a-breach).
- **Find out what to do next.** The site links to
  [Protecting Your Personal Information](https://www.nsw.gov.au/departments-and-agencies/id-support-nsw/learn/news/your-personal-information-has-been-exposed-a-data-breach-now-what),
  advice from ID Support NSW for people whose details were in a breach. The menu also links to the
  [cyber.gov.au reporting page](https://www.cyber.gov.au/submit-a-report), under "What to do if you've been affected".

## How it works

### A robot checks first, then a person

A robot checks every report that is sent in. The file must follow the template, every link must be on the
[trusted source list](config/trusted-sources.txt), and each linked page must name the organisation next to words
about a breach. A report that passes every check is published with a red UNVERIFIED marker. Anything else waits for
a person.

| Marker | What it means |
|---|---|
| **UNVERIFIED** (red) | Accepted by the robot. Not yet checked by a person. |
| **VERIFIED** (green) | A person has checked the report against its source. |

A short summary, and the wording of the organisation's notice where the tracker has it, are shown only on verified
reports.

If an organisation hasn't published a notice and there is little public information, a maintainer may add the wording
of an email it sent to people affected, with anything that could identify the recipient taken out. The entry still needs
a link to a public page. Please don't send us the email itself.

### Links are checked before they are published

Before a link is shown on the site, its website is looked up with two safety services that list known harmful
websites. A link that is flagged, or that could not be checked, is left out.

### What a report shows

| Line | What it means |
|---|---|
| **Disclosed** | The date the breach was made public, with the time where the source gives one. |
| **Happened** or **Found** | When the breach happened, or when it was found, if the source says. |
| **Sector** | The kind of organisation, such as retail, health or government. |
| **Exposed** | The kinds of data the source says were involved. |
| **Through** | The outside supplier the breach came through, if there was one. |
| **Sources** | Links to the public pages the report is based on. |
| **Added** | When the report was added to the tracker. Shown on the main page only. |

## Where the reports come from

Reports are crowdsourced. Anyone can send one in, and every report must link to a public page that reports the breach. A report is marked UNVERIFIED until a person has checked it against its source, and VERIFIED once they have.

You don't need an account to send a report. The [website form](https://report.ausbreachtracker.com/) asks no name, email or login, and a person checks every report sent through it before it appears.

If you have a GitHub account, you can use the [GitHub report form](https://github.com/ausbreachtracker/ausbreachtracker/issues/new?template=report-a-breach.yml) instead. If your GitHub account is less than 24 hours old, you can still send a report, but the robot will not publish it on its own. It waits for a person to check it, so it can take longer to appear.

### Reporting a breach

1. Find a public page that reports the breach: the organisation's own notice, or a news article.
2. Press **Report a Breach** on the site, or open the [website form](https://report.ausbreachtracker.com/), and fill it in. People with a GitHub account can use the [GitHub report form](https://github.com/ausbreachtracker/ausbreachtracker/issues/new?template=report-a-breach.yml) instead. Either way, the tracker turns your answers into a submission for you.
3. A robot checks new submissions every 15 minutes and replies on your report.

After you send a report through the website form, you're shown a private edit code once. Use it at [report.ausbreachtracker.com/edit](https://report.ausbreachtracker.com/edit) to change your report, up to 10 times, while it waits to be checked. The code is random and says nothing about who you are. The tracker doesn't keep a copy, so a lost code can't be recovered, but you can send a new report. The code stops working once the report is verified or closed, or a Breach Tracker database maintainer changes its wording. Earlier versions of your report stay public on GitHub.

If you would rather make the submission yourself, the [Breach Submission Guide](CONTRIBUTING.md) explains the file and the pull request. The checks are the same either way.

> [!WARNING]
> Never upload an email or a screenshot. They show your name and email address, and pull requests are public.

### Reporting a mistake or an update

Every report has a **Report a mistake or update** link. It opens a [page](https://report.ausbreachtracker.com/update) where you can say what is wrong, or what has come out since, such as more kinds of data. It needs no account. New information needs a public link. What you send becomes a public issue on GitHub, and a person approves every change before it appears on the tracker.

## Who runs this

This tracker is currently run and maintained by a single volunteer, with AI oversight and curation. An AI assistant (Claude) wrote the code and helps find, check and write up the reports.

## Your privacy

- The tracker's pages set no cookies and store nothing in your browser.
- There are no ads, no trackers, no analytics and no sign-in, and the site never asks for your details.
- The pages load nothing from other websites. Searching and filtering happen on your own device.
- Links to sources open other websites, which have their own privacy rules. The tracker does not tell them where you came from.
- Like any website, the company that hosts these pages receives the internet address (IP address) of each device that asks for them, and may log it for security. Depending on its security settings, the host may also set a security cookie of its own to tell visitors from attack traffic.
- If you report a breach, a mistake or an update through the website form, your answers are published on GitHub, but nothing about you is: the form asks for no name, email or login, and doesn't pass on your internet address. It sets no cookies, and the tracker's request logs for it are switched off.
- If you report a breach through GitHub's form instead, you do it with your own GitHub account, and your username is shown publicly on your report.

## For maintainers and developers

| Path | What it holds |
|---|---|
| `site/` | The web page. |
| `entries/` | The reports, one small file each. |
| `notices/` | The wording of organisations' notices, with personal details, links and email addresses taken out. |
| `tools/tracker/` | The robot that checks submissions, and the site builder. |
| `tools/tests/` | The tests. |
| `config/` | The trusted source list and the settings. |
| `.github/workflows/tracker.yml` | When the robot runs and how the site is published. |
| `.github/workflows/report-form.yml` | Turns a report sent through either form into a pull request. |
| `wrangler.jsonc` and `site/_headers` | Only used if the site is hosted on Cloudflare. |
| `worker/` | The website report form, which runs on Cloudflare. See [docs/WEBSITE-FORM.md](docs/WEBSITE-FORM.md). |

The guide for whoever looks after the tracker is [docs/MAINTAINING.md](docs/MAINTAINING.md).

The tools are plain Python, with nothing extra to install. To run the tests:

```bash
cd tools
python3 -m unittest discover -t . -s tests
```

The website form has its own tests, run with Node from the repository folder:

```bash
cd worker
npm test
```

## Reporting a security problem

If you find a way to break the tracker or misuse it, please report it privately. See [SECURITY.md](SECURITY.md).
