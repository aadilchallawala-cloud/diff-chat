"use strict";

const visualData = (() => {
  const smallText = (value, limit) => typeof value === "string" && value.trim().length > 0 && value.length <= limit;
  const numeric = value => Number.isFinite(value) && Math.abs(value) <= 1e15;
  const operators = {
    "+": (a, b) => a + b, "-": (a, b) => a - b,
    "*": (a, b) => a * b, "/": (a, b) => a / b, "^": (a, b) => a ** b,
  };

  // A calculator has one variable and five arithmetic operators. Parse the
  // expression once. Only the closures built here run when the slider moves.
  function formula(source) {
    if (!smallText(source, 160)) return null;
    const tokens = source.match(/(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?|\*\*|[^\s]/gu) || [];
    const precedence = {"+": 1, "-": 1, "*": 2, "/": 2, "^": 4};
    let index = 0;
    function read(minimum) {
      const token = tokens[index++];
      let left;
      if (token === "+" || token === "-") {
        const child = read(3);
        left = token === "-" ? x => -child(x) : child;
      } else if (token === "(") {
        left = read(0);
        if (tokens[index++] !== ")") throw new Error("Expected closing parenthesis");
      } else if (token === "x") {
        left = x => x;
      } else {
        const number = Number(token);
        if (!Number.isFinite(number)) throw new Error("Expected a number or x");
        left = () => number;
      }
      while (index < tokens.length) {
        const next = tokens[index] === "**" ? "^" : tokens[index];
        const rank = precedence[next];
        if (!rank || rank < minimum) break;
        index++;
        const right = read(next === "^" ? rank : rank + 1);
        const previous = left;
        left = x => operators[next](previous(x), right(x));
      }
      return left;
    }
    try {
      const calculate = read(0);
      if (index !== tokens.length) return null;
      return x => {
        const result = calculate(x);
        return Number.isFinite(result) ? result : null;
      };
    } catch {
      return null;
    }
  }

  function pairs(items, limit, validSecond) {
    return Array.isArray(items) && items.length >= 2 && items.length <= limit &&
      items.every(row => Array.isArray(row) && row.length === 2 && smallText(row[0], 72) && validSecond(row[1]));
  }

  function parse(source) {
    if (typeof source !== "string" || source.length > 16_384) return null;
    let spec;
    const trimmed = source.trim();
    if (/^diagram:/i.test(trimmed)) {
      const [heading, ...lines] = trimmed.split(/\r?\n/);
      const steps = lines.filter(line => line.trim()).map(line => {
        const split = line.indexOf("|");
        return split < 0 ? null : [line.slice(0, split).trim(), line.slice(split + 1).trim()];
      });
      spec = {type: "diagram", title: heading.slice(8).trim(), steps};
    } else {
      try { spec = JSON.parse(trimmed); } catch { return null; }
    }
    if (!smallText(spec?.title, 120)) return null;
    const {type, title, unit = ""} = spec;
    if (typeof unit !== "string" || unit.length > 24) return null;
    if (type === "chart") {
      const {style = "bar", points} = spec;
      if (!["bar", "line"].includes(style) || !pairs(points, 32, numeric)) return null;
      return {type, title, style, unit, points};
    }
    if (type === "diagram") {
      if (!pairs(spec.steps, 12, detail => smallText(detail, 600))) return null;
      return {type, title, steps: spec.steps};
    }
    if (type === "slider") {
      const {input, inputUnit = "", output, min, max, value = min, step = (max - min) / 100} = spec;
      if (!smallText(input, 72) || !smallText(output, 72) || typeof inputUnit !== "string" || inputUnit.length > 24) return null;
      if (![min, max, step, value].every(numeric) || min >= max || step <= 0 ||
          step > max - min || min + step === min || value < min || value > max) return null;
      const calculate = formula(spec.formula);
      if (!calculate) return null;
      return {type, title, input, inputUnit, output, min, max, value, step, unit, formula: spec.formula, calculate};
    }
    return null;
  }

  // Keep a structured reply legible while its JSON arrives. Markdown's own
  // token ranges distinguish real fences from fenced examples and inline code.
  function streamText(text, markdown) {
    if (!text.includes("diff-ui")) return text;
    const fences = markdown.parse(text, {}).filter(token => token.type === "fence" && token.info.trim() === "diff-ui");
    if (!fences.length) return text;
    const lines = text.split("\n"), result = [];
    let next = 0;
    for (const {map: [start, end]} of fences) {
      if (next < start) result.push(lines.slice(next, start).join("\n"));
      result.push("Preparing visual…");
      next = end;
    }
    if (next < lines.length) result.push(lines.slice(next).join("\n"));
    return result.join("\n");
  }

  return {parse, streamText};
})();
if (typeof module !== "undefined") module.exports = visualData;
