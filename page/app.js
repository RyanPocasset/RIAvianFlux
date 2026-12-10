/* Rhode Island Avian Flux: weekly page. Reads data/index.json, data/weeks/<week>.json, data/trends.json and the
   AGIKS habitat layer in static/. Everything is computed ahead by the pipeline except the predicted-use surface,
   which is drawn here from each habitat unit's occupancy and the grid's habitat densities. */
(() => {
  "use strict";
  const $ = (s, el = document) => el.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const pct = (x, d = 0) => (x == null || isNaN(x) ? "–" : (100 * x).toFixed(d) + "%");
  const pp = (x, d = 1) => (x == null || isNaN(x) ? "–" : (x > 0 ? "+" : x < 0 ? "−" : "±") + Math.abs(100 * x).toFixed(d) + " pts");
  const num = (x, d = 1) => (x == null || isNaN(x) ? "–" : Number(x).toFixed(d));
  const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const d8 = (iso) => { const [y, m, d] = iso.split("-").map(Number); return { y, m, d }; };
  const weekLabel = (e) => {
    const a = d8(e.start), b = d8(e.end);
    const left = `${MONTHS[a.m - 1]} ${a.d}`, right = a.m === b.m ? `${b.d}` : `${MONTHS[b.m - 1]} ${b.d}`;
    return `${left} – ${right}, ${b.y}`;
  };
  // credible change: the pipeline's flag (98% interval excludes zero; habitats also need a 10-point move)
  const credPao = (dp) => (!dp ? 0 : dp.length > 3 ? dp[3] : dp[1] > 0 ? 1 : dp[2] < 0 ? -1 : 0);
  const credTheta = (sp, j, k) => (sp.d_flag ? sp.d_flag[j][k] : sp.d_lo[j][k] > 0 ? 1 : sp.d_hi[j][k] < 0 ? -1 : 0);
  const S = { index: null, doc: null, trends: null, grid: null, legend: null, riwap: {}, sp: null, sort: { key: "pao", asc: false }, open: null };

  async function getJSON(url, optional = false) {
    try {
      const r = await fetch(url, { cache: "no-cache" });
      if (!r.ok) throw new Error(`${url}: ${r.status}`);
      return await r.json();
    } catch (e) {
      if (optional) return null;
      throw e;
    }
  }

  // ------------------------------------------------------------------------------------------ boot
  async function boot() {
    const [index, legend, grid, outlines, hmap, trends, riwap] = await Promise.all([
      getJSON("data/index.json"), getJSON("static/habitat_classes.json"), getJSON("static/grid.json"),
      getJSON("static/outlines.json"), getJSON("static/habitat_map.json"),
      getJSON("data/trends.json", true), getJSON("static/riwap_status.json", true)]);
    Object.assign(S, { index, legend, grid, trends, riwap: (riwap && riwap.status) || {} });
    $("#built").textContent = index.built ? ` Updated ${index.built.replace("T", " ").replace("+00:00", " UTC")}.` : "";
    const sel = $("#week");
    if (!index.weeks.length) {
      // no bird data yet: show the habitat layer and say what's coming
      $("#tiles").innerHTML = '<div class="tile" style="grid-column:1/-1"><div class="k">Waiting for the first bird data</div>' +
        '<div class="s">The weekly run fills this page in once the eBird key is in place. The newest week appears after the first run, ' +
        'and about eight weeks of history follow over the next day. The map shows the AGIKS habitat layer the model uses.</div></div>';
      ["#habitat-sec", "#species-sec", "#moves-sec"].forEach((id) => ($(id).hidden = true));
      document.querySelectorAll(".weekbar, .map-controls").forEach((el) => (el.hidden = true));
      S.units = S.legend.classes.map((c) => ({ key: c.key, label: c.label, short: c.short, color: c.color, members: [c.key] }));
      initMap(outlines, hmap);
      $("#map-legend").innerHTML = `<div class="items">${S.legend.classes.map((c) => `<span title="${esc(c.label)}"><span class="sw" style="background:${c.color}"></span>${esc(c.short)}</span>`).join("")}</div>`;
      return;
    }
    sel.innerHTML = index.weeks.map((e) => `<option value="${e.week}">${weekLabel(e)}</option>`).join("");
    const params = new URLSearchParams(location.search);
    const want = params.get("week");
    sel.value = index.weeks.some((e) => e.week === want) ? want : index.weeks[0].week;
    S.sp = params.get("sp") || null;
    sel.addEventListener("change", () => loadWeek(sel.value));
    $("#prev").addEventListener("click", () => step(1));
    $("#next").addEventListener("click", () => step(-1));
    $("#sp-search").addEventListener("input", renderSpecies);
    $("#sp-changed").addEventListener("change", renderSpecies);
    initMap(outlines, hmap);
    await loadWeek(sel.value);
  }

  function step(delta) {
    const i = S.index.weeks.findIndex((e) => e.week === $("#week").value) + delta;
    if (i >= 0 && i < S.index.weeks.length) { $("#week").value = S.index.weeks[i].week; loadWeek(S.index.weeks[i].week); }
  }

  async function loadWeek(w) {
    const doc = await getJSON(`data/weeks/${w}.json`);
    S.doc = doc;
    S.units = doc.units || S.legend.classes.map((c) => ({ key: c.key, label: c.label, short: c.short, color: c.color, members: [c.key] }));
    S.sIndex = {};
    (doc.species?.codes || []).forEach((c, j) => (S.sIndex[c] = j));
    S.names = Object.assign({}, S.trends?.names || {}, doc.names || {});
    S.open = null;
    const i = S.index.weeks.findIndex((e) => e.week === w);
    $("#prev").disabled = i >= S.index.weeks.length - 1;
    $("#next").disabled = i <= 0;
    renderHeader(); renderTiles(); renderHabitat(); renderSpecies(); renderMoves();
    fillMapSpecies();
    if (S.sp && !(S.sp in S.sIndex)) S.sp = null;
    $("#map-species").value = S.sp || "";
    updateMap();
    renderPanel();
    updateURL();
  }

  function updateURL() {
    const p = new URLSearchParams();
    p.set("week", S.doc.week);
    if (S.sp) p.set("sp", S.sp);
    history.replaceState(null, "", `?${p}`);
  }

  const nm = (c) => (S.names[c] ? S.names[c][0] : c);
  const sci = (c) => (S.names[c] ? S.names[c][1] : "");
  const statusTag = (c) => {
    const s = S.riwap[c];
    return s ? ` <span class="tag ${s === "SGCN" ? "sgcn" : ""}" title="RI Wildlife Action Plan">${esc(s)}</span>` : "";
  };

  // ------------------------------------------------------------------------------------------ header and tiles
  function renderHeader() {
    const d = S.doc, ch = $("#status");
    ch.textContent = d.status === "final" ? "Final" : "Provisional";
    ch.className = `chip ${d.status}`;
    ch.title = d.status === "final" ? "Late checklists are in and sampling is complete."
      : "Late checklists and sampling are still coming in; numbers can shift.";
    const e = d.effort;
    $("#weekmeta").textContent = `${e.sites} sites · ${e.visits} visits` +
      (e.coverage < 1 ? ` · sampling ${pct(e.coverage)} complete` : "");
    const notes = [];
    if (!d.model) notes.push(d.note || "Too few sites to model this week.");
    else if (!d.species?.d_pao) notes.push("No previous week to compare against, so flux isn't shown for this week.");
    if (e.saturated?.length) notes.push(`eBird's checklist feed hit its 200-list cap on ${e.saturated.length} county-day(s); some visits there may be missing.`);
    $("#weeknote").hidden = !notes.length;
    $("#weeknote").textContent = notes.join(" ");
  }

  function renderTiles() {
    const d = S.doc, sp = d.species, tiles = [];
    const e = d.effort;
    tiles.push(["Hotspot sites", e.sites, `${e.visits} visits, ${e.candidate_sites} hotspots passed the gate`]);
    if (sp) {
      const atSites = sp.det_sites.filter((v) => v > 0).length;
      tiles.push(["Species at sites", atSites, `${d.statewide.species} reported in RI this week`]);
      if (sp.d_pao) {
        const up = sp.d_pao.filter((x) => credPao(x) > 0).length, dn = sp.d_pao.filter((x) => credPao(x) < 0).length;
        tiles.push(["Credible shifts in area used", `▲${up} ▼${dn}`, "98% interval of the change excludes zero"]);
      }
    } else {
      tiles.push(["Species reported in RI", d.statewide.species, "eBird daily lists"]);
    }
    tiles.push(["Arrivals", d.arrivals.length, d.statewide.arrivals_checked ? "first in RI in 3+ weeks" : "first in RI in the weeks on hand"]);
    const deps = d.departures || [];
    tiles.push(["Credible departures", deps.filter((x) => x.credible).length, `${deps.length} on sites last week, unreported this week`]);
    const cl = (d.classes || []).filter((c) => c.bc && c.site_eq >= 3);
    if (cl.length) {
      const top = cl.reduce((a, b) => (b.bc[0] - b.bc_floor > a.bc[0] - a.bc_floor ? b : a));
      const u = S.units.find((x) => x.key === top.key);
      tiles.push(["Biggest habitat change", u.short, `community change ${num(top.bc[0], 2)} vs noise ${num(top.bc_floor, 2)}`]);
    }
    $("#tiles").innerHTML = tiles.map(([k, v, s]) =>
      `<div class="tile"><div class="k">${esc(k)}</div><div class="v">${esc(v)}</div><div class="s">${esc(s)}</div></div>`).join("");
  }

  // ------------------------------------------------------------------------------------------ habitat flux
  function bcBar(c) {
    if (!c.bc) return "–";
    const W = 120, x = (v) => 4 + Math.min(1, v) * (W - 8);
    const above = c.bc[1] > c.bc_floor;
    return `<svg width="${W}" height="16" role="img" aria-label="Bray-Curtis ${num(c.bc[0], 2)}, noise ${num(c.bc_floor, 2)}">
      <line x1="4" x2="${W - 4}" y1="8" y2="8" stroke="${css("--grid")}" stroke-width="6" stroke-linecap="round"/>
      <line x1="${x(c.bc[1])}" x2="${x(c.bc[2])}" y1="8" y2="8" stroke="${above ? css("--accent") : css("--neutral")}" stroke-width="2"/>
      <circle cx="${x(c.bc[0])}" cy="8" r="4" fill="${above ? css("--accent") : css("--neutral")}"/>
      <line x1="${x(c.bc_floor)}" x2="${x(c.bc_floor)}" y1="1" y2="15" stroke="${css("--fg")}" stroke-width="1.5"/></svg>
      <span class="${above ? "" : "flat"}">${num(c.bc[0], 2)}</span>`;
  }

  function nameList(codes, max = 3) {
    if (!codes || !codes.length) return '<span class="flat">–</span>';
    const shown = codes.slice(0, max).map(nm).map(esc).join(", ");
    return codes.length > max ? `${shown} <span class="flat">+${codes.length - max}</span>` : shown;
  }

  function renderHabitat() {
    const d = S.doc, box = $("#habitat-table");
    if (!d.model) { box.innerHTML = `<div class="empty">${esc(d.note || "Not modelled this week.")}</div>`; return; }
    const hasPrev = !!d.species.d_pao;
    const rows = d.classes.map((c, i) => ({ c, u: S.units[i], i }));
    rows.sort((a, b) => (hasPrev ? ((b.c.bc ? b.c.bc[0] - b.c.bc_floor : -9) - (a.c.bc ? a.c.bc[0] - a.c.bc_floor : -9)) : b.c.site_eq - a.c.site_eq));
    let h = `<table><thead><tr><th>Habitat</th><th class="num" title="Sites' worth of this habitat among this week's sites (sum of densities)">Sampling support</th>
      <th class="num" title="Expected number of species using a site made entirely of this habitat">Species per site</th>
      <th class="num">Change</th><th title="Bray–Curtis dissimilarity between this week's and last week's occupancies; tick = noise floor">Community change</th>
      <th class="num" title="Species with a credible rise / drop in occupancy here (98% interval excludes zero, change of 10+ points)">▲ / ▼</th><th>Gained</th><th>Lost</th></tr></thead><tbody>`;
    for (const { c, u, i } of rows) {
      const thin = c.site_eq < 3;
      const dr = c.d_richness;
      const drCls = dr ? (dr[1] > 0 ? "up" : dr[2] < 0 ? "down" : "flat") : "flat";
      h += `<tr class="click ${thin ? "thin" : ""}" data-i="${i}" title="${esc(u.label)}">
        <td><span class="sw" style="background:${u.color}"></span>${esc(u.short)}${thin ? ' <span class="tag">thin data</span>' : ""}</td>
        <td class="num">${num(c.site_eq, 1)}</td>
        <td class="num">${num(c.richness[0], 1)} <span class="flat">(${num(c.richness[1], 1)}–${num(c.richness[2], 1)})</span></td>
        <td class="num ${drCls}">${dr ? (dr[0] >= 0 ? "+" : "−") + num(Math.abs(dr[0]), 1) : "–"}</td>
        <td>${bcBar(c)}</td>
        <td class="num">${c.up ? `<span class="up">${c.up.length}</span> / <span class="down">${c.down.length}</span>` : "–"}</td>
        <td class="names">${nameList(c.gained)}</td><td class="names">${nameList(c.lost)}</td></tr>`;
      if (S.open === i) h += `<tr class="detail"><td colspan="8"><div id="hab-detail"></div></td></tr>`;
    }
    box.innerHTML = h + "</tbody></table>";
    box.querySelectorAll("tr.click").forEach((tr) => tr.addEventListener("click", () => {
      const i = +tr.dataset.i;
      S.open = S.open === i ? null : i;
      renderHabitat();
    }));
    if (S.open != null) movers(S.open);
  }

  function movers(k) {
    const sp = S.doc.species, el = $("#hab-detail");
    if (!sp.d_theta) { el.innerHTML = '<div class="empty">No previous week to compare against.</div>'; return; }
    const rows = sp.codes.map((c, j) => ({ c, j, d: sp.d_theta[j][k], lo: sp.d_lo[j][k], hi: sp.d_hi[j][k], th: sp.theta[j][k], f: credTheta(sp, j, k) }))
      .filter((r) => r.d != null && Math.abs(r.d) > 0.005)
      .sort((a, b) => (Math.abs(b.f) - Math.abs(a.f)) || Math.abs(b.d) - Math.abs(a.d)).slice(0, 16);
    if (!rows.length) { el.innerHTML = '<div class="empty">No species moved noticeably in this habitat.</div>'; return; }
    rows.sort((a, b) => b.d - a.d);
    const u = S.units[k];
    const W = Math.min(760, el.clientWidth || 700), lab = 170, rowH = 20, H = rows.length * rowH + 34;
    const ext = Math.max(0.1, d3.max(rows, (r) => Math.max(Math.abs(r.lo), Math.abs(r.hi))));
    const x = d3.scaleLinear().domain([-ext, ext]).range([lab, W - 16]).nice();
    const svg = d3.create("svg").attr("width", W).attr("height", H).attr("role", "img")
      .attr("aria-label", `Change in occupancy of ${u.short} by species`);
    svg.append("g").attr("class", "axis").attr("transform", `translate(0,${H - 20})`)
      .call(d3.axisBottom(x).ticks(6).tickFormat((v) => (v > 0 ? "+" : "") + Math.round(v * 100)));
    svg.append("line").attr("x1", x(0)).attr("x2", x(0)).attr("y1", 6).attr("y2", H - 20).attr("stroke", css("--zero"));
    const g = svg.selectAll("g.r").data(rows).join("g").attr("transform", (r, i) => `translate(0,${14 + i * rowH})`);
    const col = (r) => (r.f > 0 ? css("--up") : r.f < 0 ? css("--down") : css("--neutral"));
    g.append("text").attr("x", lab - 8).attr("y", 4).attr("text-anchor", "end").text((r) => nm(r.c));
    g.append("line").attr("class", "ci").attr("x1", (r) => x(r.lo)).attr("x2", (r) => x(r.hi)).attr("stroke", col);
    g.append("circle").attr("cx", (r) => x(r.d)).attr("r", 4.5).attr("fill", col);
    g.append("title").text((r) => `${nm(r.c)}: ${pp(r.d)} (98% interval ${pp(r.lo)} to ${pp(r.hi)}); now ${pct(r.th)}`);
    el.innerHTML = `<div class="muted" style="margin:6px 0">Change in occupancy of a site made entirely of <b>${esc(u.short)}</b>, percentage points, with 98% intervals. Coloured = credible: the interval excludes zero and the change is at least 10 points.</div>`;
    el.appendChild(svg.node());
  }

  // ------------------------------------------------------------------------------------------ species
  function speciesRows() {
    const sp = S.doc.species;
    if (!sp) return [];
    const st = S.doc.statewide.days || {};
    return sp.codes.map((c, j) => {
      const best = sp.theta[j].reduce((bi, v, i, a) => (v > a[bi] ? i : bi), 0);
      return { c, j, name: nm(c), pao: sp.pao[j][0], lo: sp.pao[j][1], hi: sp.pao[j][2],
        dp: sp.d_pao ? sp.d_pao[j] : null, det: sp.det_sites[j], q: sp.q[j][0], days: st[c] || 0, best };
    }).filter((r) => r.det > 0 || credPao(r.dp) !== 0);
  }

  function renderSpecies() {
    const box = $("#species-table");
    if (!S.doc.species) { box.innerHTML = '<div class="empty">Not modelled this week.</div>'; return; }
    const q = $("#sp-search").value.trim().toLowerCase(), only = $("#sp-changed").checked;
    let rows = speciesRows().filter((r) => (!q || r.name.toLowerCase().includes(q) || r.c.includes(q)) &&
      (!only || credPao(r.dp) !== 0));
    const key = S.sort.key, dir = S.sort.asc ? 1 : -1;
    const val = { name: (r) => r.name, pao: (r) => r.pao, dp: (r) => (r.dp ? r.dp[0] : 0), det: (r) => r.det, q: (r) => r.q, days: (r) => r.days };
    rows.sort((a, b) => { const va = val[key](a), vb = val[key](b); return (va < vb ? -1 : va > vb ? 1 : 0) * dir; });
    const n = S.doc.effort.sites, nd = S.doc.effort.statewide_days || 7;
    const th = (k, label, cls = "", title = "") =>
      `<th class="${cls} ${S.sort.key === k ? "sorted" + (S.sort.asc ? " asc" : "") : ""}" data-k="${k}" title="${esc(title)}">${label}</th>`;
    const bar = (r) => {
      const W = 90, x = (v) => 2 + v * (W - 4);
      return `<svg width="${W}" height="12" aria-hidden="true"><rect x="2" y="4" width="${W - 4}" height="4" rx="2" fill="${css("--grid")}"/>
        <line x1="${x(r.lo)}" x2="${x(r.hi)}" y1="6" y2="6" stroke="${css("--accent")}" stroke-width="4" stroke-opacity=".35" stroke-linecap="round"/>
        <circle cx="${x(r.pao)}" cy="6" r="3.5" fill="${css("--accent")}"/></svg>`;
    };
    let h = `<table><thead><tr>${th("name", "Species")}${th("pao", "Area used", "num", "Proportion of Rhode Island's area used this week, with 90% interval")}<th></th>
      ${th("dp", "Change", "num", "Change in area used since last week")}${th("det", "Sites detected", "num", "Sites with at least one detection, of this week's sites")}
      ${th("q", "Detection", "num", "Chance of detecting it on a 1-hour visit to a used site")}${th("days", "Days in RI", "num", "Days this week it was reported anywhere in Rhode Island")}
      <th>Top habitat</th></tr></thead><tbody>`;
    for (const r of rows) {
      const f = credPao(r.dp), dc = f > 0 ? "up" : f < 0 ? "down" : "flat";
      const u = S.units[r.best];
      h += `<tr class="click" data-c="${r.c}"><td title="${esc(sci(r.c))}">${esc(r.name)}${statusTag(r.c)}</td>
        <td class="num">${pct(r.pao, r.pao < 0.1 ? 1 : 0)}</td><td>${bar(r)}</td>
        <td class="num ${dc}" title="${r.dp ? `98% interval ${pp(r.dp[1])} to ${pp(r.dp[2])}` : ""}">${r.dp ? pp(r.dp[0]) : "–"}</td>
        <td class="num">${r.det}/${n}</td><td class="num">${pct(r.q)}</td><td class="num">${r.days}/${nd}</td>
        <td><span class="sw" style="background:${u.color}"></span>${esc(u.short)}</td></tr>`;
    }
    box.innerHTML = h + `</tbody></table>${rows.length ? "" : '<div class="empty">No species match.</div>'}`;
    box.querySelectorAll("th[data-k]").forEach((t) => t.addEventListener("click", () => {
      const k = t.dataset.k;
      S.sort = { key: k, asc: S.sort.key === k ? !S.sort.asc : k === "name" };
      renderSpecies();
    }));
    box.querySelectorAll("tr.click").forEach((tr) => tr.addEventListener("click", () => selectSpecies(tr.dataset.c, true)));
  }

  function selectSpecies(code, scroll) {
    S.sp = code || null;
    $("#map-species").value = S.sp || "";
    renderPanel(); updateMap(); updateURL();
    if (scroll && S.sp) $("#species-panel").scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  function renderPanel() {
    const el = $("#species-panel");
    if (!S.sp || !(S.sp in S.sIndex)) { el.hidden = true; return; }
    const sp = S.doc.species, j = S.sIndex[S.sp], c = S.sp;
    const dp = sp.d_pao ? sp.d_pao[j] : null;
    const summed = (S.doc.detections[c] || []).reduce((a, x) => a + x[1], 0);
    el.hidden = false;
    el.innerHTML = `<button class="btn close" aria-label="Close">✕</button>
      <h3>${esc(nm(c))}${statusTag(c)}</h3><div class="sci">${esc(sci(c))}</div>
      <div class="row">
        <div class="stat"><div class="k">Area used</div><div class="v">${pct(sp.pao[j][0], 1)}</div><div class="muted">${pct(sp.pao[j][1], 1)}–${pct(sp.pao[j][2], 1)}</div></div>
        <div class="stat"><div class="k">Change since last week</div><div class="v ${credPao(dp) > 0 ? "up" : credPao(dp) < 0 ? "down" : ""}">${dp ? pp(dp[0]) : "–"}</div><div class="muted">${dp ? `${pp(dp[1])} to ${pp(dp[2])}` : ""}</div></div>
        <div class="stat"><div class="k">Detection, 1-hour visit</div><div class="v">${pct(sp.q[j][0])}</div><div class="muted">${pct(sp.q[j][1])}–${pct(sp.q[j][2])}</div></div>
        <div class="stat"><div class="k">Sites with detections</div><div class="v">${sp.det_sites[j]} of ${S.doc.effort.sites}</div><div class="muted">${summed} detections summed over visits</div></div>
        <div class="stat"><div class="k">Naive occupancy</div><div class="v">${pct(sp.naive[j])}</div><div class="muted">share of sites detected</div></div>
      </div>
      <div class="charts"><div id="ch-theta"></div><div id="ch-trend"></div></div>`;
    $(".close", el).addEventListener("click", () => selectSpecies(null));
    thetaChart($("#ch-theta"), j);
    trendChart($("#ch-trend"), c);
  }

  function thetaChart(el, j) {
    const sp = S.doc.species, units = S.units;
    const rows = units.map((u, k) => ({ u, k, t: sp.theta[j][k], lo: sp.theta_lo[j][k], hi: sp.theta_hi[j][k],
      prev: sp.d_theta ? sp.theta[j][k] - sp.d_theta[j][k] : null, eq: S.doc.classes[k].site_eq }));
    const W = Math.max(300, el.clientWidth || 420), lab = 150, rowH = 19, H = rows.length * rowH + 40;
    const x = d3.scaleLinear().domain([0, 1]).range([lab, W - 12]);
    const svg = d3.create("svg").attr("width", W).attr("height", H).attr("role", "img").attr("aria-label", "Occupancy by habitat");
    svg.append("text").attr("x", lab).attr("y", 11).attr("class", "muted").text("Occupancy of an all-habitat site (● this week, ○ last week)");
    svg.append("g").attr("class", "axis").attr("transform", `translate(0,${H - 18})`).call(d3.axisBottom(x).ticks(5).tickFormat(d3.format(".0%")));
    const g = svg.selectAll("g.r").data(rows).join("g").attr("transform", (r, i) => `translate(0,${24 + i * rowH})`)
      .attr("opacity", (r) => (r.eq < 3 ? 0.45 : 1));
    g.append("rect").attr("x", 0).attr("y", -6).attr("width", 9).attr("height", 9).attr("fill", (r) => r.u.color);
    g.append("text").attr("x", 14).attr("y", 3).text((r) => r.u.short);
    g.append("line").attr("class", "ci").attr("x1", (r) => x(r.lo)).attr("x2", (r) => x(r.hi)).attr("stroke", (r) => r.u.color);
    g.filter((r) => r.prev != null).append("circle").attr("cx", (r) => x(Math.max(0, r.prev))).attr("r", 4).attr("fill", "none").attr("stroke", css("--fg")).attr("stroke-width", 1.2);
    g.append("circle").attr("cx", (r) => x(r.t)).attr("r", 4).attr("fill", css("--fg"));
    g.append("title").text((r) => `${r.u.label}: ${pct(r.t)} (${pct(r.lo)}–${pct(r.hi)})${r.prev != null ? `; last week ${pct(r.prev)}` : ""}; support ${num(r.eq, 1)} sites`);
    el.innerHTML = ""; el.appendChild(svg.node());
  }

  function trendChart(el, c) {
    const T = S.trends;
    if (!T || !T.species[c]) { el.innerHTML = '<div class="empty">No trend yet.</div>'; return; }
    const pts = T.weeks.map((w, i) => ({ w, i, v: T.species[c].pao[i] })).filter((p) => p.v);
    if (pts.length < 2) { el.innerHTML = '<div class="empty">Trend appears once two weeks are in.</div>'; return; }
    const W = Math.max(260, el.clientWidth || 320), H = 210, m = { l: 40, r: 28, t: 22, b: 30 };
    const x = d3.scalePoint().domain(T.weeks).range([m.l, W - m.r]);
    const y = d3.scaleLinear().domain([0, Math.max(0.05, d3.max(pts, (p) => p.v[2]))]).nice().range([H - m.b, m.t]);
    const svg = d3.create("svg").attr("width", W).attr("height", H).attr("role", "img").attr("aria-label", "Area used by week");
    svg.append("text").attr("x", m.l).attr("y", 12).text("Area used by week, with 90% interval");
    svg.append("g").attr("class", "axis").attr("transform", `translate(${m.l},0)`).call(d3.axisLeft(y).ticks(4).tickFormat(d3.format(".0%")));
    const lab = (w) => { const e = S.index.weeks.find((x) => x.week === w); if (!e) return w; const a = d8(e.start); return `${MONTHS[a.m - 1]} ${a.d}`; };
    const every = Math.ceil(T.weeks.length / 6);
    svg.append("g").attr("class", "axis").attr("transform", `translate(0,${H - m.b})`)
      .call(d3.axisBottom(x).tickValues(T.weeks.filter((w, i) => i % every === 0)).tickFormat(lab));
    svg.append("path").datum(pts).attr("fill", css("--accent")).attr("fill-opacity", 0.15)
      .attr("d", d3.area().x((p) => x(p.w)).y0((p) => y(p.v[1])).y1((p) => y(p.v[2])));
    svg.append("path").datum(pts).attr("fill", "none").attr("stroke", css("--accent")).attr("stroke-width", 2)
      .attr("d", d3.line().x((p) => x(p.w)).y((p) => y(p.v[0])));
    svg.selectAll("circle.p").data(pts).join("circle").attr("cx", (p) => x(p.w)).attr("cy", (p) => y(p.v[0]))
      .attr("r", (p) => (p.w === S.doc.week ? 5 : 3)).attr("fill", css("--accent"))
      .append("title").text((p) => `${lab(p.w)}: ${pct(p.v[0], 1)} (${pct(p.v[1], 1)}–${pct(p.v[2], 1)})`);
    el.innerHTML = ""; el.appendChild(svg.node());
  }

  // ------------------------------------------------------------------------------------------ arrivals and departures
  function renderMoves() {
    const d = S.doc;
    const arr = d.arrivals || [];
    $("#arrivals").innerHTML = `<h3>Arrivals (${arr.length})</h3>` + (arr.length ? `<div class="table-wrap"><table><thead><tr><th>Species</th><th>First reported</th><th>Where</th></tr></thead><tbody>` +
      arr.map((a) => { const t = d8(a.first); return `<tr class="click" data-c="${a.code}"><td title="${esc(sci(a.code))}">${esc(nm(a.code))}${statusTag(a.code)}</td><td>${MONTHS[t.m - 1]} ${t.d}</td><td class="names">${esc(a.where || "private location")}</td></tr>`; }).join("") +
      "</tbody></table></div>" : '<div class="empty">None this week.</div>') +
      (d.statewide.arrivals_checked ? "" : '<p class="muted">Fewer than three earlier weeks of daily lists are on hand, so arrivals are checked against what there is (none before a full previous week).</p>');
    const dep = d.departures || [];
    $("#departures").innerHTML = `<h3>Departures (${dep.length})</h3>` + (dep.length ? `<div class="table-wrap"><table><thead><tr><th>Species</th><th class="num">Sites last week</th><th class="num" title="Chance it would go undetected at this week's sites if still using them like last week">Chance missed</th><th></th></tr></thead><tbody>` +
      dep.map((x) => `<tr><td title="${esc(sci(x.code))}">${esc(nm(x.code))}${statusTag(x.code)}</td><td class="num">${x.sites_last_week}</td><td class="num">${x.p_miss == null ? "–" : pct(x.p_miss, x.p_miss < 0.01 ? 1 : 0)}</td><td>${x.credible ? '<span class="tag sgcn">credible</span>' : '<span class="tag">could be missed</span>'}</td></tr>`).join("") +
      "</tbody></table></div>" : '<div class="empty">None this week.</div>');
    $("#arrivals").querySelectorAll("tr.click").forEach((tr) => tr.addEventListener("click", () => { if (tr.dataset.c in S.sIndex) selectSpecies(tr.dataset.c, true); }));
  }

  // ------------------------------------------------------------------------------------------ map
  let map, habLayer, psiLayer, siteLayer;
  function initMap(outlines, hm) {
    map = L.map("map", { zoomSnap: 0.5, scrollWheelZoom: false }).fitBounds([[hm.south, hm.west], [hm.north, hm.east]]);
    const dark = matchMedia("(prefers-color-scheme: dark)").matches;
    L.tileLayer(`https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_${dark ? "Dark" : "Light"}_Gray_Base/MapServer/tile/{z}/{y}/{x}`, {
      attribution: 'Basemap © Esri, HERE, Garmin, © OpenStreetMap contributors · Birds: <a href="https://ebird.org">eBird</a> · Habitat: PPLT AGIKS',
      maxZoom: 16 }).addTo(map);
    habLayer = L.imageOverlay("static/habitat_map.png", [[hm.south, hm.west], [hm.north, hm.east]], { opacity: 0.6, className: "pixelated" }).addTo(map);
    L.geoJSON(outlines, { style: { color: css("--muted"), weight: 0.8, fill: false }, interactive: false }).addTo(map);
    siteLayer = L.layerGroup().addTo(map);
    $("#map-species").addEventListener("change", (e) => selectSpecies(e.target.value));
    ["#show-habitat", "#show-psi", "#show-sites"].forEach((id) => $(id).addEventListener("change", updateMap));
  }

  function fillMapSpecies() {
    const rows = speciesRows().sort((a, b) => a.name.localeCompare(b.name));
    $("#map-species").innerHTML = '<option value="">Habitat only (no species)</option>' +
      rows.map((r) => `<option value="${r.c}">${esc(r.name)}</option>`).join("");
  }

  const inv = (x, y) => [(2 * Math.atan(Math.exp(y / 6378137)) - Math.PI / 2) * 180 / Math.PI, x / 6378137 * 180 / Math.PI];

  function unitDensities() {
    // grid densities (per AGIKS class, percent) summed into the model's habitat units
    if (S._ud && S._udKey === S.units.map((u) => u.key).join()) return S._ud;
    const cls = S.grid.classes, idx = S.units.map((u) => u.members.map((m) => cls.indexOf(m)));
    S._ud = S.grid.dens.map((row) => {
      const tot = row.reduce((a, b) => a + b, 0) || 1;
      return idx.map((ix) => ix.reduce((a, i) => a + row[i], 0) / tot);
    });
    S._udKey = S.units.map((u) => u.key).join();
    return S._ud;
  }

  function updateMap() {
    const d = S.doc, showHab = $("#show-habitat").checked, showPsi = $("#show-psi").checked, showSites = $("#show-sites").checked;
    if (showHab) { habLayer.addTo(map); habLayer.setOpacity(S.sp && showPsi ? 0.25 : 0.6); } else habLayer.remove();
    if (psiLayer) { psiLayer.remove(); psiLayer = null; }
    const j = S.sp != null ? S.sIndex[S.sp] : null;
    if (j != null && showPsi && d.species) {
      const g = S.grid, D = unitDensities(), lam = d.species.theta[j].map((t) => -Math.log(Math.max(1e-9, 1 - Math.min(t, 0.999999))));
      const cv = document.createElement("canvas"); cv.width = g.cols; cv.height = g.rows;
      const ctx = cv.getContext("2d"), img = ctx.createImageData(g.cols, g.rows);
      for (let i = 0; i < g.col.length; i++) {
        let eta = 0; const row = D[i];
        for (let k = 0; k < lam.length; k++) eta += row[k] * lam[k];
        const psi = 1 - Math.exp(-eta);
        const rgb = d3.rgb(d3.interpolateViridis(psi));
        const o = 4 * (g.row[i] * g.cols + g.col[i]);
        const supported = !d.support || d.support[i] <= 60;
        img.data[o] = rgb.r; img.data[o + 1] = rgb.g; img.data[o + 2] = rgb.b; img.data[o + 3] = supported ? 215 : 60;
      }
      ctx.putImageData(img, 0, 0);
      const [s, w] = inv(g.x0, g.y1 - g.rows * g.cell), [n, e] = inv(g.x0 + g.cols * g.cell, g.y1);
      psiLayer = L.imageOverlay(cv.toDataURL(), [[s, w], [n, e]], { opacity: 0.85, className: "pixelated" }).addTo(map);
    }
    siteLayer.clearLayers();
    if (showSites && d.sites) {
      const det = j != null ? Object.fromEntries((d.detections[S.sp] || []).map(([i, n]) => [i, n])) : null;
      d.sites.forEach(([loc, name, lat, lng, visits, dom, dens], i) => {
        if (lat == null) return;
        const u = S.units[dom], hit = det ? det[i] : null;
        const mk = L.circleMarker([lat, lng], {
          radius: 3.5 + visits * 1.1, weight: det ? 1.6 : 1, color: det ? (hit ? css("--fg") : css("--muted")) : "#ffffff",
          fillColor: det ? (hit ? css("--fg") : "#ffffff") : u.color, fillOpacity: det ? (hit ? 0.9 : 0.15) : 0.95 });
        const top = dens.map((v, k) => [v, k]).sort((a, b) => b[0] - a[0]).slice(0, 3).filter((x) => x[0] > 0)
          .map(([v, k]) => `<span class="sw" style="background:${S.units[k].color}"></span>${esc(S.units[k].short)} ${v}%`).join("<br>");
        mk.bindPopup(`<h4>${esc(name || loc)}</h4>${visits} visits sampled this week` +
          (det ? `<br><b>${esc(nm(S.sp))}</b>: ${hit ? `detected on ${hit} of ${visits}` : "not detected"}` : "") +
          `<div style="margin-top:6px">${top}</div><div style="margin-top:6px"><a href="https://ebird.org/hotspot/${encodeURIComponent(loc)}" target="_blank" rel="noopener">eBird hotspot page</a></div>`);
        mk.addTo(siteLayer);
      });
    }
    legend(j != null && showPsi);
  }

  function legend(psi) {
    const el = $("#map-legend");
    const hab = `<div class="items">${S.legend.classes.map((c) => `<span title="${esc(c.label)}"><span class="sw" style="background:${c.color}"></span>${esc(c.short)}</span>`).join("")}</div>`;
    let ramp = "";
    if (psi) {
      const cv = document.createElement("canvas"); cv.width = 140; cv.height = 10;
      const ctx = cv.getContext("2d");
      for (let i = 0; i < 140; i++) { ctx.fillStyle = d3.interpolateViridis(i / 139); ctx.fillRect(i, 0, 1, 10); }
      ramp = `<div class="ramp">Predicted use 0% <img src="${cv.toDataURL()}" alt="" width="140" height="10"> 100% · faded = habitat mix unlike any sampled site · ● detected ○ not detected</div>`;
    }
    el.innerHTML = (psi ? ramp : "") + ($("#show-habitat").checked ? hab : "");
  }

  boot().catch((e) => {
    console.error(e);
    $("#tiles").innerHTML = `<div class="empty">Couldn't load the data (${esc(e.message)}).</div>`;
  });
})();
