(() => {
  "use strict";
  const make = (tag, text) => {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const request = (method, ...args) => new Promise((resolve, reject) =>
    window.trialBridge[method](...args, raw => {
      try {
        const data = JSON.parse(raw);
        if (method !== "animalConfig" && data.error) throw new Error(data.error);
        resolve(data);
      } catch (error) { reject(error); }
    }));

  async function open() {
    if (document.getElementById("animal-dialog")) return;
    const initial = await request("animalConfig");
    if (document.getElementById("animal-dialog")) return;
    const dialog = make("dialog"); dialog.id = "animal-dialog";
    dialog.setAttribute("aria-label", "Animal analysis");
    const title = make("h2", "Animal analysis");
    const note = make("p", "Include one recording per animal, condition and phase in session metadata.");
    const form = make("div"); form.className = "animal-form";
    function select(label, values, selected) {
      const wrapper = make("label", label), input = make("select");
      input.add(new Option("Choose…", ""));
      values.forEach(value => input.add(new Option(value, value)));
      input.value = selected || "";
      wrapper.append(input); form.append(wrapper); return input;
    }
    function checklist(label, values, selected) {
      const box = make("fieldset"), legend = make("legend", label);
      box.append(legend);
      values.forEach(value => {
        const row = make("label"), check = make("input");
        check.type = "checkbox"; check.value = value;
        check.checked = (selected || []).includes(value);
        row.append(check, document.createTextNode(value)); box.append(row);
      });
      form.append(box);
      return () => [...box.querySelectorAll("input:checked")].map(input => input.value);
    }
    const plan = initial.plan || {};
    const design = select("Design", ["between-subjects", "within-subjects"], plan.design);
    const conditions = checklist("Conditions", initial.conditions, plan.conditions);
    const phases = checklist("Phases", initial.phases, plan.phases);
    if (!initial.conditions.length) {
      note.textContent += " Assign a condition in Session metadata.";
    }
    if (!initial.phases.length) {
      note.textContent += " Assign phases and import the recordings to load phase results.";
    }
    const shortcut = make("button", "Edit session metadata…");
    shortcut.onclick = () => { dialog.close(); document.dispatchEvent(new Event("animal-edit-metadata")); };
    const message = make("p"); message.setAttribute("role", "alert");
    const controls = make("footer"), cancel = make("button", "Close");
    const disable = make("button", "Disable analysis"), apply = make("button", "Apply and preview");
    apply.className = "primary";
    controls.append(cancel, disable, apply);
    const preview = make("section"); preview.className = "animal-preview";
    const chartBox = make("details"); chartBox.className = "animal-chart-panel"; chartBox.open = true;
    const chartSummary = make("summary", "Visual comparison plot");
    const chartTools = make("div"); chartTools.className = "animal-chart-tools";
    const metricWrap = make("label", "Metric ");
    const metricSelect = make("select"); metricSelect.className = "animal-chart-metric";
    metricSelect.setAttribute("aria-label", "Plot metric");
    metricWrap.append(metricSelect);
    const axisWrap = make("label", "Connect pairs ");
    const axisSelect = make("select"); axisSelect.className = "animal-chart-axis";
    axisSelect.setAttribute("aria-label", "Paired line grouping");
    axisSelect.add(new Option("Phases within treatment", "phase"));
    axisSelect.add(new Option("Treatments within phase", "condition"));
    axisWrap.append(axisSelect); axisWrap.hidden = true;
    const chartLegend = make("div"); chartLegend.className = "animal-chart-legend";
    chartTools.append(metricWrap, axisWrap, chartLegend);
    const chartCanvas = make("div"); chartCanvas.className = "animal-chart-canvas";
    const chartReadout = make("div"); chartReadout.className = "animal-chart-readout";
    chartReadout.setAttribute("aria-live", "polite");
    chartBox.append(chartSummary, chartTools, chartCanvas, chartReadout);
    const sorting = make("details"); sorting.className = "animal-sorting";
    const sortLabel = make("summary", "Sort rules");
    const sortRules = make("div");
    const addSort = make("button", "Add sort rule");
    const resetSort = make("button", "Reset sorting");
    sorting.append(sortLabel, sortRules, addSort, resetSort);
    const tabs = make("nav"), scroller = make("div"); scroller.className = "animal-scroll";
    const table = make("table"); scroller.append(table);
    const paging = make("footer"), count = make("span");
    const previous = make("button", "Previous"), next = make("button", "Next");
    paging.append(count, previous, next); preview.append(chartBox, tabs, sorting, scroller, paging);
    preview.hidden = true;
    const sheets = [["pooled_metrics.csv", "Pooled metrics"], ["condition_comparison.csv", "Condition comparison"],
      ["animal_metrics.csv", "Animal metrics"], ["analysis_audit.csv", "Analysis audit"]];
    let selected = sheets[0][0], offset = 0, timer, drawGeneration = 0, chartGeneration = 0;
    let selectedPlotMetric = "", selectedPairAxis = "";
    let currentRules = [], currentHeaders = [];

    function formatPlotValue(value, decimals) {
      if (value == null) return "Unavailable";
      return decimals === 0 ? String(Math.round(value)) : Number(value).toFixed(decimals);
    }

    function renderSvgChart(data) {
      chartCanvas.replaceChildren();
      chartReadout.replaceChildren();
      chartLegend.replaceChildren();
      const prevMetric = data.metric;
      metricSelect.replaceChildren();
      for (const opt of data.metrics) {
        metricSelect.add(new Option(opt.label, opt.id));
      }
      metricSelect.value = prevMetric;
      selectedPlotMetric = prevMetric;
      selectedPairAxis = data.pair_axis;
      axisWrap.hidden = !data.can_choose_axis;
      if (data.can_choose_axis) axisSelect.value = data.pair_axis;

      const dotKey = make("span", "Individual animal"); dotKey.className = "legend-dot";
      chartLegend.append(dotKey);
      if (data.animals.some(a => a.segments.length > 0)) {
        const lineKey = make("span", "Within-animal pair"); lineKey.className = "legend-line";
        chartLegend.append(lineKey);
      }
      if (data.has_pooled) {
        const poolKey = make("span", "Pooled value (ratio of sums)"); poolKey.className = "legend-pool";
        chartLegend.append(poolKey);
      }

      const hasObservations = data.animals.some(a => a.points.some(p => p && p.value != null));
      if (!data.cells.length || (!hasObservations && !data.cells.some(c => c.pooled?.value != null))) {
        const empty = make(
          "p",
          "No eligible numeric observations for " + data.metric_label
          + ". Check Analysis audit for excluded, unimported, or ambiguous recordings."
        );
        empty.className = "animal-chart-empty";
        chartCanvas.append(empty);
        return;
      }

      const ns = "http://www.w3.org/2000/svg";
      const svgEl = (tag, attrs = {}, cls = "") => {
        const node = document.createElementNS(ns, tag);
        for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
        if (cls) node.setAttribute("class", cls);
        return node;
      };

      const colStep = Math.max(135, Math.min(190, Math.floor(820 / Math.max(1, data.cells.length))));
      const padLeft = 64, padRight = 28, padTop = 20, padBottom = 56;
      const plotWidth = Math.max(280, data.cells.length * colStep);
      const plotHeight = 188;
      const width = padLeft + plotWidth + padRight;
      const height = padTop + plotHeight + padBottom;
      const ySpan = (data.y_max - data.y_min) || 1;
      const yOf = val => padTop + (1 - (val - data.y_min) / ySpan) * plotHeight;
      const xCenter = idx => padLeft + (idx + 0.5) * (plotWidth / data.cells.length);

      const svg = svgEl("svg", {
        viewBox: `0 0 ${width} ${height}`,
        role: "img",
        "aria-label": `${data.metric_label} across ${data.cells.length} condition and phase groups`
      }, "animal-chart-svg");

      // Horizontal gridlines and Y ticks
      for (const tick of data.ticks) {
        const y = yOf(tick);
        svg.append(svgEl("line", {x1: padLeft, y1: y, x2: padLeft + plotWidth, y2: y}, "chart-grid"));
        const label = svgEl("text", {x: padLeft - 8, y: y + 4, "text-anchor": "end"}, "chart-tick");
        label.textContent = data.decimals === 0 ? String(tick) : tick.toFixed(2).replace(/\.00$/, "");
        svg.append(label);
      }

      // Group dividers and X labels
      data.cells.forEach((cell, i) => {
        const cx = xCenter(i);
        if (i > 0 && cell.group_key !== data.cells[i - 1].group_key) {
          const boundaryX = (xCenter(i - 1) + cx) / 2;
          svg.append(svgEl("line", {
            x1: boundaryX, y1: padTop - 4, x2: boundaryX, y2: padTop + plotHeight + 8
          }, "chart-group-divider"));
        }
        const xText = svgEl("text", {x: cx, y: padTop + plotHeight + 20, "text-anchor": "middle"}, "chart-xlabel");
        xText.textContent = cell.label.length > 24 ? cell.label.slice(0, 22) + "…" : cell.label;
        const titleNode = svgEl("title"); titleNode.textContent = cell.label;
        xText.append(titleNode);
        const nText = svgEl("text", {x: cx, y: padTop + plotHeight + 36, "text-anchor": "middle"}, "chart-sublabel");
        nText.textContent = `N = ${cell.valid_n}`;
        svg.append(xText, nText);

        if (cell.pooled && cell.pooled.value != null) {
          const py = yOf(cell.pooled.value);
          const barGroup = svgEl("g", {tabindex: "0", role: "button"}, "chart-pool-mark");
          const pDesc = `${cell.label} · Pooled ${formatPlotValue(cell.pooled.value, data.decimals)}`
            + ` (${cell.pooled.numerator} ${cell.pooled.numerator_unit} / `
            + `${cell.pooled.denominator} ${cell.pooled.denominator_unit} · N = ${cell.pooled.valid_animal_n})`;
          barGroup.setAttribute("aria-label", pDesc);
          const barTitle = svgEl("title"); barTitle.textContent = pDesc;
          barGroup.append(
            barTitle,
            svgEl("line", {x1: cx - 22, y1: py, x2: cx + 22, y2: py}, "chart-pool-bar"),
            svgEl("polygon", {
              points: `${cx},${py - 5} ${cx + 5},${py} ${cx},${py + 5} ${cx - 5},${py}`
            }, "chart-pool-diamond")
          );
          const showPool = () => {
            clearHighlight();
            chartReadout.replaceChildren(
              make("strong", "Pooled · " + cell.label + ": "),
              make(
                "span",
                `${formatPlotValue(cell.pooled.value, data.decimals)} `
                + `(${cell.pooled.numerator} ${cell.pooled.numerator_unit} / `
                + `${cell.pooled.denominator} ${cell.pooled.denominator_unit} · `
                + `valid animal N = ${cell.pooled.valid_animal_n})`
              )
            );
          };
          barGroup.addEventListener("pointerenter", showPool);
          barGroup.addEventListener("focus", showPool);
          barGroup.addEventListener("click", showPool);
          svg.append(barGroup);
        }
      });

      // Deterministic horizontal spread per cell so identical values stay individually clickable
      const ranksByCell = data.cells.map((_, idx) =>
        data.animals
          .map((a, aIdx) => (a.points[idx] && a.points[idx].value != null ? aIdx : -1))
          .filter(aIdx => aIdx >= 0)
      );
      const pointCoords = data.animals.map((animal, aIdx) =>
        data.cells.map((_, cIdx) => {
          const pt = animal.points[cIdx];
          if (!pt || pt.value == null) return null;
          const peers = ranksByCell[cIdx];
          const pos = peers.indexOf(aIdx);
          const step = peers.length > 1 ? Math.min(7, 28 / (peers.length - 1)) : 0;
          const dx = peers.length > 1 ? (pos - (peers.length - 1) / 2) * step : 0;
          return {x: xCenter(cIdx) + dx, y: yOf(pt.value)};
        })
      );

      const animalNodes = new Map();
      const focusableAnimals = [];
      let pinnedAnimal = null;

      function describeAnimal(animal) {
        const parts = data.cells.map((cell, idx) => {
          const pt = animal.points[idx];
          if (!pt) return null;
          if (pt.value == null) return `${cell.label}: ${pt.reason || "Unavailable"}`;
          const frac = pt.fraction ? ` (${pt.fraction})` : "";
          const src = pt.source ? ` [${pt.source}]` : "";
          return `${cell.label}: ${formatPlotValue(pt.value, data.decimals)}${frac}${src}`;
        }).filter(Boolean);
        return parts.join("  →  ");
      }

      function clearHighlight() {
        for (const nodes of animalNodes.values()) {
          for (const el of nodes) {
            el.classList.remove("active-animal", "dim-animal");
          }
        }
      }

      function highlightAnimal(animalId) {
        const target = data.animals.find(a => a.id === animalId);
        if (!target) {
          clearHighlight();
          return;
        }
        for (const [id, nodes] of animalNodes.entries()) {
          const active = id === animalId;
          for (const el of nodes) {
            el.classList.toggle("active-animal", active);
            el.classList.toggle("dim-animal", !active);
          }
        }
        chartReadout.replaceChildren(
          make("strong", `ID ${target.id} · `),
          make("span", describeAnimal(target))
        );
      }

      // Draw connecting lines first so dots sit cleanly on top
      const lineLayer = svgEl("g");
      const dotLayer = svgEl("g");
      data.animals.forEach((animal, aIdx) => {
        const coords = pointCoords[aIdx];
        const nodes = [];
        for (const [fromIdx, toIdx] of animal.segments) {
          const p1 = coords[fromIdx], p2 = coords[toIdx];
          if (!p1 || !p2) continue;
          const line = svgEl("line", {
            x1: p1.x, y1: p1.y, x2: p2.x, y2: p2.y
          }, "animal-pair-line");
          line.addEventListener("pointerenter", () => highlightAnimal(animal.id));
          line.addEventListener("click", () => { pinnedAnimal = animal.id; highlightAnimal(animal.id); });
          nodes.push(line);
          lineLayer.append(line);
        }
        let addedFocusStop = false;
        data.cells.forEach((cell, cIdx) => {
          const coord = coords[cIdx];
          const pt = animal.points[cIdx];
          if (!coord || !pt) return;
          const dot = svgEl("circle", {
            cx: coord.x,
            cy: coord.y,
            r: 5,
            tabindex: !addedFocusStop && focusableAnimals.length === 0 ? "0" : "-1"
          }, "animal-dot");
          const tip = `ID ${animal.id} · ${cell.label}: ${formatPlotValue(pt.value, data.decimals)}`
            + (pt.fraction ? ` (${pt.fraction})` : "")
            + (pt.source ? ` · ${pt.source}` : "");
          dot.setAttribute("aria-label", tip);
          const t = svgEl("title"); t.textContent = tip;
          dot.append(t);
          dot.addEventListener("pointerenter", () => highlightAnimal(animal.id));
          dot.addEventListener("focus", () => { pinnedAnimal = animal.id; highlightAnimal(animal.id); });
          dot.addEventListener("click", () => { pinnedAnimal = animal.id; highlightAnimal(animal.id); });
          if (!addedFocusStop) {
            addedFocusStop = true;
            const focusIdx = focusableAnimals.length;
            focusableAnimals.push({id: animal.id, dot});
            dot.addEventListener("keydown", event => {
              let nextIdx = focusIdx;
              if (event.key === "ArrowRight" || event.key === "ArrowDown") nextIdx++;
              else if (event.key === "ArrowLeft" || event.key === "ArrowUp") nextIdx--;
              else if (event.key === "Home") nextIdx = 0;
              else if (event.key === "End") nextIdx = focusableAnimals.length - 1;
              else return;
              event.preventDefault();
              const targetStop = focusableAnimals[nextIdx];
              if (targetStop) {
                focusableAnimals.forEach(item => item.dot.setAttribute("tabindex", "-1"));
                targetStop.dot.setAttribute("tabindex", "0");
                targetStop.dot.focus();
              }
            });
          }
          nodes.push(dot);
          dotLayer.append(dot);
        });
        animalNodes.set(animal.id, nodes);
      });
      svg.append(lineLayer, dotLayer);
      svg.addEventListener("pointerleave", () => {
        if (pinnedAnimal) highlightAnimal(pinnedAnimal);
        else {
          clearHighlight();
          if (focusableAnimals.length) {
            chartReadout.textContent = "Hover or click an animal marker or pooled bar to inspect individual values and sources.";
          }
        }
      });
      chartCanvas.append(svg);
      chartReadout.textContent = "Hover or click an animal marker or pooled bar to inspect individual values and sources.";
    }

    async function drawChart() {
      const gen = ++chartGeneration;
      try {
        const data = await request("animalChart", selectedPlotMetric, selectedPairAxis);
        if (!dialog.open || gen !== chartGeneration) return;
        renderSvgChart(data);
      } catch (error) {
        if (dialog.open && gen === chartGeneration) message.textContent = error.message;
      }
    }
    metricSelect.onchange = () => {
      selectedPlotMetric = metricSelect.value;
      drawChart();
    };
    axisSelect.onchange = () => {
      selectedPairAxis = axisSelect.value;
      drawChart();
    };
    async function saveSort(rules) {
      const tableName = selected;
      // Accept the next edit only once the controls show the saved rule set.
      preview.inert = true;
      try {
        if (rules === null) await request("animalResetSort", tableName);
        else await request("animalSort", tableName, JSON.stringify(rules));
        offset = 0;
        await draw();
      } catch (error) {
        message.textContent = error.message;
      } finally {
        preview.inert = false;
      }
    }
    function moveRule(index, step) {
      const reordered = currentRules.slice();
      const [rule] = reordered.splice(index, 1);
      reordered.splice(index + step, 0, rule);
      saveSort(reordered);
    }
    function drawRules() {
      sortRules.replaceChildren();
      const selectedKeys = new Set(currentRules.map(rule => rule.column));
      currentRules.forEach((rule, i) => {
        const row = make("div");
        row.append(make("span", String(i + 1) + "."));
        const select = make("select");
        select.setAttribute("aria-label", "Sort column");
        for (const [key, label] of currentHeaders) {
          if (!selectedKeys.has(key) || key === rule.column) select.add(new Option(label, key));
        }
        if (!currentHeaders.some(([key]) => key === rule.column)) {
          select.add(new Option(rule.column + " (outside current scope)", rule.column));
        }
        select.value = rule.column;
        const direction = make("select");
        direction.setAttribute("aria-label", "Sort direction");
        direction.add(new Option("Ascending", "asc"));
        direction.add(new Option("Descending", "desc"));
        direction.value = rule.descending ? "desc" : "asc";
        function changeRule() {
          const updated = currentRules.slice();
          updated[i] = {column: select.value, descending: direction.value === "desc"};
          saveSort(updated);
        }
        select.onchange = changeRule;
        direction.onchange = changeRule;
        const up = make("button", "↑"), down = make("button", "↓");
        up.title = "Move rule up"; down.title = "Move rule down";
        up.disabled = i === 0; down.disabled = i === currentRules.length - 1;
        up.onclick = () => moveRule(i, -1);
        down.onclick = () => moveRule(i, 1);
        const remove = make("button", "Remove");
        remove.onclick = () => saveSort(currentRules.filter((_, index) => index !== i));
        row.append(select, direction, up, down, remove);
        sortRules.append(row);
      });
      addSort.disabled = currentHeaders.every(([key]) => selectedKeys.has(key));
    }
    addSort.onclick = () => {
      const candidate = currentHeaders.find(([key]) => !currentRules.some(rule => rule.column === key));
      if (candidate) saveSort([...currentRules, {column: candidate[0], descending: false}]);
    };
    resetSort.onclick = () => saveSort(null);
    async function draw() {
      const generation = ++drawGeneration;
      const pageOffset = offset;
      try {
        const data = await request("animalPage", selected, pageOffset, 100);
        if (!dialog.open || generation !== drawGeneration) return;
        table.replaceChildren();
        const head = table.createTHead().insertRow();
        currentRules = data.sort_rules;
        currentHeaders = data.headers.map((key, i) => [key, data.display_headers[i]]);
        drawRules();
        sorting.inert = false;
        table.inert = false;
        data.display_headers.forEach((label, i) => {
          const th = make("th"), button = make("button", label);
          const rule = currentRules.find(item => item.column === data.headers[i]);
          if (rule) {
            const priority = currentRules.indexOf(rule) + 1;
            button.dataset.rank = (rule.descending ? "▼" : "▲") + priority;
            button.setAttribute("aria-label", label + ", priority " + priority +
              (rule.descending ? ", descending" : ", ascending"));
            if (priority === 1) th.setAttribute("aria-sort", rule.descending ? "descending" : "ascending");
          }
          button.title = "Sort by this column. Use Sort rules to set tie-breakers.";
          button.onclick = () => saveSort([{column: data.headers[i], descending: rule ? !rule.descending : false}]);
          th.append(button); head.append(th);
        });
        const body = table.createTBody();
        data.rows.forEach((row, rowIndex) => {
          const tr = body.insertRow();
          row.forEach((value, columnIndex) => {
            const cell = tr.insertCell();
            const evidence = data.cell_details[rowIndex][columnIndex];
            if (evidence) {
              const details = make("details");
              details.append(make("summary", value), make("div", evidence));
              cell.append(details);
            } else {
              cell.textContent = value;
            }
          });
        });
        count.textContent = data.total ? `${offset + 1}–${Math.min(offset + 100, data.total)} of ${data.total}` : "No rows";
        previous.disabled = offset === 0; next.disabled = offset + 100 >= data.total;
        [...tabs.children].forEach((button, i) => button.classList.toggle("active", sheets[i][0] === selected));
      } catch (error) { if (dialog.open && generation === drawGeneration) message.textContent = error.message; }
    }
    sheets.forEach(([key, label]) => {
      const button = make("button", label); button.onclick = () => {
        selected = key;
        offset = 0;
        sorting.inert = true;
        table.inert = true;
        draw();
      };
      tabs.append(button);
    });
    previous.onclick = () => { offset = Math.max(0, offset - 100); draw(); };
    next.onclick = () => { offset += 100; draw(); };
    function setWorking(working) {
      apply.disabled = working;
      disable.disabled = working;
      shortcut.disabled = working;
      for (const control of form.querySelectorAll("select,input")) control.disabled = working;
    }
    async function wait() {
      try {
        const state = await request("animalConfig");
        if (!dialog.open) return;
        if (state.busy) {
          timer = setTimeout(wait, 150);
          return;
        }
        setWorking(false);
        if (state.error) message.textContent = state.error;
        else if (state.ready) {
          message.textContent = `${state.selected_count} of ${state.audit_count} recordings selected for this analysis.`;
          if (state.selected_count < state.audit_count) {
            message.textContent += " Open Analysis audit for recording values and selection reasons.";
          }
          preview.hidden = false;
          await Promise.all([draw(), drawChart()]);
        }
      } catch (error) {
        setWorking(false);
        message.textContent = error.message;
      }
    }
    async function submit(value) {
      setWorking(true);
      ++drawGeneration;
      preview.hidden = true;
      try {
        await request("animalApply", JSON.stringify(value));
        if (value === null) { dialog.close(); return; }
        message.textContent = "Building animal analysis…";
        await wait();
      } catch (error) {
        setWorking(false);
        message.textContent = error.message;
      }
    }
    apply.onclick = () => submit({design: design.value, conditions: conditions(), phases: phases()});
    disable.onclick = () => submit(null);
    cancel.onclick = () => dialog.close();
    dialog.addEventListener("close", () => {
      clearTimeout(timer);
      ++drawGeneration;
      request("animalDismiss").catch(() => {});
      dialog.remove();
    }, {once: true});
    dialog.append(title, note, form, shortcut, message, controls, preview);
    document.body.append(dialog); dialog.showModal();
    if (initial.error) message.textContent = initial.error;
    form.onchange = () => {
      if (!preview.hidden) {
        preview.hidden = true;
        message.textContent = "Apply and preview to use the edited configuration.";
      }
    };
    if (initial.ready) { preview.hidden = false; await Promise.all([draw(), drawChart()]); }
    else if (initial.busy) { setWorking(true); await wait(); }
  }
  window.animal = {open};
})();
