// Brings the "days since" number on the stats page up to date, by today's date
// in Sydney. The page already has the number from when the site was last built.
(function () {
  "use strict";
  var number = document.querySelector("[data-days-since]");
  var parts = {};
  new Intl.DateTimeFormat("en-AU", {
    timeZone: "Australia/Sydney", year: "numeric", month: "numeric", day: "numeric"
  }).formatToParts(new Date()).forEach(function (part) { parts[part.type] = Number(part.value); });
  var today = Date.UTC(parts.year, parts.month - 1, parts.day);
  number.textContent = String(Math.round((today - Date.parse(number.dataset.daysSince)) / 86400000));
})();
