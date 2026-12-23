/* Breach Tracker page.
 *
 * Reads data.json and draws the list. Every piece of text is placed with
 * textContent, never as HTML, so nothing in an entry can run as code. Links
 * are only drawn when they are plain https addresses.
 */
(function () {
  "use strict";

  var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  var LONG_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
    "September", "October", "November", "December"];
  var DAYS =["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  var ZONES = {
    "+11:00": "AEDT", "+10:00": "AEST", "+10:30": "ACDT", "+09:30": "ACST",
    "+08:00": "AWST", "+00:00": "UTC", "Z": "UTC"
  };
  var WRITTEN = /^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2})(?::\d{2})?(Z|[+-]\d{2}:\d{2}))?$/;

  var DAY = /^\d{4}-\d{2}-\d{2}$/;
  var BRANCH = /^[A-Za-z0-9._\/-]{1,200}$/;
  // The website report form, for people without a GitHub account (worker/).
  // It links to GitHub's own report form for people who have an account.
  var REPORT_FORM = "https://report.ausbreachtracker.com/";
  var ENTRY_ID = /^\d{4}-\d{2}-\d{2}-[a-z0-9]+(?:-[a-z0-9]+)*$/;

  var state = { data: null, q: "", from: "", to: "", sector: "", status: "", sort: "newest" };
  var feed = document.getElementById("feed");

  // The site builder also writes a copy of this page that opens with a search
  // filled in (suppliers/yotpo/, see tools/tracker/pages.py). Its <html> tag
  // holds the search, and the way back to the main page's folder. Both are
  // empty on the main page.
  var preset = document.documentElement.getAttribute("data-search") || "";
  var up = document.documentElement.getAttribute("data-up") || "";

  // The compact view: a table with one line per report, and + to open the
  // full report. The page address chooses it (?view=compact), so nothing is
  // saved in the browser. A page with a search filled in starts in the
  // compact view, and ?view=full gives its full view.
  var view = new URLSearchParams(window.location.search).get("view");
  var compact = {
    on: preset ? view !== "full" : view === "compact",
    sort: "newest",               // "newest", "oldest" or "az", set by the column headings
    open: Object.create(null)     // the reports opened with +, by id
  };

  // Refuse to draw inside another website's frame. A page that wraps this
  // one could lay its own buttons or forms over the list.
  if (window.top !== window.self) {
    document.body.textContent = "";
    var framed = el("p", "notice",
      "This page is being shown inside another website. Open it on its own to use it: ");
    var direct = el("a", "", window.location.href);
    direct.href = window.location.href;
    direct.target = "_blank";
    direct.rel = "noopener noreferrer";
    framed.appendChild(direct);
    document.body.appendChild(framed);
    return;
  }

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) { node.className = className; }
    if (text !== undefined && text !== null) { node.textContent = String(text); }
    return node;
  }

  function fold(text) {
    return String(text || "").normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
  }

  // Text as the search compares it: folded, punctuation taken out, single
  // spaces. "Dan Murphy's" and "dan murphys" come out the same, whichever
  // kind of apostrophe is typed.
  function plain(text) {
    return fold(text)
      .replace(/[\u0021-\u002f\u003a-\u0040\u005b-\u0060\u007b-\u007e\u00a1-\u00bf\u2000-\u206f]/g, "")
      .replace(/\s+/g, " ")
      .trim();
  }

  function parseWritten(value) {
    var m = WRITTEN.exec(String(value || ""));
    if (!m) { return null; }
    return {
      key: m[1] + "-" + m[2] + "-" + m[3],
      year: Number(m[1]), month: Number(m[2]), day: Number(m[3]),
      hour: m[4] === undefined ? null : Number(m[4]),
      minute: m[5] === undefined ? null : Number(m[5]),
      zone: m[6] === undefined ? null : m[6]
    };
  }

  function dateLabel(when, withWeekday) {
    var text = when.day + " " + MONTHS[when.month - 1] + " " + when.year;
    if (!withWeekday) { return text; }
    var weekday = new Date(Date.UTC(when.year, when.month - 1, when.day)).getUTCDay();
    return DAYS[weekday] + " " + text;
  }

  function timeLabel(when) {
    if (when.hour === null) { return ""; }
    var hour = when.hour % 12 === 0 ? 12 : when.hour % 12;
    var minute = when.minute < 10 ? "0" + when.minute : String(when.minute);
    var zone = ZONES[when.zone] || ("UTC" + when.zone);
    return hour + ":" + minute + (when.hour < 12 ? " am " : " pm ") + zone;
  }

  function stampLabel(iso) {
    var moment = new Date(iso);
    if (!iso || isNaN(moment.getTime())) { return ""; }
    try {
      return moment.toLocaleString("en-AU", {
        day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit"
      });
    } catch (err) {
      return moment.toISOString().slice(0, 16).replace("T", " ") + " UTC";
    }
  }

  function safeLink(url) {
    try {
      var parsed = new URL(String(url));
      return parsed.protocol === "https:" ? parsed.href : null;
    } catch (err) {
      return null;
    }
  }

  function plural(count, word) {
    return count + " " + word + (count === 1 ? "" : "s");
  }

  function addFact(list, term, value) {
    list.appendChild(el("dt", "", term));
    var cell = el("dd");
    if (value instanceof Node) { cell.appendChild(value); } else { cell.textContent = String(value); }
    list.appendChild(cell);
    return cell;
  }

  function sectorLabel(key) {
    var sectors = (state.data && state.data.sectors) || {};
    if (typeof key === "string" && Object.prototype.hasOwnProperty.call(sectors, key)) {
      return String(sectors[key]);
    }
    return typeof key === "string" ? key : "";
  }

  function drawEntry(entry, showDate) {
    var verified = entry.status === "verified";
    var when = parseWritten(entry.disclosed);
    var article = el("article", "entry " + (verified ? "entry--verified" : "entry--unverified"));

    var status = el("p", "status " + (verified ? "status--verified" : "status--unverified"));
    status.appendChild(el("span", "status__word", verified ? "VERIFIED" : "UNVERIFIED"));
    status.appendChild(el("span", "status__note", verified
      ? "Checked by a person."
      : "Auto-accepted. Not yet checked by a person."));
    article.appendChild(status);

    var body = el("div", "entry__body");
    if (when && showDate) {
      body.appendChild(el("p", "entry__when entry__when--date", "Disclosed " + dateLabel(when, false)));
    }
    if (when && when.hour !== null) {
      body.appendChild(el("p", "entry__when", (showDate ? "" : "Disclosed ") + timeLabel(when)));
    }
    body.appendChild(el("h3", "entry__name", entry.organisation));
    if (entry.parent) {
      body.appendChild(el("p", "entry__parent", "Part of " + entry.parent));
    }
    if (entry.summary) {
      body.appendChild(el("p", "entry__summary", entry.summary));
    }
    if (entry.notice) {
      // The organisation's own wording, with personal details, links and
      // email addresses taken out. Drawn as plain text like everything else.
      var notice = el("details", "entry__notice");
      notice.appendChild(el("summary", "", "What the notice said"));
      notice.appendChild(el("p", "entry__notice-text", entry.notice));
      body.appendChild(notice);
    }

    var facts = el("dl", "facts");
    addFact(facts, "Sector", sectorLabel(entry.sector));
    if (Array.isArray(entry.data_exposed) && entry.data_exposed.length) {
      addFact(facts, "Exposed", entry.data_exposed.join(", "));
    }
    if (entry.third_party) {
      addFact(facts, "Through", entry.third_party + " (a third party)");
    }
    var occurred = parseWritten(entry.occurred);
    if (occurred) {
      // "found": the source only says when the breach was found.
      // "about": the source gives an approximate date.
      if (entry.occurred_is === "found") {
        addFact(facts, "Found", dateLabel(occurred, false));
      } else {
        addFact(facts, "Happened",
          (entry.occurred_is === "about" ? "about " : "") + dateLabel(occurred, false));
      }
    }
    var links = document.createDocumentFragment();
    (Array.isArray(entry.sources) ? entry.sources : []).forEach(function (source) {
      var href = safeLink(source && source.url);
      if (!href) { return; }
      var link = el("a", "", source.site || "source");
      link.href = href;
      link.rel = "noopener noreferrer nofollow";
      link.target = "_blank";
      links.appendChild(link);
    });
    if (links.childNodes.length) {
      var count = links.childNodes.length;
      addFact(facts, count > 1 ? "Sources" : "Source", links)
        .previousSibling.className = "facts__link-term";
    }
    var added = stampLabel(entry.added);
    if (added) {
      facts.appendChild(el("dt", "facts__small", "Added"));
      facts.appendChild(el("dd", "facts__small", added));
    }
    body.appendChild(facts);
    // Each report also has a page of its own, to share or find by searching.
    if (typeof entry.id === "string" && ENTRY_ID.test(entry.id)) {
      var own = el("p", "entry__page");
      var ownLink = el("a", "", "Link to this report");
      ownLink.href = up + "breaches/" + entry.id + "/";
      own.appendChild(ownLink);
      var update = el("a", "", "Report a mistake or update");
      update.href = REPORT_FORM + "update?report=" + entry.id;
      own.appendChild(update);
      body.appendChild(own);
    }
    article.appendChild(body);
    return article;
  }

  function drawSafely(entry, showDate) {
    try {
      return drawEntry(entry, showDate);
    } catch (err) {
      return document.createComment("entry skipped");
    }
  }

  // The fewest typing slips between `word` and the start of `text`. A slip is
  // one letter missing, added or wrong, or two neighbouring letters swapped.
  function slipsFromStart(word, text) {
    var before = null;   // the row two letters back, for swapped neighbours
    var last = [];
    var row, i, j, cost, best;
    for (j = 0; j <= text.length; j += 1) { last[j] = j; }
    for (i = 1; i <= word.length; i += 1) {
      row = [i];
      for (j = 1; j <= text.length; j += 1) {
        cost = word.charAt(i - 1) === text.charAt(j - 1) ? 0 : 1;
        row[j] = Math.min(last[j] + 1, row[j - 1] + 1, last[j - 1] + cost);
        if (before && j > 1 && word.charAt(i - 1) === text.charAt(j - 2) &&
            word.charAt(i - 2) === text.charAt(j - 1)) {
          row[j] = Math.min(row[j], before[j - 2] + 1);
        }
      }
      before = last;
      last = row;
    }
    best = last[0];
    for (j = 1; j <= text.length; j += 1) {
      if (last[j] < best) { best = last[j]; }
    }
    return best;
  }

  // True when `word` is neighbouring words of `text` typed with no space
  // between them, as in "bigw" for "big w".
  function runTogether(word, text) {
    var parts = text.split(" ");
    var joined = parts.join("");
    var at = 0;
    for (var i = 0; i < parts.length; i += 1) {
      if (joined.slice(at, at + word.length) === word) { return true; }
      at += parts[i].length;
    }
    return false;
  }

  // True when `word` is close to the start of some word in `text`. Words of
  // 5 to 7 letters may have one slip, longer words two, shorter words none.
  function nearWord(word, text) {
    var allowed = word.length >= 8 ? 2 : (word.length >= 5 ? 1 : 0);
    var at;
    if (!allowed || word.length > 40) { return false; }
    for (at = 0; at < text.length; at += 1) {
      if ((at === 0 || text.charAt(at - 1) === " ") &&
          slipsFromStart(word, text.slice(at, at + word.length + allowed)) <= allowed) {
        return true;
      }
    }
    return false;
  }

  // `close` also accepts words with small typing slips. draw() only asks for
  // that when a search finds nothing as typed.
  function matches(entry, close) {
    if (state.sector && entry.sector !== state.sector) { return false; }
    if (state.status && entry.status !== state.status) { return false; }
    if (state.from || state.to) {
      var day = String(entry.disclosed || "").slice(0, 10);
      if (!DAY.test(day)) { return false; }
      if (state.from && day < state.from) { return false; }
      if (state.to && day > state.to) { return false; }
    }
    if (state.q) {
      var haystack = plain([entry.organisation, entry.parent, entry.third_party,
        sectorLabel(entry.sector)].join(" "));
      var words = plain(state.q).split(" ").filter(Boolean);
      for (var i = 0; i < words.length; i += 1) {
        if (haystack.indexOf(words[i]) !== -1 || runTogether(words[i], haystack)) { continue; }
        if (!close || !nearWord(words[i], haystack)) { return false; }
      }
    }
    return true;
  }

  function filtersOn() {
    return Boolean(state.q || state.from || state.to || state.sector || state.status);
  }

  function draw() {
    var all = state.data.entries || [];
    var shown = all.filter(function (entry) { return matches(entry, false); });
    // Nothing matches the search as typed: look again, allowing small slips.
    var closeOnly = false;
    if (!shown.length && state.q) {
      shown = all.filter(function (entry) { return matches(entry, true); });
      closeOnly = shown.length > 0;
    }
    var result = document.getElementById("result");
    feed.textContent = "";

    result.hidden = !filtersOn();
    document.getElementById("result-text").textContent =
      "Showing " + shown.length + " of " + plural(all.length, "report") + "." +
      (closeOnly ? " No exact match, so close matches are shown." : "");

    if (!all.length) {
      feed.appendChild(el("p", "notice", "No reports yet."));
      return;
    }
    if (!shown.length) {
      feed.appendChild(el("p", "notice", "No reports match. Clear the search and filters to see everything."));
      return;
    }

    if (compact.on) {
      drawCompact(shown);
      return;
    }

    if (state.sort === "az") {
      shown = shown.slice().sort(function (a, b) {
        var byName = fold(a.organisation).localeCompare(fold(b.organisation));
        return byName !== 0 ? byName : String(b.disclosed).localeCompare(String(a.disclosed));
      });
      var flat = el("section", "day");
      shown.forEach(function (entry) { flat.appendChild(drawSafely(entry, true)); });
      feed.appendChild(flat);
      return;
    }

    // Newest first: one black band per day, then that day's reports.
    var reports = null;
    var counter = null;
    var currentKey = null;
    var count = 0;
    shown.forEach(function (entry) {
      var when = parseWritten(entry.disclosed);
      var key = when ? when.key : "";
      if (key !== currentKey) {
        if (counter) { counter.textContent = plural(count, "report"); }
        var band = drawDay(when ? dateLabel(when, true) : "Date not given");
        feed.appendChild(band.section);
        reports = band.reports;
        counter = band.counter;
        currentKey = key;
        count = 0;
      }
      count += 1;
      reports.appendChild(drawSafely(entry, false));
    });
    if (counter) { counter.textContent = plural(count, "report"); }
  }

  // One day's black band and the box that holds that day's reports. The band
  // is a button: tapping it folds the day's reports away, and tapping it again
  // brings them back. Nothing is saved, so a new search, a filter or a reload
  // shows every day open again.
  function drawDay(label) {
    var section = el("section", "day");
    var heading = el("h2", "day__date");
    var toggle = el("button", "day__toggle");
    toggle.type = "button";
    toggle.setAttribute("aria-expanded", "true");
    toggle.appendChild(el("span", "day__label", label));
    var counter = el("span", "day__count", "");
    toggle.appendChild(counter);
    heading.appendChild(toggle);
    var reports = el("div", "day__reports");
    toggle.addEventListener("click", function () {
      var closing = !reports.hidden;
      reports.hidden = closing;
      toggle.setAttribute("aria-expanded", closing ? "false" : "true");
      // A band stuck to the top of the screen belongs to a day that starts
      // higher up the page. Folding that day would leave its band out of
      // sight, so bring the band back to the top of the screen.
      if (closing && section.getBoundingClientRect().top < 0) {
        section.scrollIntoView();
      }
    });
    section.appendChild(heading);
    section.appendChild(reports);
    return { section: section, reports: reports, counter: counter };
  }

  // The compact view's table. Company and Disclosed are buttons that set the
  // order. Tapping Disclosed again turns the dates the other way round.
  function drawCompact(shown) {
    var rows = shown.slice();
    var alphabetical = compact.sort === "az";
    var oldest = compact.sort === "oldest";
    if (oldest) {
      rows.reverse();
    } else if (alphabetical) {
      rows.sort(function (a, b) {
        var byName = fold(a.organisation).localeCompare(fold(b.organisation));
        return byName !== 0 ? byName : String(b.disclosed).localeCompare(String(a.disclosed));
      });
    }
    feed.appendChild(el("p", "cv__note",
      (alphabetical ? "Sorted A to Z." : (oldest ? "Sorted oldest first." : "Sorted newest first.")) +
      " Tap Company or Disclosed to change the order."));

    var headRow = el("tr");
    headRow.appendChild(sortHeading("cv__col-name", "cv-sort-name", "Company",
      alphabetical ? "A\u2013Z" : "", alphabetical ? "ascending" : "",
      function () { compact.sort = "az"; }));
    headRow.appendChild(sortHeading("cv__col-date", "cv-sort-date", "Disclosed",
      alphabetical ? "" : (oldest ? "\u25b2" : "\u25bc"),
      alphabetical ? "" : (oldest ? "ascending" : "descending"),
      function () { compact.sort = compact.sort === "newest" ? "oldest" : "newest"; }));
    var dataHead = el("th", "cv__col-data", "Data");
    dataHead.scope = "col";
    headRow.appendChild(dataHead);

    var table = el("table", "cv__table");
    var head = el("thead");
    head.appendChild(headRow);
    table.appendChild(head);
    var body = el("tbody");
    rows.forEach(function (entry) { addCompactRow(body, entry); });
    table.appendChild(body);
    feed.appendChild(table);
  }

  // A column heading that sets the order. The table is drawn again, so the
  // new copy of the button takes the focus back.
  function sortHeading(className, id, label, mark, order, choose) {
    var cell = el("th", className);
    cell.scope = "col";
    if (order) { cell.setAttribute("aria-sort", order); }
    var button = el("button", "cv__sort");
    button.type = "button";
    button.id = id;
    // One piece of text, so the underline runs on under the arrow.
    var text = el("span", "", label);
    if (mark) {
      // The arrow or "A–Z" is for the eye. aria-sort tells a screen reader.
      var sign = el("span", "", " " + mark);
      sign.setAttribute("aria-hidden", "true");
      text.appendChild(sign);
    }
    button.appendChild(text);
    button.addEventListener("click", function () {
      choose();
      draw();
      var again = document.getElementById(id);
      if (again) { again.focus({ preventScroll: true }); }
    });
    cell.appendChild(button);
    return cell;
  }

  // One report's line in the compact table. The + button opens the full
  // report on a line of its own beneath, and closes it again.
  function addCompactRow(body, entry) {
    var key = String(entry.id);
    var row = el("tr");
    var nameCell = el("th", "cv__col-name");
    nameCell.scope = "row";
    var button = el("button", "cv__open");
    button.type = "button";
    var sign = el("span", "cv__plus");
    sign.setAttribute("aria-hidden", "true");
    button.appendChild(sign);
    button.appendChild(el("span", "cv__name", entry.organisation));
    nameCell.appendChild(button);
    row.appendChild(nameCell);
    var when = parseWritten(entry.disclosed);
    row.appendChild(el("td", "cv__col-date", when ? dateLabel(when, false) : "Not given"));
    row.appendChild(el("td", "cv__col-data", dataSummary(entry.data_exposed)));
    body.appendChild(row);

    var more = null;
    function show(isOpen) {
      button.setAttribute("aria-expanded", isOpen ? "true" : "false");
      sign.textContent = isOpen ? "\u2212" : "+";
      if (isOpen && !more) {
        more = el("tr", "cv__more");
        var cell = el("td");
        cell.colSpan = 3;
        cell.appendChild(drawSafely(entry, false));
        more.appendChild(cell);
        body.insertBefore(more, row.nextSibling);
      } else if (!isOpen && more) {
        body.removeChild(more);
        more = null;
      }
    }
    button.addEventListener("click", function () {
      var isOpen = !compact.open[key];
      if (isOpen) { compact.open[key] = true; } else { delete compact.open[key]; }
      show(isOpen);
    });
    show(Boolean(compact.open[key]));
  }

  // The Data column: the one kind of data a report names, "Multiple" when it
  // names more than one, or "Not stated" when it names none.
  function dataSummary(list) {
    var kinds = Array.isArray(list) ? list : [];
    if (kinds.length > 1) { return "Multiple"; }
    if (!kinds.length) { return "Not stated"; }
    var only = String(kinds[0]);
    return only.charAt(0).toUpperCase() + only.slice(1);
  }

  function setUpControls() {
    var q = document.getElementById("q");
    var from = document.getElementById("from");
    var to = document.getElementById("to");
    var sector = document.getElementById("sector");
    var status = document.getElementById("status");
    var sort = document.getElementById("sort");
    var timer = null;

    Object.keys(state.data.sectors || {}).forEach(function (key) {
      var option = el("option", "", sectorLabel(key));
      option.value = key;
      sector.appendChild(option);
    });

    document.getElementById("finder-form").addEventListener("submit", function (event) {
      event.preventDefault();
    });
    q.addEventListener("input", function () {
      window.clearTimeout(timer);
      timer = window.setTimeout(function () { state.q = q.value.trim(); draw(); }, 120);
    });
    function readDates() {
      state.from = DAY.test(from.value) ? from.value : "";
      state.to = DAY.test(to.value) ? to.value : "";
      // Stop the two pickers offering an end before the start.
      to.min = state.from;
      from.max = state.to;
      draw();
    }
    from.addEventListener("change", readDates);
    to.addEventListener("change", readDates);
    sector.addEventListener("change", function () { state.sector = sector.value; draw(); });
    status.addEventListener("change", function () { state.status = status.value; draw(); });
    sort.addEventListener("change", function () { state.sort = sort.value; draw(); });
    document.getElementById("clear").addEventListener("click", function () {
      q.value = ""; from.value = ""; to.value = ""; sector.value = ""; status.value = "";
      from.max = ""; to.min = "";
      state.q = ""; state.from = ""; state.to = ""; state.sector = ""; state.status = "";
      draw();
    });
    if (preset) {
      q.value = preset;
      state.q = preset;
      document.getElementById("finder").open = true;
    }
    // In the compact view the column headings set the order instead.
    if (compact.on) { sort.closest(".field").hidden = true; }
  }

  function setUpPage() {
    var site = state.data.site || {};
    var entries = state.data.entries || [];
    var unverified = entries.filter(function (entry) { return entry.status !== "verified"; }).length;

    if (site.title) {
      // A page with a search filled in keeps the title it was written with.
      if (!preset) { document.title = site.title; }
      document.getElementById("site-title").textContent = site.title;
    }
    document.getElementById("site-tagline").textContent = site.tagline || "";
    // "Since" names the month of the earliest disclosed date on the list.
    var first = null;
    entries.forEach(function (entry) {
      var when = parseWritten(entry.disclosed);
      if (when && (!first || when.key < first.key)) { first = when; }
    });
    var since = first ? " since " + LONG_MONTHS[first.month - 1] + " " + first.year : "";
    var counts = document.getElementById("site-counts");
    counts.textContent = "";
    if (entries.length) {
      counts.appendChild(document.createTextNode(plural(entries.length, "report") + since + ". "));
      // Narrower screens show this half on a line of its own (.masthead__more in style.css).
      counts.appendChild(el("span", "masthead__more", unverified + " unverified, " +
        (entries.length - unverified) + " verified."));
    }

    var repo = safeLink(site.repo_url);
    var branch = typeof site.branch === "string" && BRANCH.test(site.branch) ? site.branch : "";
    // The same links go at the top, the bottom and in the side menu. The side
    // menu also has one for mistakes and updates, straight after the first.
    var links = [];
    var report = ["Report a Breach", REPORT_FORM];
    var guide = null;
    if (repo && branch) {
      links.push(report);
      links.push(["Readme", repo + "/blob/" + branch + "/README.md"]);
      guide = ["Breach Submission Guide", repo + "/blob/" + branch + "/CONTRIBUTING.md"];
      links.push(guide);
    }
    // Advice for people caught in a breach. It is on another website, so it
    // opens in its own tab.
    var advice = site.advice || {};
    var adviceLink = safeLink(advice.url);
    if (adviceLink && typeof advice.label === "string" && advice.label) {
      links.push([advice.label, adviceLink, true]);
    }
    var top = document.getElementById("links-top");
    var bottom = document.getElementById("links-bottom");
    var side = document.getElementById("links-side");
    function pageLink(pair) {
      var link = el("a", "", pair[0]);
      link.href = pair[1];
      if (pair[2]) {
        link.target = "_blank";
        link.rel = "noopener noreferrer";
      }
      return link;
    }
    function addToMenu(pair) {
      var item = el("li");
      item.appendChild(pageLink(pair));
      side.appendChild(item);
    }
    // The switch between the full list and the compact table. It goes at the
    // top only, straight after the Breach Submission Guide.
    var viewLink = el("a", "", compact.on ? "Full View" : "Compact View");
    if (preset) {
      viewLink.href = compact.on ? "?view=full" : window.location.pathname;
    } else {
      viewLink.href = compact.on ? window.location.pathname : "?view=compact";
    }
    links.forEach(function (pair) {
      top.appendChild(pageLink(pair));
      if (pair === guide) { top.appendChild(viewLink); }
      bottom.appendChild(pageLink(pair));
      addToMenu(pair);
      if (pair === report) { addToMenu(["Report a mistake or update", REPORT_FORM + "update"]); }
    });
    var updated = stampLabel(state.data.generated);
    document.getElementById("updated").textContent = updated ? "List updated " + updated + "." : "";
  }

  function setUpMenu() {
    var root = document.documentElement;
    var nav = document.getElementById("sidenav");
    var tab = document.getElementById("sidetab");
    var scrim = document.getElementById("scrim");
    var page = document.getElementById("page");
    var closeButton = document.getElementById("sidenav-close");
    var wide = window.matchMedia("(min-width: 64em)");

    function isOpen() { return root.classList.contains("nav-open"); }

    function open() {
      root.classList.add("nav-open");
      scrim.hidden = false;
      page.inert = true;          // the page behind cannot be reached while the menu is open
      tab.setAttribute("aria-expanded", "true");
      closeButton.focus();
    }

    function close(returnFocus) {
      if (!isOpen()) { return; }
      root.classList.remove("nav-open");
      scrim.hidden = true;
      page.inert = false;
      tab.setAttribute("aria-expanded", "false");
      if (returnFocus) { tab.focus(); }
    }

    tab.addEventListener("click", function () { if (isOpen()) { close(true); } else { open(); } });
    closeButton.addEventListener("click", function () { close(true); });
    scrim.addEventListener("click", function () { close(true); });
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape") { close(true); }
    });
    var onResize = function () { close(false); };
    if (wide.addEventListener) { wide.addEventListener("change", onResize); } else { wide.addListener(onResize); }

    nav.addEventListener("click", function (event) {
      var link = event.target instanceof Element ? event.target.closest("a") : null;
      if (!link) { return; }
      var action = link.getAttribute("data-menu");
      close(false);
      if (action === "top") {
        event.preventDefault();
        window.scrollTo(0, 0);
        document.getElementById("site-title").focus({ preventScroll: true });
      } else if (action === "finder") {
        event.preventDefault();
        var finder = document.getElementById("finder");
        finder.open = true;
        finder.scrollIntoView();
        finder.querySelector("summary").focus({ preventScroll: true });
      }
    });
  }

  // Dark and light. The page starts in whichever the device is set to (the
  // style sheet does that by itself). The switch in the menu changes it for
  // this visit only: nothing is saved in the browser, so the next visit starts
  // from the device's setting again.
  function setUpTheme() {
    var root = document.documentElement;
    var light = document.getElementById("theme-light");
    var dark = document.getElementById("theme-dark");
    var device = window.matchMedia("(prefers-color-scheme: dark)");

    function isDark() {
      var chosen = root.getAttribute("data-theme");
      return chosen ? chosen === "dark" : device.matches;
    }

    // Fill in the square for the mode in use.
    function show() {
      light.setAttribute("aria-pressed", isDark() ? "false" : "true");
      dark.setAttribute("aria-pressed", isDark() ? "true" : "false");
    }

    light.addEventListener("click", function () { root.setAttribute("data-theme", "light"); show(); });
    dark.addEventListener("click", function () { root.setAttribute("data-theme", "dark"); show(); });
    // The device itself can change mode while the page is open.
    if (device.addEventListener) { device.addEventListener("change", show); } else { device.addListener(show); }
    show();
    document.getElementById("theme-row").hidden = false;
  }

  function start(data) {
    if (!data || !Array.isArray(data.entries)) { throw new Error("unexpected data"); }
    state.data = data;
    setUpPage();
    setUpControls();
    setUpMenu();
    setUpTheme();
    draw();
  }

  function fail() {
    feed.textContent = "";
    feed.appendChild(el("p", "notice",
      "The list could not be loaded. Check your connection, then reload the page."));
  }

  fetch(up + "data.json", { cache: "no-cache" })
    .then(function (response) {
      if (!response.ok) { throw new Error("HTTP " + response.status); }
      return response.json();
    })
    .then(start)
    .catch(fail);
}());
