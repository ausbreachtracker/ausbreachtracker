# Reporting a breach

Anyone can add a breach to the tracker. The easiest way is the
[website form](https://report.ausbreachtracker.com/), which needs no account. If
you have a GitHub account, you can use the
[GitHub report form](https://github.com/ausbreachtracker/ausbreachtracker/issues/new?template=report-a-breach.yml)
instead. Answer the questions on either form and the tracker makes the
submission for you. This guide is for making it yourself, by opening a pull
request that adds one small file to the `entries` folder. The checks below are
the same either way.

## What belongs here

This tracker is specifically about hacks and leaked data, for public awareness.
Report a breach when a public page says that someone got into an organisation's
systems without permission, or that information it holds was exposed or stolen.

An outage on its own does not belong here. If a website, an app or a service
went down, and no public page reports unauthorised access or exposed
information, do not report it. If a later page does report either of those, it
can be listed then.

## Steps

1. On GitHub, open the `entries` folder and create a new file there. If you have
   not contributed here before, GitHub makes your own copy of the repository and
   opens a pull request for you when you save.
2. Name the file with the date the breach became public, then the organisation
   name in lower case with hyphens, ending in `.json`. For example:
   `2026-12-17-example-company.json`
3. Paste in the template below and fill it in.
4. Open the pull request. Add one breach per pull request. Do not open it as a
   draft: until a draft is marked ready for review, the robot only checks
   whether it repeats an entry, and does not publish it.

## Never upload an email or a screenshot

A breach email, or a screenshot of one, shows your name and email address and
sometimes more. Pull requests are public, and what is posted in one can stay
visible in the project's history after it is deleted.

- Do not attach, paste or link a copy of an email, a screenshot or a photo of
  a letter. Do not type your own details anywhere in a pull request.
- Every entry needs a link to a public page instead. If an email is all you
  have, look for the organisation's own public notice (often on its website
  under News, Help or Security) or a news report, and use that link.
- If you cannot find a public page yet, the breach cannot be listed yet. Check
  again in a day or two.
- Some checked entries show the wording of the organisation's notice. Only a
  maintainer adds that, after taking out every personal detail. A pull request
  cannot add it.
- If an organisation hasn't published a notice and there is little public
  information, a maintainer may add the wording of an email it sent to people
  affected, with anything that could identify the recipient taken out. The
  entry still needs a link to a public page. Please don't send us the email
  itself.

## Template

```json
{
  "organisation": "Example Company",
  "parent": "",
  "sector": "retail",
  "disclosed": "2026-12-17",
  "occurred": "",
  "occurred_is": "",
  "sources": ["https://www.abc.net.au/news/replace-with-the-real-article"],
  "data_exposed": ["names", "email addresses"],
  "third_party": "",
  "summary": ""
}
```

## What each line means

| Line | Needed? | What to put |
| --- | --- | --- |
| `organisation` | Yes | The name of the organisation that was breached, as the source writes it. Leave off endings like "Pty Ltd". |
| `parent` | No | The parent company, if the source names one. Otherwise leave as `""`. |
| `sector` | Yes | One of: `retail`, `hospitality`, `finance`, `health`, `technology`, `government`, `education`, `other`. |
| `disclosed` | Yes | The date the breach became public, written `2026-12-17`. If the source gives a time, add it with the time zone, like `2026-12-17T14:30+11:00`. |
| `occurred` | No | The date the breach happened, written `2026-12-01`. If it ran over several days, put the first day. If the source only says when the breach was found, put that date and set `occurred_is` to `found`. Leave as `""` only if the source gives no date at all. |
| `occurred_is` | No | What kind of date `occurred` is. Leave as `""` for the exact date the breach happened. Put `about` if the source gives an approximate date, such as "on or about". Put `found` if it is the date the breach was found. |
| `sources` | Yes | One to three links to pages that report this breach, or four if one of them is a government page about it. Each must start with `https://` and have no @ sign in it. Use the plain article address, with nothing after a question mark. |
| `data_exposed` | No | Any of: `names`, `email addresses`, `phone numbers`, `home addresses`, `dates of birth`, `passwords`, `identity documents`, `financial details`, `health information`, `tax file numbers`, `employment records`, `order history`, `account details`, `other`. Use `[]` if the source does not say. An entry with `[]` is not accepted automatically. |
| `third_party` | No | The outside supplier the breach came through, if the source names one. |
| `summary` | No | One or two plain sentences, up to 300 characters, with no web addresses. Only for a large hack, it can be longer, up to 600 characters. It is only shown once a person has checked the entry. |

Use plain letters, numbers and simple punctuation. Entries with web addresses or
code in the text lines are not accepted.

## What happens next

A robot looks at new pull requests every 15 minutes. A report sent through
GitHub's form becomes a pull request opened by the tracker's own robot account,
and the rules about your account below apply to you, the person who filled in the
form.
The robot replies on your report as well as on the pull request.

A report sent through the website form, without a GitHub account, goes through
the same checks but always waits for a person before it is published.

Your entry is **accepted automatically** when all of these are true:

- The pull request adds exactly one new file in `entries`, and changes nothing else.
- The file follows the template and the file name matches the date and organisation.
- The entry lists at least one kind of data in `data_exposed`. An entry that
  leaves it as `[]` waits for a person, who checks that it reports a hack or a
  data leak and not an outage alone.
- Every source link is on the [trusted source list](config/trusted-sources.txt).
- Every source link is the plain address of an article. Remove anything from a
  question mark onwards. Links to search pages are not accepted automatically.
- The robot can open each source page, and the page names the organisation next
  to words about a breach. A parent company or third party must appear close to
  the organisation's name on a source page.
- None of the names in the entry contains a word from the tracker's list of
  crude words. A real organisation whose name happens to contain one waits for
  a person.
- The disclosed date is not later than the day the source page was published.
  An old article cannot be used to report a breach as new.
- The entry is not a duplicate of one already listed, or of an earlier report
  still waiting to be checked. Its file name was not used by an entry that was
  later removed.
- Your GitHub account is at least 24 hours old, and you have sent no more than
  3 submissions in the last day, counting this one. A report from a newer
  account is not refused. It waits for a person to check it.

The tracker also accepts a limited number of entries automatically each day.
If that limit is reached, a good submission simply waits and is accepted later.

An automatically accepted entry is published with a red **UNVERIFIED** marker.
It turns to a green **VERIFIED** marker once a person has checked it against
the source.

If any check does not pass, nothing is lost. The robot leaves a comment saying
why, and the pull request waits for a person. This is normal for links to a
company's own notice, a paywalled article or a PDF, because the robot cannot
check those.

If you fix the pull request, the robot checks it again. It does this up to 5
times for one pull request. After that, a person looks at it.

## Reporting a security problem

If you find a way to break the tracker or misuse it, please report it privately.
See [SECURITY.md](SECURITY.md).

## Fixing a mistake in the tracker

Press **Report a mistake or update** on the report, or open the
[mistakes and updates page](https://report.ausbreachtracker.com/update) and pick
it from the list. It needs no account. Use it too when something new comes out
about a breach that is already listed, such as more kinds of data. New
information needs a public link. For a mistake, a link is optional.

What you send becomes a public issue on GitHub. If you have a GitHub account, you
can open an issue yourself instead, and say which entry is wrong and what the
source says. A person approves every change to an existing entry.
