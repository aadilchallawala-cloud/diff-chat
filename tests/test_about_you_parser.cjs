const {test} = require("node:test");
const assert = require("node:assert/strict");
const {parseAboutYou} = require("../static/about-you-parser.js");

test("review includes only listed facts, under the writer’s headings", () => {
  const reply = [
    "Here’s a profile based on our conversations:", "", "```markdown", "## Who I am",
    ">   - I study design.", " +  I live in a fictional city.", "A stray explanatory line.",
    "**What I’m making:**", "  * [x] A printed journal.", "", "How I like answers:", "1) Use examples.",
    "• Keep it brief.", "```", "", "```js", "- This code is not a fact.", "```",
    "Hope that helps! Let me know if you need more."
  ].join("\r\n");
  assert.deepEqual(parseAboutYou(reply), [
    {heading:"Who I am", facts:["I study design.", "I live in a fictional city."]},
    {heading:"What I’m making", facts:["A printed journal."]},
    {heading:"How I like answers", facts:["Use examples.", "Keep it brief."]}
  ]);
});

test("supports setext headings and fenced whole replies, ignores prose-only replies", () => {
  assert.deepEqual(parseAboutYou("```\nPets\n===\n- One cat.\n\n```"), [{heading:"Pets",facts:["One cat."]}]);
  assert.deepEqual(parseAboutYou("Here is what I know:\n- Likes oolong.\nYou're welcome."), [{heading:"",facts:["Likes oolong."]}]);
  assert.deepEqual(parseAboutYou("An introduction.\n## Heading\nNo facts in this reply."), []);
});
