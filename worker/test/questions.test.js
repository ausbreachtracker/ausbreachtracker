// The website form must ask exactly what GitHub's issue form asks, or
// intake.py would not be able to read its reports.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { QUESTIONS, SECTORS, OCCURRED_KINDS, DATA_TYPES, PRIVACY_LABEL } from "../src/questions.js";

const TEMPLATE = new URL("../../.github/ISSUE_TEMPLATE/report-a-breach.yml", import.meta.url);

/** (label by id, options by id) read without a YAML library, as tools/tests/test_intake.py does. */
function formFields() {
  const labels = {}, options = {};
  let current = null, inOptions = false;
  for (const line of readFileSync(TEMPLATE, "utf8").split("\n")) {
    const stripped = line.trim();
    if (stripped.startsWith("- type:")) { current = null; inOptions = false; }
    else if (stripped.startsWith("id: ")) { current = stripped.slice(4).trim(); inOptions = false; }
    else if (current && stripped.startsWith("label: ") && !(current in labels)) labels[current] = stripped.slice(7).trim();
    else if (current && stripped === "options:") { inOptions = true; options[current] = []; }
    else if (inOptions && stripped.startsWith("- ") && !stripped.startsWith("- label:")) options[current].push(stripped.slice(2).trim());
    else if (inOptions && stripped && !stripped.startsWith("- ")) inOptions = false;
  }
  return { labels, options };
}

test("every question is worded as on GitHub's form", () => {
  const { labels } = formFields();
  for (const [field, question] of Object.entries(QUESTIONS)) assert.equal(labels[field], question, field);
});

test("the choices are the same, in the same order", () => {
  const { options } = formFields();
  assert.deepEqual(options.sector, SECTORS);
  assert.deepEqual(options.occurred_is, OCCURRED_KINDS);
  assert.deepEqual(options.data_exposed, DATA_TYPES);
});

test("the privacy tick box says the same", () => {
  assert.ok(readFileSync(TEMPLATE, "utf8").includes(`- label: ${PRIVACY_LABEL}`));
});
