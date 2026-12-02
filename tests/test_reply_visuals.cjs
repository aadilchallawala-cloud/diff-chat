"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const markdown = require("../static/vendor/markdown-it.min.js")({html: false});
const {parse, streamText} = require("../static/visual-data.js");

test("the examples sent to participants are valid visuals", () => {
  const prompt = fs.readFileSync(path.join(__dirname, "../prompts/interactive_replies.md"), "utf8");
  const examples = markdown.parse(prompt, {}).filter(token => token.type === "fence" && token.info === "diff-ui")
    .map(token => parse(token.content));
  assert.deepEqual(examples.map(item => item.type), ["chart", "diagram", "slider"]);
  assert.equal(examples[2].calculate(5), 13);
});

const slider = {type: "slider", title: "Estimate", input: "Input", output: "Total",
  min: -10, max: 10, step: 0.25, value: 0};
const from = spec => parse(JSON.stringify(spec));

test("sliders evaluate arithmetic with the usual precedence and report undefined results", () => {
  for (const [expression, x, expected] of [
    ["-x^2", 3, -9], ["(-x)^2", 3, 9], ["2^-x", 2, 0.25], ["2**3^2", 0, 512],
    ["x/2*3+0.5-1e-2", 5, 7.99], ["3 * (x + 4)", -2, 6], ["1/x", 0, null], ["10^400", 0, null],
  ]) assert.equal(from({...slider, formula: expression}).calculate(x), expected, expression);
  for (const formula of ["", "2x", "2 +", "x.toString()", "alert(1)", "x = 5", "x 1", "(x+1", "1 / / 2"]) {
    assert.equal(from({...slider, formula}), null, formula);
  }
});

test("out-of-range controls and malformed or oversized figures fall back to Markdown", () => {
  for (const change of [{max: -10}, {value: 11}, {step: 0}, {step: 21}, {input: false}]) {
    assert.equal(from({...slider, formula: "x", ...change}), null);
  }
  const chart = {type: "chart", title: "Change", points: [["First", -2], ["Second", 0]]};
  assert.equal(from(chart).style, "bar");
  assert.equal(from({...chart, style: "line"}).points[0][1], -2);
  for (const change of [{style: "pie"}, {unit: {}}, {points: Array(33).fill(["a", 1])}, {points: [["a", 4], ["b", "8 kg"]]}]) {
    assert.equal(from({...chart, ...change}), null);
  }
  assert.equal(parse("null"), null);
  assert.equal(parse("{\"title\":"), null);
  assert.equal(parse(JSON.stringify(chart) + " ".repeat(17_000)), null);
  assert.equal(from({type: "diagram", title: "Process", steps: [["First", "Begin"], ["Second", ""]]}), null);
  assert.equal(parse("diagram: Process\nFirst | Begin\nSecond"), null);
  assert.deepEqual(parse("Diagram: Trip\nStart | Choose A | B\nEnd | Park.").steps,
    [["Start", "Choose A | B"], ["End", "Park."]]);
});

test("streaming hides only visual fences, including incomplete and adjacent blocks", () => {
  const fence = String.fromCharCode(96).repeat(3);
  const start = "The result.\n\n" + fence + "diff-ui\n";
  assert.equal(streamText(start + "{\"type\":", markdown), "The result.\n\nPreparing visual…");
  const text = start + "{}\n" + fence + "\n\n~~~diff-ui\n{}\n~~~\n\nNext paragraph.";
  assert.equal(streamText(text, markdown), "The result.\n\nPreparing visual…\n\nPreparing visual…\n\nNext paragraph.");
  const example = fence + "`md\n" + start + "{}\n" + fence + "\n" + fence + "`";
  assert.equal(streamText(example, markdown), example);
  assert.equal(streamText("Inline `diff-ui`.", markdown), "Inline `diff-ui`.");
});
