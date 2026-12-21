import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { readForm, issueFor, linkProblem } from "../src/check.js";
import { GOOD, formData } from "./helpers.js";

const TODAY = "2026-12-18";
const read = (changes = {}) => readForm(formData({ ...GOOD, ...changes }), TODAY);

test("a good report has no problems", () => {
  const { answers, problems } = read();
  assert.deepEqual(problems, {});
  assert.equal(answers.organisation, "Sample Widgets");
  assert.deepEqual(answers.sources, ["https://www.abc.net.au/news/2026-12-17/sample-widgets-breach/1"]);
});

test("the issue text matches the sample that intake.py is tested with", () => {
  const { answers } = read({
    parent: "Sample Holdings",
    occurred: "2026-12-01",
    occurred_is: "It's the day the organisation found out about it",
    sources: "https://www.abc.net.au/news/2026-12-17/sample-widgets-breach/1\nhttps://www.sbs.com.au/news/article/sample-widgets/1",
    data_exposed: ["Order or purchase history", "Names", "ID documents (driver's licence, passport, Medicare card)"],
    third_party: "Yotpo",
    summary: "The store said a supplier's system was accessed.",
  });
  const sample = readFileSync(new URL("./sample-issue.md", import.meta.url), "utf8");
  assert.deepEqual(issueFor(answers), { title: "Report: Sample Widgets", body: sample });
});

test("empty optional answers are written as GitHub writes them", () => {
  const { body } = issueFor(read().answers);
  assert.match(body, /### Parent company \(optional\)\n\n_No response_\n/);
  assert.match(body, /### What does that date mean\? \(optional\)\n\n_No response_\n/);
});

test("spaces and line breaks in names and the summary are tidied", () => {
  const { answers, problems } = read({ organisation: "  Sample\n  Widgets ", summary: "One.\n\nTwo." });
  assert.deepEqual(problems, {});
  assert.equal(answers.organisation, "Sample Widgets");
  assert.equal(answers.summary, "One. Two.");
});

test("names cannot carry headings, mentions or links", () => {
  for (const organisation of ["### Which organisation was breached?", "@someone", "Sample <b>", "[Sample](x)"]) {
    assert.ok(read({ organisation }).problems.organisation, organisation);
  }
  assert.ok(read({ parent: "@someone" }).problems.parent);
  assert.ok(read({ third_party: "#5" }).problems.third_party);
});

test("the summary cannot carry mentions, headings or web addresses", () => {
  assert.ok(read({ summary: "Ask @someone." }).problems.summary);
  assert.ok(read({ summary: "### Public link(s)" }).problems.summary);
  assert.ok(read({ summary: "See example.com.au for more." }).problems.summary);
  assert.ok(read({ summary: "x".repeat(301) }).problems.summary);
});

test("links are checked one by one, so nothing else can ride along", () => {
  const sources = "https://www.abc.net.au/a\n### What information was leaked in the breach?\nNames";
  assert.ok(read({ sources }).problems.sources);
  assert.ok(read({ sources: "" }).problems.sources);
  assert.ok(read({ sources: "https://a.com.au/1 https://b.com.au/2 https://c.com.au/3 https://d.com.au/4" }).problems.sources);
  assert.ok(read({ sources: "https://www.abc.net.au/a https://abc.net.au/a/" }).problems.sources);
});

test("link problems mirror validate.check_url", () => {
  assert.equal(linkProblem("https://www.abc.net.au/news/1?x=2"), null);
  assert.equal(linkProblem("Https://www.abc.net.au/news/1"), null);
  assert.equal(linkProblem("HTTPS://www.abc.net.au/news/1"), null);
  assert.match(linkProblem("http://www.abc.net.au/news/1"), /https/);
  assert.match(linkProblem("www.abc.net.au/news/1"), /https/);
  assert.match(linkProblem("https://user@abc.net.au/"), /username/);
  assert.match(linkProblem("https://abc.net.au:8443/"), /port/);
  assert.match(linkProblem("https://localhost/"), /ordinary website/);
  assert.match(linkProblem("https://xn--80ak6aa92e.com/"), /ordinary website/);
  assert.match(linkProblem("https://abc.net.au/a#b"), /# sign/);
  assert.match(linkProblem("https://www.abc.net.au/@someone"), /@ sign/);
  assert.match(linkProblem("https://www.abc.net.au/news/1?by=@someone"), /@ sign/);
  assert.match(linkProblem("https://abc.net.au/a<b>"), /characters/);
  assert.match(linkProblem(`https://abc.net.au/${"a".repeat(300)}`), /under 300/);
});

test("dates are checked", () => {
  assert.ok(read({ disclosed: "" }).problems.disclosed);
  assert.ok(read({ disclosed: "2026-02-30" }).problems.disclosed);
  assert.ok(read({ disclosed: "17/12/2026" }).problems.disclosed);
  assert.ok(read({ disclosed: "2026-12-19" }).problems.disclosed);
  assert.ok(read({ disclosed: "1999-12-31" }).problems.disclosed);
  assert.ok(read({ occurred: "2026-12-18" }).problems.occurred);
  assert.ok(read({ occurred: "1989-12-31" }).problems.occurred);
  assert.deepEqual(read({ occurred: "2026-12-01" }).problems, {});
});

test("what a date means is dropped when there is no date", () => {
  const { answers, problems } = read({ occurred_is: "It's the exact day it happened" });
  assert.deepEqual(problems, {});
  assert.equal(answers.occurred_is, "");
  assert.ok(read({ occurred: "2026-12-01", occurred_is: "Someday" }).problems.occurred_is);
});

test("choices must come from the lists", () => {
  assert.ok(read({ sector: "Retail" }).problems.sector);
  assert.ok(read({ sector: "" }).problems.sector);
  assert.ok(read({ data_exposed: [] }).problems.data_exposed);
  assert.ok(read({ data_exposed: ["Names", "Secrets"] }).problems.data_exposed);
});

test("the information choices are written in the list's order, each once", () => {
  const { answers } = read({ data_exposed: ["Passwords", "Names", "Passwords"] });
  assert.deepEqual(answers.data_exposed, ["Names", "Passwords"]);
});

test("the privacy box must be ticked", () => {
  assert.ok(read({ privacy: "" }).problems.privacy);
});
