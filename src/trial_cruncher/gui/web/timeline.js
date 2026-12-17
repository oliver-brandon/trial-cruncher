/* The Python review projection owns scores, classifications and trial eligibility. */
(() => {
  const element = (tag, className, text) => {
    const item = document.createElement(tag);
    if (className) item.className = className;
    if (text != null) item.textContent = text;
    return item;
  };

  function describe(point, width) {
    const choice = point.correct ? "Correct" : "Incorrect";
    const outcome = point.rewarded ? "rewarded" : "unrewarded";
    const time = point.time == null ? "Time unavailable" : point.time + " s";
    const error = point.classification && !point.correct ? point.classification + " error" : "";
    const rolling = point.rolling == null ? "" :
      "Rolling accuracy " + point.rolling.toFixed(4) + " (" + point.rolling_correct + "/" + width + ")";
    return [choice + ", " + outcome, error, time, point.source, rolling].filter(Boolean).join("  ·  ");
  }

  function drawCurve(plot, points) {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 " + points.length + " 1");
    svg.setAttribute("preserveAspectRatio", "none");
    svg.setAttribute("aria-hidden", "true");
    svg.classList.add("rolling-line");
    const coords = [];
    points.forEach((point, i) => {
      if (point.rolling == null) return;
      coords.push((i + 0.5) + "," + (1 - point.rolling));
      const dot = element("span", "rolling-point");
      dot.style.left = (i + 0.5) / points.length * 100 + "%";
      dot.style.top = (1 - point.rolling) * 100 + "%";
      plot.append(dot);
    });
    const line = document.createElementNS(ns, "polyline");
    line.setAttribute("points", coords.join(" "));
    line.setAttribute("vector-effect", "non-scaling-stroke");
    svg.append(line);
    plot.append(svg);
    if (!coords.length) plot.append(element("span", "curve-note", "No full window on this page"));
  }

  function render(box, content, table, options) {
    const data = content.timeline;
    if (!data) return;
    if (data.message) {
      box.append(element("p", "timeline-message", data.message));
      return;
    }
    if (!data.points?.length) return;
    const {points, metrics, criterion, phase} = data;
    const root = element("section", "trial-timeline");
    root.setAttribute("aria-label", "Trial timeline");
    const toolbar = element("div", "timeline-tools");
    const metricLabel = element("label", "", "Highlight ");
    const select = element("select");
    select.id = "timeline-metric";
    select.append(new Option("All trials", ""));
    for (const [id, info] of Object.entries(metrics)) {
      const fraction = info.fraction ? " (" + info.fraction + ")" : "";
      select.append(new Option(info.label + fraction, id));
    }
    select.value = metrics[options.metric] ? options.metric : "";
    metricLabel.append(select);
    const windowLabel = element("label", "rolling-label", "Rolling proportion correct ");
    const width = element("input");
    width.id = "rolling-window";
    width.type = "number";
    width.min = 1;
    width.max = data.max_window;
    width.value = data.window;
    width.setAttribute("aria-label", "Rolling window in trials");
    width.onchange = () => {
      if (!width.checkValidity() || !width.value) {
        width.value = data.window;
        return;
      }
      if (Number(width.value) !== data.window) options.onWindow(Number(width.value));
    };
    width.onkeydown = event => { if (event.key === "Enter") width.blur(); };
    windowLabel.append(width, " trials");
    const criterionText = criterion != null ? "Criterion · Trial " + criterion :
      phase ? "Criterion not reached" : "Phase unassigned";
    toolbar.append(metricLabel, windowLabel, element("span", "criterion-label", criterionText));
    const evidence = element("div", "timeline-evidence");
    evidence.setAttribute("aria-live", "polite");
    const legend = element("div", "timeline-legend");
    legend.append(element("span", "filled-mark", "Rewarded"), element("span", "open-mark", "Unrewarded"));
    if (phase) {
      legend.append(element("span", "before-key", "Perseverative errors"));
      if (criterion != null) legend.append(element("span", "after-key", "Regressive errors"));
    } else {
      legend.append(element("span", "muted", "Assign a phase and re-import for error classes and strategies."));
    }
    const chart = element("div", "trial-chart");
    const axis = element("div", "trial-axis");
    for (const label of ["1", "0.5", "0", "Correct", "Incorrect", "Trial"]) {
      axis.append(element("span", "", label));
    }
    const scroll = element("div", "timeline-scroll");
    const plot = element("div", "trial-plot");
    plot.style.minWidth = points.length * 23 + "px";
    const curve = element("div", "rolling-plot");
    drawCurve(curve, points);
    const readout = element("div", "trial-readout");
    readout.setAttribute("aria-live", "polite");
    const markers = [];
    const rows = Array.from(table.tBodies[0].rows);
    const labels = points.map(point => describe(point, data.window));
    let pinned = 0;
    let previous = -1;

    function show(i) {
      if (previous >= 0) {
        markers[previous].classList.remove("current");
        markers[previous + 1]?.classList.remove("successor");
        rows[previous].classList.remove("current-trial");
      }
      previous = i;
      const point = points[i];
      const info = metrics[select.value];
      const role = point.roles[select.value];
      const extra = info?.pair && role != null ?
        "  ·  " + point.trial + "→" + (point.trial + 1) + (role ? " success" : " eligible, unsuccessful") : "";
      readout.replaceChildren(element("strong", "", "Trial " + point.trial), element("span", "", labels[i] + extra));
      markers[i].classList.add("current");
      if (info?.pair && role != null) markers[i + 1]?.classList.add("successor");
      rows[i].classList.add("current-trial");
    }
    function pin(i) {
      markers[pinned].tabIndex = -1;
      pinned = i;
      markers[i].tabIndex = 0;
      show(i);
    }
    points.forEach((point, i) => {
      const marker = element("button", "trial-marker");
      marker.type = "button";
      marker.dataset.trial = point.trial;
      marker.tabIndex = i === 0 ? 0 : -1;
      marker.setAttribute("aria-label", "Trial " + point.trial + ". " + labels[i]);
      marker.title = marker.getAttribute("aria-label");
      if (phase) marker.classList.add(criterion != null && point.trial > criterion ? "after" : "before");
      if (point.trial === criterion) marker.classList.add("criterion");
      const mark = element("span", point.correct ? "correct" : "incorrect");
      mark.classList.add("choice-mark", point.rewarded ? "rewarded" : "unrewarded");
      marker.append(mark, element("span", "trial-number", point.trial));
      marker.onpointerenter = () => show(i);
      marker.onfocus = marker.onclick = () => pin(i);
      marker.onkeydown = event => {
        let next = i;
        if (event.key === "ArrowRight") next++;
        else if (event.key === "ArrowLeft") next--;
        else if (event.key === "Home") next = 0;
        else if (event.key === "End") next = markers.length - 1;
        else return;
        event.preventDefault();
        markers[next]?.focus();
      };
      rows[i].onclick = () => {
        pin(i);
        markers[i].scrollIntoView({block: "nearest", inline: "nearest"});
      };
      markers.push(marker);
      plot.append(marker);
    });
    plot.onpointerleave = () => show(pinned);
    plot.append(curve);
    scroll.append(plot);
    chart.append(axis, scroll);

    function highlight() {
      const key = select.value;
      const info = metrics[key];
      const hits = [], eligible = [];
      legend.querySelectorAll(".evidence-key").forEach(item => item.remove());
      for (const [i, point] of points.entries()) {
        const role = point.roles[key];
        const label = info?.pair ? point.trial + "→" + (point.trial + 1) : String(point.trial);
        if (role != null) eligible.push(label);
        if (role) hits.push(label);
        for (const cell of [markers[i], rows[i]]) {
          cell.classList.toggle("dimmed", !!info && role == null);
          cell.classList.toggle("hit", role === true);
          cell.classList.toggle("eligible", role === false);
        }
      }
      evidence.hidden = !info;
      evidence.replaceChildren();
      if (info) {
        const value = info.value == null ? "Unavailable" :
          info.fraction || key.includes("trials_per_minute") ? info.value.toFixed(4) : String(info.value);
        const score = element("strong", "", value + (info.fraction ? " (" + info.fraction + ")" : ""));
        evidence.append(score, element("span", "", info.reason || info.description));
        if (info.value != null) {
          legend.append(element("span", "evidence-key hit-key", info.pair ? "Successful start" : "Contributes"));
          if (info.fraction) {
            legend.append(element("span", "evidence-key eligible-key", info.pair ? "Other eligible start" : "Denominator only"));
          }
          const scope = content.total > points.length ? " on this page" : "";
          const caption = info.pair ? "Successful pairs" : "Contributing trials";
          const list = element("details", "trial-contributors");
          list.append(element("summary", "", caption + scope + " (" + hits.length + ")"));
          list.append(element("div", "", hits.join(", ") || "None"));
          if (info.fraction) {
            list.append(element("div", "", (info.pair ? "Eligible pairs" : "Eligible trials") + scope + ": " + (eligible.join(", ") || "None")));
          }
          evidence.append(list);
        }
      }
      show(pinned);
    }
    select.onchange = () => { options.onMetric(select.value); highlight(); };
    root.append(toolbar, evidence, legend, chart, readout);
    box.append(root);
    highlight();
  }
  window.TrialTimeline = {render};
})();
