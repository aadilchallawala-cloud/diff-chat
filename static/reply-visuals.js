"use strict";

const replyVisuals = (() => {
  let nextId = 0;
  const numbers = new Intl.NumberFormat(undefined, {maximumSignificantDigits: 7});

  function amount(value, unit = "") {
    if (value === null) return "Undefined";
    if (/^[$€£¥₹]$/.test(unit)) return (value < 0 ? "−" : "") + unit + numbers.format(Math.abs(value));
    return numbers.format(Object.is(value, -0) ? 0 : value) + (unit && !/^[%°]/.test(unit) ? " " : "") + unit;
  }

  function svg(tag, attributes) {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
    return node;
  }

  function range(label, min, max, step, value, className) {
    const node = element("input", className);
    node.type = "range";
    node.setAttribute("aria-label", label);
    node.min = min;
    node.max = max;
    node.step = step;
    node.value = value;
    return node;
  }

  function dataTable(spec) {
    const table = element("table", "visual-table");
    table.setAttribute("aria-label", spec.title);
    const header = table.createTHead().insertRow();
    for (const label of ["Label", spec.unit ? "Value (" + spec.unit + ")" : "Value"]) {
      const th = element("th", "", label);
      th.scope = "col";
      header.append(th);
    }
    const body = table.createTBody();
    for (const [label, value] of spec.points) {
      const row = body.insertRow();
      row.insertCell().textContent = label;
      row.insertCell().textContent = amount(value);
    }
    return table;
  }

  function drawChart(figure, caption, spec) {
    const {points, style, unit} = spec;
    const values = points.map(point => point[1]);
    let low = Math.min(...values), high = Math.max(...values);
    if (style === "bar") {
      low = Math.min(0, low);
      high = Math.max(0, high);
      if (low === high) high = 1;
    } else if (low === high) {
      const pad = Math.abs(low) * 0.05 || 1;
      low -= pad;
      high += pad;
    }

    const view = element("div", "visual-chart");
    const readout = element("div", "visual-readout");
    const currentLabel = element("span"), currentValue = element("span", "visual-number");
    const cursor = range("Explore values in " + spec.title, 0, points.length - 1, 1, 0, "visual-cursor");
    function navigation(label, delta) {
      const button = element("button", "visual-nav");
      button.type = "button";
      button.title = label;
      button.setAttribute("aria-label", label);
      button.append(window.diffIcon("chevron"));
      button.addEventListener("click", () => {
        cursor.value = cursor.valueAsNumber + delta;
        inspect();
      });
      return button;
    }
    const previous = navigation("Previous value", -1), next = navigation("Next value", 1);
    const selection = element("div", "visual-selection");
    selection.append(previous, currentLabel, next);
    readout.append(selection, currentValue);
    const axes = element("div", "visual-axes");
    const scale = element("div", "visual-scale");
    scale.setAttribute("aria-hidden", "true");
    scale.append(element("span", "", amount(high)), element("span", "", amount(low)));
    const frame = element("div", "visual-plot");
    const width = 480, height = 128, inset = 5;
    const plot = svg("svg", {viewBox: "0 0 480 128", preserveAspectRatio: "none", "aria-hidden": "true"});
    const y = value => height - inset - (value - low) / (high - low) * (height - 2 * inset);
    const bin = width / points.length;
    const x = i => style === "bar" ? (i + 0.5) * bin : inset + i / (points.length - 1) * (width - 2 * inset);
    for (const row of [inset, height / 2, height - inset]) {
      plot.append(svg("line", {class: "visual-gridline", x1: 0, x2: width, y1: row, y2: row}));
    }
    if (low < 0 && high > 0) {
      plot.append(svg("line", {class: "visual-baseline", x1: 0, x2: width, y1: y(0), y2: y(0)}));
    }
    const bars = [];
    if (style === "bar") {
      const barWidth = Math.min(52, bin * 0.62);
      values.forEach((value, i) => {
        const bar = svg("rect", {class: "visual-bar", x: x(i) - barWidth / 2, y: Math.min(y(value), y(0)),
          width: barWidth, height: Math.max(1, Math.abs(y(value) - y(0))), rx: 2});
        bars.push(bar);
        plot.append(bar);
      });
    } else {
      plot.append(svg("polyline", {class: "visual-line", points: values.map((value, i) => x(i) + "," + y(value)).join(" ")}));
    }
    const marker = svg("line", {class: "visual-marker", y1: inset, y2: height - inset});
    const dot = svg("circle", {class: "visual-dot", r: 4});
    if (style === "line") plot.append(marker, dot);

    function inspect() {
      const i = cursor.valueAsNumber, [label, value] = points[i];
      currentLabel.textContent = label;
      currentValue.textContent = amount(value, unit);
      cursor.setAttribute("aria-valuetext", label + ", " + currentValue.textContent);
      previous.disabled = i === 0;
      next.disabled = i === points.length - 1;
      if (style === "bar") bars.forEach((bar, index) => bar.classList.toggle("is-current", index === i));
      else {
        marker.setAttribute("x1", x(i));
        marker.setAttribute("x2", x(i));
        dot.setAttribute("cx", x(i));
        dot.setAttribute("cy", y(value));
      }
    }
    cursor.addEventListener("input", inspect);
    cursor.addEventListener("pointermove", event => {
      if (event.pointerType !== "mouse" || event.buttons) return;
      const box = frame.getBoundingClientRect();
      const pos = (event.clientX - box.left) / box.width;
      const index = style === "bar" ? Math.floor(pos * points.length) :
        Math.round((pos * width - inset) / (width - 2 * inset) * (points.length - 1));
      cursor.value = Math.max(0, Math.min(points.length - 1, index));
      inspect();
    });
    frame.append(plot, cursor);
    const ends = element("div", "visual-endpoints");
    ends.setAttribute("aria-hidden", "true");
    if (style === "bar" && points.length <= 8) {
      ends.classList.add("visual-categories");
      for (const [label] of points) ends.append(element("span", "", label));
    } else {
      ends.append(element("span", "", points[0][0]));
      if (points.length > 8) ends.append(element("span", "", points[Math.floor(points.length / 2)][0]));
      ends.append(element("span", "", points[points.length - 1][0]));
    }
    axes.append(scale, frame, ends);
    view.append(readout, axes);
    inspect();

    const table = dataTable(spec);
    table.hidden = true;
    const toggle = element("button", "visual-mode", "View data");
    toggle.type = "button";
    toggle.setAttribute("aria-expanded", "false");
    table.id = caption.id + "-data";
    toggle.setAttribute("aria-controls", table.id);
    toggle.addEventListener("click", () => {
      table.hidden = !table.hidden;
      view.hidden = !table.hidden;
      toggle.textContent = table.hidden ? "View data" : "View chart";
      toggle.setAttribute("aria-expanded", String(!table.hidden));
    });
    caption.append(toggle);
    figure.append(view, table);
  }

  function drawDiagram(figure, id, spec) {
    const flow = element("div", "visual-flow");
    flow.setAttribute("role", "tablist");
    flow.setAttribute("aria-label", spec.title + " steps");
    const detail = element("div", "visual-detail");
    detail.id = id + "-detail";
    detail.setAttribute("role", "tabpanel");
    detail.tabIndex = 0;
    const tabs = spec.steps.map(([label], i) => {
      const tab = element("button", "visual-step");
      tab.type = "button";
      tab.setAttribute("role", "tab");
      tab.setAttribute("aria-controls", detail.id);
      tab.id = id + "-step-" + i;
      const marker = element("span", "visual-step-number", String(i + 1));
      tab.append(marker, element("span", "", label));
      tab.addEventListener("click", () => select(i));
      tab.addEventListener("keydown", event => {
        const last = spec.steps.length - 1;
        const previous = (i + last) % (last + 1), next = (i + 1) % (last + 1);
        const targets = {Home: 0, End: last, ArrowLeft: previous, ArrowUp: previous, ArrowRight: next, ArrowDown: next};
        if (!Object.hasOwn(targets, event.key)) return;
        event.preventDefault();
        select(targets[event.key]);
        tabs[targets[event.key]].focus();
      });
      flow.append(tab);
      return tab;
    });
    function select(index) {
      tabs.forEach((tab, i) => {
        tab.setAttribute("aria-selected", String(i === index));
        tab.tabIndex = i === index ? 0 : -1;
      });
      detail.setAttribute("aria-labelledby", tabs[index].id);
      detail.textContent = spec.steps[index][1];
    }
    select(0);
    figure.append(flow, detail);
  }

  function drawSlider(figure, id, spec) {
    const control = range(spec.input, spec.min, spec.max, spec.step, spec.value, "visual-range");
    control.id = id + "-input";
    const output = element("output", "visual-number");
    output.setAttribute("for", control.id);
    output.setAttribute("aria-label", spec.output);
    const result = element("div", "visual-readout");
    result.append(element("span", "", spec.output), output);
    const row = element("div", "visual-input-label");
    const label = element("label", "", spec.input);
    label.htmlFor = control.id;
    const current = element("span");
    row.append(label, current);
    const bounds = element("div", "visual-endpoints");
    bounds.setAttribute("aria-hidden", "true");
    bounds.append(element("span", "", amount(spec.min, spec.inputUnit)), element("span", "", amount(spec.max, spec.inputUnit)));
    function update() {
      const x = control.valueAsNumber;
      current.textContent = amount(x, spec.inputUnit);
      output.value = amount(spec.calculate(x), spec.unit);
      control.setAttribute("aria-valuetext", current.textContent);
      control.style.setProperty("--fill", 100 * ((x - spec.min) / (spec.max - spec.min)) + "%");
    }
    control.addEventListener("input", update);
    update();
    const calculation = element("details", "visual-calculation");
    calculation.append(element("summary", "", "How it’s calculated"),
      element("div", "", spec.output + " = " + spec.formula), element("div", "", "x = " + spec.input));
    figure.append(result, row, control, bounds, calculation);
  }

  function render(source) {
    const spec = visualData.parse(source);
    if (!spec) return null;
    const figure = element("figure", "reply-visual");
    const id = "reply-visual-" + ++nextId;
    const caption = element("figcaption", "visual-caption");
    caption.id = id;
    const label = element("span", "visual-title", spec.title);
    label.id = id + "-title";
    figure.setAttribute("aria-labelledby", label.id);
    caption.append(label);
    figure.append(caption);
    if (spec.type === "chart") drawChart(figure, caption, spec);
    else if (spec.type === "diagram") drawDiagram(figure, id, spec);
    else drawSlider(figure, id, spec);
    return figure;
  }

  return {render};
})();
