"use strict";

// Treat only explicit list items as facts. Prose around a list never enters memory.
function parseAboutYou(source) {
  const groups = [];
  let heading = "", group = null, fence = null, markdownFence = null;
  const known = ["who i am", "what i'm working on", "how i like answers", "interests and context"];
  const lines = source.replace(/\r\n?/g, "\n").trim().split("\n");
  // Chat apps sometimes wrap the entire answer in a Markdown code block.
  const wrapper = lines[0]?.trim().match(/^(`{3,}|~{3,})(?:markdown|md)?\s*$/i);
  if (wrapper && lines.at(-1)?.trim() === wrapper[1]) {
    lines.shift(); lines.pop();
  }
  for (const [index, raw] of lines.entries()) {
    const line = raw.trim().replace(/^(?:>\s*)+/, "").trim();
    const fenceMark = line.match(/^(`{3,}|~{3,})/);
    if (fence) {
      if (line[0] === fence[0] && line.length >= fence.length && [...line].every(c => c === fence[0])) fence = null;
      continue;
    }
    if (markdownFence && line === markdownFence) { markdownFence = null; continue; }
    if (fenceMark) {
      if (/^(?:`{3,}|~{3,})(?:markdown|md)\s*$/i.test(line)) markdownFence = fenceMark[1];
      else fence = fenceMark[1];
      continue;
    }
    const bullet = line.match(/^(?:[-*+•–]|\d+[.)])\s+(.+)$/u);
    if (bullet) {
      const fact = bullet[1].replace(/^\[[ xX]\]\s*/, "").trim();
      if (!fact || /^[-*_\s]+$/.test(fact)) continue;
      if (!group) { group = {heading, facts: []}; groups.push(group); }
      group.facts.push(fact);
      continue;
    }
    const atx = line.match(/^#{1,6}\s+(.+?)(?:\s+#+)?$/);
    const bold = line.match(/^(\*\*|__)(.+?)\1:?$/);
    const plain = line.replace(/:$/, "").replace(/’/g, "'").toLowerCase();
    const setext = line && /^\s*(?:={3,}|-{3,})\s*$/.test(lines[index + 1] || "");
    if (atx || bold || known.includes(plain) || setext) {
      heading = (atx?.[1] || bold?.[2] || line).replace(/^(\*\*|__)(.+)\1$/, "$2").replace(/:$/, "").trim();
      group = null;
    }
  }
  return groups;
}
if (typeof module !== "undefined") module.exports = {parseAboutYou};
