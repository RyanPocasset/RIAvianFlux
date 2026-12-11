/* Rhode Island Avian Flux: weekly page. Reads data/index.json, data/weeks/<week>.json, data/trends.json and, in
   static/, the AGIKS habitat layer and the guild definitions. Everything is computed ahead by the pipeline except the
   predicted-use surfaces, which are drawn here from each habitat unit's occupancy and the grid's habitat densities:
   a species' site use, or a guild's expected number of species per site (the sum of its species' site use). */
(() => {
  "use strict";
  const $ = (s, el = document) => el.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const pct = (x, d = 0) => (x == null || isNaN(x) ? "–" : (100 * x).toFixed(d) + "%");
  const pp = (x, d = 1) => (x == null || isNaN(x) ? "–" : (x > 0 ? "+" : x < 0 ? "−" : "±") + Math.abs(100 * x).toFixed(d) + " pts");
  const num = (x, d = 1) => (x == null || isNaN(x) ? "–" : Number(x).toFixed(d));
  const signed = (x, d = 2) => (x == null || isNaN(x) ? "–" : (x > 0 ? "+" : x < 0 ? "−" : "±") + Math.abs(x).toFixed(d));
  const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
  const norm = (s) => String(s ?? "").toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "")
    .replace(/[’']/g, "").replace(/[^a-z0-9]+/g, " ").trim();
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
  const S = { index: null, doc: null, trends: null, grid: null, legend: null, riwap: {}, gdefs: [], sp: null, guild: null,
    miss: null, sort: { key: "pao", asc: false }, open: null, gIndex: {}, guildOf: {}, find: [], hits: [], at: -1 };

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
    const [index, classes, grid, outlines, hmap, trends, riwap, guilds, schedule] = await Promise.all([
      getJSON("data/index.json"), getJSON("static/habitat_classes.json"), getJSON("static/grid.json"),
      getJSON("static/outlines.json"), getJSON("static/habitat_map.json"),
      getJSON("data/trends.json", true), getJSON("static/riwap_status.json", true), getJSON("static/guilds.json", true),
      getJSON("static/schedule.json", true)]);
    Object.assign(S, { index, legend: classes, grid, trends, riwap: (riwap && riwap.status) || {}, gdefs: (guilds && guilds.guilds) || [],
      schedule: schedule || {} });
    S.dataSig = dataSig(index);
    startChecks();
    $("#built").textContent = index.built ? ` Updated ${index.built.replace("T", " ").replace("+00:00", " UTC")}.` : "";
    S.units = S.legend.classes.map((c) => ({ key: c.key, label: c.label, short: c.short, color: c.color, members: [c.key] }));
    initMap(outlines, hmap);
    initFind();
    $("#guild").addEventListener("change", (e) => (S.doc ? selectGuild(e.target.value) : previewGuild(e.target.value)));
    const sel = $("#week");
    if (!index.weeks.length) {
      // no bird data yet: show the habitat layer and the map tools, and say what's coming
      $("#tiles").innerHTML = '<div class="tile" style="grid-column:1/-1"><div class="k">Waiting for the first bird data</div>' +
        '<div class="s">The newest week appears after the first run pulls data from eBird, and about eight weeks of history follow ' +
        'over the next day. The map shows the AGIKS habitat layer the model uses.</div></div>';
      ["#habitat-sec", "#species-sec", "#moves-sec"].forEach((id) => ($(id).hidden = true));
      document.querySelectorAll(".weekbar, .map-tools .toggles").forEach((el) => (el.hidden = true));
      fillGuilds();
      $("#find").disabled = true;
      $("#find").placeholder = "Species search opens with the first week of bird data";
      previewGuild("");
      legend(null);
      renderRefresh();
      return;
    }
    sel.innerHTML = index.weeks.map((e) => `<option value="${e.week}">${weekLabel(e)}</option>`).join("");
    const params = new URLSearchParams(location.search);
    const want = params.get("week");
    sel.value = index.weeks.some((e) => e.week === want) ? want : index.weeks[0].week;
    S.sp = params.get("sp") || null;
    S.guild = S.gdefs.some((g) => g.key === params.get("guild")) ? params.get("guild") : null;
    sel.addEventListener("change", () => loadWeek(sel.value));
    $("#prev").addEventListener("click", () => step(1));
    $("#next").addEventListener("click", () => step(-1));
    $("#sp-search").addEventListener("input", renderSpecies);
    $("#sp-changed").addEventListener("change", renderSpecies);
    document.addEventListener("keydown", (e) => {          // "/" jumps to the species search
      if (e.key === "/" && !/^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement?.tagName || "")) { e.preventDefault(); $("#find").focus(); }
    });
    await loadWeek(sel.value);
    renderRefresh();
  }

  // ------------------------------------------------------------------------------------------ refresh status
  // The header says when eBird data last came in, whether a run is pulling new data right now (the workflow's
  // runs are public on GitHub) and when the next scheduled run is. Every few minutes, and when the tab comes back
  // into view, the page checks data/index.json: the first data loads on its own, later updates offer a reload.
  const dataSig = (idx) => JSON.stringify([idx.fetched || null, idx.weeks]);
  const fmtTime = (d) => {
    const now = new Date(), same = d.toDateString() === now.toDateString();
    return d.toLocaleString(undefined, same ? { hour: "numeric", minute: "2-digit", timeZoneName: "short" }
      : { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZoneName: "short" });
  };

  // next time a GitHub cron line ("m h * * days", UTC) fires after `from`
  function nextCron(spec, from = new Date()) {
    const [m, h, dom, mon, dow] = String(spec).trim().split(/\s+/);
    if (dom !== "*" || mon !== "*" || !/^\d+$/.test(m) || !/^\d+$/.test(h)) return null;
    const days = new Set();
    (dow === "*" || dow == null ? "0-6" : dow).split(",").forEach((part) => {
      const [a, b] = part.split("-").map(Number);
      for (let x = a; x <= (isNaN(b) ? a : b); x++) days.add(x % 7);
    });
    for (let i = 0; i < 9; i++) {
      const t = new Date(Date.UTC(from.getUTCFullYear(), from.getUTCMonth(), from.getUTCDate() + i, +h, +m));
      if (t > from && days.has(t.getUTCDay())) return t;
    }
    return null;
  }

  // the repository behind a <owner>.github.io/<repo>/ address, when the site didn't publish it
  const repoFromURL = () => {
    const h = location.hostname.match(/^([^.]+)\.github\.io$/), seg = location.pathname.split("/").filter(Boolean)[0];
    return h && seg && seg !== "index.html" ? `${h[1]}/${seg}` : null;
  };

  async function runningRefresh() {         // a scheduled or manual run in progress, from GitHub's public API
    const sc = S.schedule, repo = sc.repo || repoFromURL();
    if (!repo) return null;
    try {
      const r = await fetch(`https://api.github.com/repos/${repo}/actions/workflows/${sc.workflow || "refresh.yml"}/runs?per_page=5`,
        { headers: { Accept: "application/vnd.github+json" } });
      if (!r.ok) return null;
      const run = ((await r.json()).workflow_runs || []).find((x) => x.status !== "completed" && x.event !== "push");
      return run ? { started: new Date(run.run_started_at || run.created_at), queued: run.status !== "in_progress" } : null;
    } catch (e) {
      return null;
    }
  }

  async function renderRefresh() {
    const el = $("#refresh"), idx = S.index, run = await runningRefresh();
    const next = (S.schedule.crons || []).map((c) => nextCron(c)).filter(Boolean).sort((a, b) => a - b)[0];
    const every = S.schedule.check_minutes || 5;
    const parts = [];
    if (idx.fetched) parts.push(`Bird data last pulled from eBird ${fmtTime(new Date(idx.fetched))}`);
    else if (idx.built) parts.push(`Updated ${fmtTime(new Date(idx.built))}`);
    if (run) parts.push(`<span class="live" aria-hidden="true"></span><b>${run.queued ? "A refresh is queued" : `Pulling new eBird data now (since ${fmtTime(run.started)})`}</b>; new data lands about two hours after a run starts`);
    if (next) parts.push(`next scheduled refresh around ${fmtTime(next)}`);
    parts.push(`this page checks for new data every ${every} minutes`);
    el.innerHTML = parts.map((p, i) => (i ? p : p.charAt(0).toUpperCase() + p.slice(1))).join(" · ") + ".";
    if (!idx.weeks.length) {                // before the first data: the tile says what's happening
      const s = $("#tiles .tile .s");
      if (s) s.textContent = (run && !run.queued
        ? `The first run has been pulling checklists from eBird since ${fmtTime(run.started)}. The newest week appears when it finishes, about two hours after it starts, and about eight weeks of history follow over the next day.`
        : next ? `The next refresh is scheduled for around ${fmtTime(next)}.` : "The weekly run fills this page in once it has pulled data from eBird.") +
        ` This page checks every ${every} minutes and loads the data on its own. Until then the map shows the AGIKS habitat layer the model uses.`;
    }
  }

  function startChecks() {
    let busy = false;
    const tick = async () => {
      if (busy) return;
      busy = true;
      try {
        const idx = await getJSON("data/index.json", true);
        if (idx && dataSig(idx) !== S.dataSig) newData(idx);
        await renderRefresh();
      } finally {
        busy = false;
      }
    };
    setInterval(tick, (S.schedule.check_minutes || 5) * 60 * 1000);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) tick(); });
  }

  function newData(idx) {
    if (!S.index.weeks.length) { location.reload(); return; }      // the first data: just load it
    const el = $("#newdata");
    const when = idx.fetched ? ` (pulled ${fmtTime(new Date(idx.fetched))})` : "";
    el.innerHTML = `New bird data is in${when}. <button type="button" class="btn" id="load-new">Load it</button>`;
    el.hidden = false;
    $("#load-new").addEventListener("click", () => {
      const p = new URLSearchParams(location.search);
      if (S.doc && S.doc.week === S.index.weeks[0].week) p.delete("week");   // on the newest week: go to the new newest
      location.href = location.pathname + (p.toString() ? `?${p}` : "");
    });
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
    S.gIndex = {}; S.guildOf = {};
    (doc.guilds || []).forEach((g) => {
      S.gIndex[g.key] = g;
      g.members.forEach((j) => { const c = doc.species.codes[j]; (S.guildOf[c] = S.guildOf[c] || []).push(g.key); });
    });
    S.open = null; S.miss = null;
    const i = S.index.weeks.findIndex((e) => e.week === w);
    $("#prev").disabled = i >= S.index.weeks.length - 1;
    $("#next").disabled = i <= 0;
    if (S.sp && !(S.sp in S.sIndex)) S.sp = null;
    renderHeader(); renderTiles(); renderHabitat(); renderSpecies(); renderMoves(); renderBalance();
    fillGuilds(); buildFind();
    $("#find").disabled = $("#guild").disabled = !doc.species;
    syncFind();
    refresh();
  }

  function refresh() { updateMap(); renderPanel(); renderGuildPanel(); renderCaption(); updateURL(); }

  function updateURL() {
    const p = new URLSearchParams();
    p.set("week", S.doc.week);
    if (S.guild) p.set("guild", S.guild);
    if (S.sp) p.set("sp", S.sp);
    history.replaceState(null, "", `?${p}`);
  }

  const nm = (c) => (S.names[c] ? S.names[c][0] : c);
  const sci = (c) => (S.names[c] ? S.names[c][1] : "");
  const band = (c) => (S.names[c] && S.names[c][2]) || "";
  const statusTag = (c) => {
    const s = S.riwap[c];
    return s ? ` <span class="tag ${s === "SGCN" ? "sgcn" : ""}" title="RI Wildlife Action Plan">${esc(s)}</span>` : "";
  };
  const guildDef = (k) => S.gdefs.find((g) => g.key === k) || { key: k, label: k, group: "" };
  const inGuild = (c, k) => (S.guildOf[c] || []).includes(k);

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
    const pers = e.personal_sites || 0;
    tiles.push(["Sites", e.sites, `${e.visits} visits` +
      (pers ? `; ${e.hotspot_sites} hotspots and ${pers} personal locations (counted, not mapped)` : "") +
      (e.one_visit_sites ? `; ${e.one_visit_sites} with a single visit` : "")]);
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

  // ------------------------------------------------------------------------------------------ sample balance
  // the week's sites by habitat stratum against each stratum's share of Rhode Island, with the weight each
  // stratum's sites carry in the model so the estimates represent the state by area
  function renderBalance() {
    const el = $("#balance"), b = S.doc.strata;
    if (!b || !b.length) { el.hidden = true; return; }
    const n = b.reduce((a, x) => a + x.sites, 0) || 1;
    const top = Math.max(...b.map((x) => Math.max(x.area, x.sites / n)));
    const bar = (v, cls) => `<span class="bbar ${cls}" style="width:${(100 * v / top).toFixed(1)}%"></span>`;
    el.hidden = false;
    const extra = b.some((x) => x.personal || x.one_visit);
    el.innerHTML = `<h3>Sample balance this week</h3>
      <p class="muted">Sites by the habitat stratum that fills most of their 500 m circle. Strata short of their share of
        Rhode Island also take hotspots with fewer checklists, eBird personal locations and sites with a single visit
        that week. Personal locations are often people's homes, so they are counted here but never mapped or named.
        In estimating where birds are, every site is weighted so each stratum counts by its area: sites in over-sampled
        strata count for less, sites in under-sampled strata for more (at most 4× the average). How detectable each
        species is comes from all sites equally.</p>
      <div class="table-wrap"><table><thead><tr><th>Stratum</th><th class="num">Share of RI</th><th class="num">Sites</th>
        ${extra ? `<th class="num xcol" title="Sites at eBird personal locations">Personal</th><th class="num xcol" title="Sites with a single eligible visit">One visit</th>` : ""}
        <th class="num">Share of sites</th><th class="bcol">RI area <span class="key area"></span> vs sites <span class="key site"></span></th>
        <th class="num" title="Each of the stratum's sites counts this many times the average site">Weight</th></tr></thead><tbody>` +
      b.map((x) => `<tr><td><span class="sw" style="background:${x.color}"></span>${esc(x.label)}</td>
        <td class="num">${pct(x.area, x.area < 0.01 ? 1 : 0)}</td><td class="num">${x.sites}</td>
        ${extra ? `<td class="num xcol">${x.personal || 0}</td><td class="num xcol">${x.one_visit || 0}</td>` : ""}
        <td class="num">${pct(x.sites / n, 0)}</td>
        <td class="bcol"><div class="bars">${bar(x.area, "area")}${bar(x.sites / n, "site")}</div></td>
        <td class="num">${x.weight == null ? "–" : `${num(x.weight, 2)}×`}</td></tr>`).join("") +
      "</tbody></table></div>";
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
    if (!S.doc.species) { box.innerHTML = '<div class="empty">Not modelled this week.</div>'; $("#guild-note").innerHTML = ""; return; }
    const q = norm($("#sp-search").value), only = $("#sp-changed").checked, gk = S.guild;
    let rows = speciesRows().filter((r) => (!q || norm(`${r.name} ${sci(r.c)} ${band(r.c)} ${r.c}`).includes(q)) &&
      (!only || credPao(r.dp) !== 0) && (!gk || inGuild(r.c, gk)));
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
      h += `<tr class="click${r.c === S.sp ? " open" : ""}" data-c="${r.c}"><td title="${esc(sci(r.c))}">${esc(r.name)}${statusTag(r.c)}</td>
        <td class="num">${pct(r.pao, r.pao < 0.1 ? 1 : 0)}</td><td>${bar(r)}</td>
        <td class="num ${dc}" title="${r.dp ? `98% interval ${pp(r.dp[1])} to ${pp(r.dp[2])}` : ""}">${r.dp ? pp(r.dp[0]) : "–"}</td>
        <td class="num">${r.det}/${n}</td><td class="num">${pct(r.q)}</td><td class="num">${r.days}/${nd}</td>
        <td><span class="sw" style="background:${u.color}"></span>${esc(u.short)}</td></tr>`;
    }
    const top = box.scrollTop;
    box.innerHTML = h + `</tbody></table>${rows.length ? "" : '<div class="empty">No species match.</div>'}`;
    box.scrollTop = top;
    box.querySelectorAll("th[data-k]").forEach((t) => t.addEventListener("click", () => {
      const k = t.dataset.k;
      S.sort = { key: k, asc: S.sort.key === k ? !S.sort.asc : k === "name" };
      renderSpecies();
    }));
    box.querySelectorAll("tr.click").forEach((tr) => tr.addEventListener("click", () => selectSpecies(tr.dataset.c, true)));
    $("#guild-note").innerHTML = gk ? `Showing <b>${esc(guildDef(gk).label)}</b> only · <button type="button" class="link" id="guild-all">show all species</button>` : "";
    if (gk) $("#guild-all").addEventListener("click", () => selectGuild(""));
  }

  function selectSpecies(code, scroll) {
    S.sp = code || null;
    if (code) S.miss = null;
    syncFind();
    renderSpecies(); refresh();
    if (scroll && S.sp) $("#species-panel").scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  function selectGuild(key) {
    S.guild = key || null; S.sp = null; S.miss = null;
    $("#guild").value = S.guild || "";
    syncFind();
    renderSpecies(); refresh();
  }

  function guildChips(c) {
    const ks = S.guildOf[c] || [];
    return ks.length ? `<div class="chips">${ks.map((k) => `<button type="button" class="chip-btn" data-g="${esc(k)}" title="Map this guild">${esc(guildDef(k).label)}</button>`).join("")}</div>` : "";
  }

  function renderPanel() {
    const el = $("#species-panel");
    if (!S.sp || !(S.sp in S.sIndex)) { el.hidden = true; return; }
    const sp = S.doc.species, j = S.sIndex[S.sp], c = S.sp;
    const dp = sp.d_pao ? sp.d_pao[j] : null;
    const summed = (S.doc.detections[c] || []).reduce((a, x) => a + x[1], 0) +
      ((S.doc.detections_personal || {})[c] || [0, 0])[1];
    el.hidden = false;
    el.innerHTML = `<button class="btn close" aria-label="Close">✕</button>
      <h3>${esc(nm(c))}${statusTag(c)}</h3><div class="sci">${esc(sci(c))}${band(c) ? ` <span class="code">${esc(band(c))}</span>` : ""}</div>
      ${guildChips(c)}
      <div class="row">
        <div class="stat"><div class="k">Area used</div><div class="v">${pct(sp.pao[j][0], 1)}</div><div class="muted">${pct(sp.pao[j][1], 1)}–${pct(sp.pao[j][2], 1)}</div></div>
        <div class="stat"><div class="k">Change since last week</div><div class="v ${credPao(dp) > 0 ? "up" : credPao(dp) < 0 ? "down" : ""}">${dp ? pp(dp[0]) : "–"}</div><div class="muted">${dp ? `${pp(dp[1])} to ${pp(dp[2])}` : ""}</div></div>
        <div class="stat"><div class="k">Detection, 1-hour visit</div><div class="v">${pct(sp.q[j][0])}</div><div class="muted">${pct(sp.q[j][1])}–${pct(sp.q[j][2])}</div></div>
        <div class="stat"><div class="k">Sites with detections</div><div class="v">${sp.det_sites[j]} of ${S.doc.effort.sites}</div><div class="muted">${summed} detections summed over visits</div></div>
        <div class="stat"><div class="k">Naive occupancy</div><div class="v">${pct(sp.naive[j])}</div><div class="muted">share of sites detected</div></div>
      </div>
      <div class="charts"><div id="ch-theta"></div><div id="ch-trend"></div></div>`;
    $(".close", el).addEventListener("click", () => selectSpecies(null));
    el.querySelectorAll(".chip-btn").forEach((b) => b.addEventListener("click", () => {
      selectGuild(b.dataset.g);
      $("#map-sec").scrollIntoView({ behavior: "smooth", block: "start" });
    }));
    habitatDots($("#ch-theta"), S.units.map((u, k) => ({ u, t: sp.theta[j][k], lo: sp.theta_lo[j][k], hi: sp.theta_hi[j][k],
      prev: sp.d_theta ? Math.max(0, sp.theta[j][k] - sp.d_theta[j][k]) : null, eq: S.doc.classes[k].site_eq })),
    { max: 1, fmt: d3.format(".0%"), val: (v) => pct(v), title: "Occupancy of an all-habitat site (● this week, ○ last week)" });
    trendChart($("#ch-trend"), S.trends?.species?.[c]?.pao, { fmt: d3.format(".0%"), val: (v) => pct(v, 1), floor: 0.05,
      title: "Area used by week, with 90% interval", label: "Area used by week" });
  }

  // one row per habitat unit: ● this week with its interval, ○ last week; thin habitats faded
  function habitatDots(el, rows, o) {
    const W = Math.max(300, el.clientWidth || 420), lab = 150, rowH = 19, H = rows.length * rowH + 40;
    const x = d3.scaleLinear().domain([0, o.max]).range([lab, W - 12]);
    const svg = d3.create("svg").attr("width", W).attr("height", H).attr("role", "img").attr("aria-label", o.title);
    svg.append("text").attr("x", 0).attr("y", 11).attr("class", "muted").text(o.title);
    svg.append("g").attr("class", "axis").attr("transform", `translate(0,${H - 18})`).call(d3.axisBottom(x).ticks(5).tickFormat(o.fmt));
    const g = svg.selectAll("g.r").data(rows).join("g").attr("transform", (r, i) => `translate(0,${24 + i * rowH})`)
      .attr("opacity", (r) => (r.eq < 3 ? 0.45 : 1));
    g.append("rect").attr("x", 0).attr("y", -6).attr("width", 9).attr("height", 9).attr("fill", (r) => r.u.color);
    g.append("text").attr("x", 14).attr("y", 3).text((r) => r.u.short);
    g.append("line").attr("class", "ci").attr("x1", (r) => x(r.lo)).attr("x2", (r) => x(r.hi)).attr("stroke", (r) => r.u.color);
    g.filter((r) => r.prev != null).append("circle").attr("cx", (r) => x(r.prev)).attr("r", 4).attr("fill", "none").attr("stroke", css("--fg")).attr("stroke-width", 1.2);
    g.append("circle").attr("cx", (r) => x(r.t)).attr("r", 4).attr("fill", css("--fg"));
    g.append("title").text((r) => `${r.u.label}: ${o.val(r.t)} (${o.val(r.lo)}–${o.val(r.hi)})${r.prev != null ? `; last week ${o.val(r.prev)}` : ""}; support ${num(r.eq, 1)} sites`);
    el.innerHTML = ""; el.appendChild(svg.node());
  }

  // a weekly series of [estimate, low, high] (null for weeks without one), from data/trends.json
  function trendChart(el, series, o) {
    const T = S.trends;
    if (!T || !series) { el.innerHTML = '<div class="empty">No trend yet.</div>'; return; }
    const pts = T.weeks.map((w, i) => ({ w, i, v: series[i] })).filter((p) => p.v);
    if (pts.length < 2) { el.innerHTML = '<div class="empty">Trend appears once two weeks are in.</div>'; return; }
    const W = Math.max(260, el.clientWidth || 320), H = 210, m = { l: 40, r: 28, t: 22, b: 30 };
    const x = d3.scalePoint().domain(T.weeks).range([m.l, W - m.r]);
    const y = d3.scaleLinear().domain([0, Math.max(o.floor, d3.max(pts, (p) => p.v[2]))]).nice().range([H - m.b, m.t]);
    const svg = d3.create("svg").attr("width", W).attr("height", H).attr("role", "img").attr("aria-label", o.label);
    svg.append("text").attr("x", m.l).attr("y", 12).text(o.title);
    svg.append("g").attr("class", "axis").attr("transform", `translate(${m.l},0)`).call(d3.axisLeft(y).ticks(4).tickFormat(o.fmt));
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
      .append("title").text((p) => `${lab(p.w)}: ${o.val(p.v[0])} (${o.val(p.v[1])}–${o.val(p.v[2])})`);
    el.innerHTML = ""; el.appendChild(svg.node());
  }

  // ------------------------------------------------------------------------------------------ guilds
  function fillGuilds() {
    const sel = $("#guild"), groups = [];
    S.gdefs.forEach((g) => { if (!groups.includes(g.group)) groups.push(g.group); });
    const det = S.doc?.species?.det_sites;
    let h = '<option value="">All species</option>';
    for (const grp of groups) {
      h += `<optgroup label="${esc(grp || "Guilds")}">` + S.gdefs.filter((g) => g.group === grp).map((g) => {
        const e = S.gIndex[g.key];
        const n = det ? (e ? e.members.filter((j) => det[j] > 0).length : 0) : null;
        return `<option value="${esc(g.key)}">${esc(g.label)}${n == null ? "" : ` (${n})`}</option>`;
      }).join("") + "</optgroup>";
    }
    sel.innerHTML = h;
    sel.value = S.guild || "";
  }

  // before the first bird data: a guild's definition, so the list can be reviewed
  function previewGuild(k) {
    const g = k && guildDef(k);
    $("#map-caption").innerHTML = g ? `<b>${esc(g.label)}</b>${g.group ? ` <span class="tag">${esc(g.group)}</span>` : ""} ` +
      `${esc(g.note || "")} Its map opens with the first week of bird data.`
      : "The species search and guild maps open with the first week of bird data. Until then the map shows the AGIKS habitat layer, and the guild list shows what each guild holds.";
  }

  function renderGuildPanel() {
    const el = $("#guild-panel"), sp = S.doc?.species;
    const g = S.guild && S.gIndex[S.guild];
    if (!sp || !g || !g.richness || S.sp) { el.hidden = true; return; }
    const def = guildDef(S.guild), R = g.richness, dR = g.d_richness;
    const rows = speciesRows().filter((r) => inGuild(r.c, S.guild)).sort((a, b) => b.pao - a.pao || a.name.localeCompare(b.name));
    const nDet = g.members.filter((j) => sp.det_sites[j] > 0).length;
    const up = rows.filter((r) => credPao(r.dp) > 0).length, dn = rows.filter((r) => credPao(r.dp) < 0).length;
    const dc = dR ? (dR[3] > 0 ? "up" : dR[3] < 0 ? "down" : "") : "";
    el.hidden = false;
    el.innerHTML = `<button class="btn close" aria-label="Close">✕</button>
      <h3>${esc(def.label)}${def.group ? ` <span class="tag">${esc(def.group)}</span>` : ""}</h3>
      ${def.note ? `<div class="muted">${esc(def.note)}</div>` : ""}
      <div class="row">
        <div class="stat"><div class="k">Species at sites</div><div class="v">${nDet}</div><div class="muted">detected at this week's hotspot sites</div></div>
        <div class="stat"><div class="k" title="Expected number of the guild's species using a 500 m site, averaged over Rhode Island: the sum of their areas used">Species per site, statewide</div><div class="v">${num(R[0], 2)}</div><div class="muted">${num(R[1], 2)}–${num(R[2], 2)}, 90% interval</div></div>
        <div class="stat"><div class="k">Change since last week</div><div class="v ${dc}">${dR ? signed(dR[0], 2) : "–"}</div><div class="muted">${dR ? `${signed(dR[1], 2)} to ${signed(dR[2], 2)}, ${pct(S.doc.model?.guild_change_interval || 0.99)} interval` : "no previous week"}</div></div>
        <div class="stat"><div class="k">Credible shifts in area used</div><div class="v">${sp.d_pao ? `<span class="up">▲${up}</span> <span class="down">▼${dn}</span>` : "–"}</div><div class="muted">species in the guild</div></div>
      </div>
      <div class="charts"><div id="g-class"></div><div id="g-trend"></div></div>
      <div id="g-members"></div>`;
    $(".close", el).addEventListener("click", () => selectGuild(""));
    const cls = S.units.map((u, k) => ({ u, t: g.by_class[k][0], lo: g.by_class[k][1], hi: g.by_class[k][2],
      prev: g.prev_by_class ? g.prev_by_class[k] : null, eq: S.doc.classes[k].site_eq }));
    const top = d3.max(cls, (r) => Math.max(r.hi, r.prev || 0)) || 0;
    habitatDots($("#g-class"), cls, { max: top > 1 ? Math.ceil(top) : 1, fmt: d3.format("~g"), val: (v) => num(v, 2),
      title: "Guild species at an all-habitat site (● this week, ○ last week)" });
    trendChart($("#g-trend"), S.trends?.guilds?.[S.guild], { fmt: d3.format("~g"), val: (v) => num(v, 2), floor: 0.5,
      title: "Species per site statewide by week, 90% interval", label: "Guild species per site by week" });
    const MAX = 30;
    $("#g-members").innerHTML = rows.length ? `<div class="table-wrap"><table><thead><tr><th>Species</th><th class="num">Area used</th>
      <th class="num">Change</th><th class="num">Sites detected</th><th>Top habitat</th></tr></thead><tbody>` +
      rows.slice(0, MAX).map((r) => {
        const f = credPao(r.dp), u = S.units[r.best];
        return `<tr class="click" data-c="${r.c}"><td title="${esc(sci(r.c))}">${esc(r.name)}${statusTag(r.c)}</td><td class="num">${pct(r.pao, r.pao < 0.1 ? 1 : 0)}</td>
          <td class="num ${f > 0 ? "up" : f < 0 ? "down" : "flat"}">${r.dp ? pp(r.dp[0]) : "–"}</td><td class="num">${r.det}/${S.doc.effort.sites}</td>
          <td><span class="sw" style="background:${u.color}"></span>${esc(u.short)}</td></tr>`;
      }).join("") + `</tbody></table></div>${rows.length > MAX ? `<div class="muted" style="margin-top:6px">+${rows.length - MAX} more in the species list below.</div>` : ""}`
      : '<div class="empty">None of the guild was detected at this week\'s sites.</div>';
    $("#g-members").querySelectorAll("tr.click").forEach((tr) => tr.addEventListener("click", () => selectSpecies(tr.dataset.c)));
  }

  function renderCaption() {
    const el = $("#map-caption"), d = S.doc;
    if (!d.species) { el.textContent = `${d.note || "Not modelled this week."} The map shows the AGIKS habitat layer.`; return; }
    const clear = '<button type="button" class="link" data-act="clear">✕ clear</button>';
    const mode = mapMode();
    if (S.miss) {
      el.innerHTML = `<b>${esc(nm(S.miss))}</b> was reported in Rhode Island on ${(d.statewide.days || {})[S.miss] || 0} of ` +
        `${d.effort.statewide_days || 7} days this week, but not on an eligible visit to a modelled hotspot, so it isn't mapped. ${clear}`;
    } else if (mode === "sp") {
      const sp = d.species, j = S.sIndex[S.sp], dp = sp.d_pao ? sp.d_pao[j] : null, f = credPao(dp);
      const back = S.guild ? `<button type="button" class="link" data-act="guild">← back to ${esc(guildDef(S.guild).label)}</button>` : clear;
      el.innerHTML = `<b>${esc(nm(S.sp))}</b>${statusTag(S.sp)} · area used ${pct(sp.pao[j][0], 1)} <span class="flat">(${pct(sp.pao[j][1], 1)}–${pct(sp.pao[j][2], 1)})</span>` +
        (dp ? ` · <span class="${f > 0 ? "up" : f < 0 ? "down" : ""}">${pp(dp[0])}</span> since last week` : "") +
        ` · detected at ${sp.det_sites[j]} of ${d.effort.sites} sites · <a href="#species-panel">details</a> · ${back}`;
    } else if (mode === "guild") {
      const g = S.gIndex[S.guild], R = g.richness, dR = g.d_richness;
      const nDet = g.members.filter((j) => d.species.det_sites[j] > 0).length;
      el.innerHTML = `<b>${esc(guildDef(S.guild).label)}</b> · ${nDet} species at sites this week · ${num(R[0], 2)} expected per site statewide ` +
        `<span class="flat">(${num(R[1], 2)}–${num(R[2], 2)})</span>` +
        (dR ? ` · <span class="${dR[3] > 0 ? "up" : dR[3] < 0 ? "down" : ""}">${signed(dR[0], 2)}</span> since last week` : "") + ` · ${clear}`;
    } else if (S.guild) {
      el.innerHTML = `No species of <b>${esc(guildDef(S.guild).label)}</b> were recorded at hotspot sites in the weeks on hand. ${clear}`;
    } else {
      el.textContent = "Search a species or pick a guild to map it. Until then the map shows the AGIKS habitat layer.";
    }
    el.querySelectorAll("[data-act]").forEach((b) => b.addEventListener("click", () => {
      if (b.dataset.act === "guild") selectSpecies(null);
      else { S.miss = null; S.sp = null; selectGuild(""); }
    }));
  }

  // ------------------------------------------------------------------------------------------ species search
  function buildFind() {
    const d = S.doc, items = [];
    if (d.species) {
      const rows = speciesRows(), have = new Set(rows.map((r) => r.c));
      rows.forEach((r) => items.push({ c: r.c, map: true, pao: r.pao }));
      Object.entries(d.statewide?.days || {}).forEach(([c, n]) => { if (!have.has(c) && S.names[c]) items.push({ c, map: false, days: n, pao: 0 }); });
    }
    items.forEach((it) => {
      it.name = nm(it.c); it.sci = sci(it.c); it.band = band(it.c).toLowerCase();
      it.n = norm(it.name); it.s = norm(it.sci); it.words = `${it.n} ${it.s}`.split(" ");
    });
    S.find = items;
  }

  function findScore(it, q, qt) {
    if (q === it.band || q === it.c) return 0;                                   // SALS, sstspa
    if (it.n.startsWith(q)) return 1;                                            // salt...
    if (qt.every((t) => it.words.some((w) => w.startsWith(t)))) return 2;        // salt spar, ammo caud
    if (it.s.startsWith(q) || (it.band && q.length >= 2 && !q.includes(" ") && it.band.startsWith(q))) return 3;
    if (it.n.includes(q) || it.s.includes(q)) return 4;
    return 9;
  }

  function runFind() {
    const q = norm($("#find").value), qt = q.split(" ").filter(Boolean);
    let hits, head = "";
    if (!q) {             // nothing typed: the most widespread species this week (in the guild, if one is picked)
      hits = S.find.filter((it) => it.map && (!S.guild || inGuild(it.c, S.guild))).sort((a, b) => b.pao - a.pao).slice(0, 8);
      head = hits.length ? (S.guild ? `Most widespread of ${guildDef(S.guild).label} this week` : "Most widespread this week") : "";
    } else {
      const g = (it) => (S.guild && inGuild(it.c, S.guild) ? 1 : 0);
      hits = S.find.map((it) => ({ it, s: findScore(it, q, qt) })).filter((x) => x.s < 9)
        .sort((a, b) => a.s - b.s || b.it.map - a.it.map || g(b.it) - g(a.it) || b.it.pao - a.it.pao || a.it.name.localeCompare(b.it.name))
        .slice(0, 12).map((x) => x.it);
      head = hits.length ? "" : "No species by that name in this week's data";
    }
    S.hits = hits; S.at = hits.length && q ? 0 : -1; S.head = head;
    drawFind(true);
  }

  function drawFind(show) {
    const ul = $("#find-list"), inp = $("#find");
    let h = "";
    if (show) {
      const nd = S.doc?.effort?.statewide_days || 7;
      h = (S.head ? `<li class="head" role="presentation">${esc(S.head)}</li>` : "") + S.hits.map((it, i) => {
        const gl = (S.guildOf[it.c] || []).map((k) => guildDef(k).label).join(", ");
        const meta = it.map ? `${pct(it.pao, it.pao < 0.1 ? 1 : 0)} of RI${gl ? ` · ${esc(gl)}` : ""}` : `in RI ${it.days} of ${nd} days · not at modelled sites`;
        return `<li role="option" id="find-${i}" data-i="${i}" class="${i === S.at ? "active" : ""}${it.map ? "" : " off"}" aria-selected="${i === S.at}">` +
          `<span class="l1"><span class="nm">${esc(it.name)}</span>${it.band ? `<span class="code">${esc(it.band.toUpperCase())}</span>` : ""}</span>` +
          `<span class="sci">${esc(it.sci)}</span><span class="meta">${meta}</span></li>`;
      }).join("");
    }
    ul.innerHTML = h;
    ul.hidden = !h;
    inp.setAttribute("aria-expanded", String(!!h));
    if (S.at >= 0 && h) inp.setAttribute("aria-activedescendant", `find-${S.at}`); else inp.removeAttribute("aria-activedescendant");
    ul.querySelectorAll("li[data-i]").forEach((li) => li.addEventListener("mousedown", (e) => { e.preventDefault(); pickFind(+li.dataset.i); }));
    const act = ul.querySelector("li.active");
    if (act) act.scrollIntoView({ block: "nearest" });
  }

  function pickFind(i) {
    const it = S.hits[i];
    if (!it) return;
    drawFind(false);
    if (it.map) selectSpecies(it.c);
    else { S.sp = null; S.miss = it.c; renderSpecies(); refresh(); }
    $("#find").blur();
  }

  function initFind() {
    const inp = $("#find");
    inp.addEventListener("input", () => {
      if (!inp.value.trim() && (S.sp || S.miss)) { S.miss = null; S.sp = null; renderSpecies(); refresh(); }
      runFind();
    });
    inp.addEventListener("focus", () => { if (!inp.disabled && S.doc?.species) { inp.select(); runFind(); } });
    inp.addEventListener("blur", () => setTimeout(() => { if (document.activeElement !== inp) { drawFind(false); syncFind(); } }, 150));
    inp.addEventListener("keydown", (e) => {
      const n = S.hits.length;
      if (e.key === "ArrowDown" && n) { e.preventDefault(); S.at = (S.at + 1) % n; drawFind(true); }
      else if (e.key === "ArrowUp" && n) { e.preventDefault(); S.at = (S.at - 1 + n) % n; drawFind(true); }
      else if (e.key === "Enter") { e.preventDefault(); if (n) pickFind(S.at >= 0 ? S.at : 0); }
      else if (e.key === "Escape") { drawFind(false); inp.blur(); }
    });
  }

  function syncFind() {           // the search box shows what's mapped (left alone while someone is typing)
    const inp = $("#find");
    if (document.activeElement === inp) return;
    inp.value = S.sp ? nm(S.sp) : S.miss ? nm(S.miss) : "";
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
    ["#show-habitat", "#show-psi", "#show-sites"].forEach((id) => $(id).addEventListener("change", () => { if (S.doc) updateMap(); else legend(null); }));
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

  function mapMode() {
    const d = S.doc;
    if (!d || !d.species) return null;
    if (S.sp && S.sp in S.sIndex) return "sp";
    if (S.guild && S.gIndex[S.guild]?.richness) return "guild";
    return null;
  }

  // predicted site use summed over species j in js, on every grid cell (one species: its site use, a guild: its
  // expected number of species per site)
  function surface(js) {
    const g = S.grid, D = unitDensities(), th = S.doc.species.theta, out = new Float32Array(g.col.length);
    const lams = js.map((j) => th[j].map((t) => -Math.log(Math.max(1e-9, 1 - Math.min(t, 0.999999)))));
    for (let i = 0; i < out.length; i++) {
      const row = D[i];
      let tot = 0;
      for (const lam of lams) {
        let eta = 0;
        for (let k = 0; k < lam.length; k++) eta += row[k] * lam[k];
        tot += 1 - Math.exp(-eta);
      }
      out[i] = tot;
    }
    return out;
  }

  function paint(vals, vmax) {
    const g = S.grid, d = S.doc;
    const cv = document.createElement("canvas"); cv.width = g.cols; cv.height = g.rows;
    const ctx = cv.getContext("2d"), img = ctx.createImageData(g.cols, g.rows);
    for (let i = 0; i < g.col.length; i++) {
      const rgb = d3.rgb(d3.interpolateViridis(Math.min(1, vals[i] / vmax)));
      const o = 4 * (g.row[i] * g.cols + g.col[i]);
      const supported = !d.support || d.support[i] <= 60;
      img.data[o] = rgb.r; img.data[o + 1] = rgb.g; img.data[o + 2] = rgb.b; img.data[o + 3] = supported ? 215 : 60;
    }
    ctx.putImageData(img, 0, 0);
    const [s, w] = inv(g.x0, g.y1 - g.rows * g.cell), [n, e] = inv(g.x0 + g.cols * g.cell, g.y1);
    psiLayer = L.imageOverlay(cv.toDataURL(), [[s, w], [n, e]], { opacity: 0.85, className: "pixelated" }).addTo(map);
  }

  const niceMax = (v) => (v <= 1 ? 1 : v <= 5 ? Math.ceil(v * 2) / 2 : Math.ceil(v));

  function updateMap() {
    const d = S.doc, showHab = $("#show-habitat").checked, showPsi = $("#show-psi").checked, showSites = $("#show-sites").checked;
    const mode = mapMode();
    if (showHab) { habLayer.addTo(map); habLayer.setOpacity(mode && showPsi ? 0.25 : 0.6); } else habLayer.remove();
    if (psiLayer) { psiLayer.remove(); psiLayer = null; }
    const gm = mode === "guild" ? S.gIndex[S.guild].members : null;
    let scale = null;
    if (mode && showPsi) {
      const vals = surface(mode === "sp" ? [S.sIndex[S.sp]] : gm);
      const vmax = mode === "sp" ? 1 : niceMax(d3.max(vals) || 0);
      paint(vals, vmax);
      scale = { mode, vmax };
    }
    siteLayer.clearLayers();
    if (showSites && d.sites) {
      let det = null, cnt = null, who = null, cmax = 1;
      if (mode === "sp") det = Object.fromEntries((d.detections[S.sp] || []).map(([i, n]) => [i, n]));
      if (mode === "guild") {
        cnt = new Array(d.sites.length).fill(0); who = d.sites.map(() => []);
        gm.forEach((j) => { const c = d.species.codes[j]; (d.detections[c] || []).forEach(([i]) => { cnt[i]++; who[i].push(c); }); });
        cmax = Math.max(1, ...cnt);
      }
      d.sites.forEach(([loc, name, lat, lng, visits, dom, dens], i) => {
        if (lat == null) return;
        const u = S.units[dom], hit = det ? det[i] : null, k = cnt ? cnt[i] : 0;
        const style = det ? { weight: 1.6, color: hit ? css("--fg") : css("--muted"), fillColor: hit ? css("--fg") : "#ffffff", fillOpacity: hit ? 0.9 : 0.15 }
          : cnt ? { weight: 1.4, color: k ? css("--fg") : css("--muted"), fillColor: k ? css("--fg") : "#ffffff", fillOpacity: k ? 0.25 + 0.7 * k / cmax : 0.15 }
            : { weight: 1, color: "#ffffff", fillColor: u.color, fillOpacity: 0.95 };
        const mk = L.circleMarker([lat, lng], { radius: 3.5 + visits * 1.1, ...style });
        const top = dens.map((v, kk) => [v, kk]).sort((a, b) => b[0] - a[0]).slice(0, 3).filter((x) => x[0] > 0)
          .map(([v, kk]) => `<span class="sw" style="background:${S.units[kk].color}"></span>${esc(S.units[kk].short)} ${v}%`).join("<br>");
        let what = "";
        if (det) what = `<br><b>${esc(nm(S.sp))}</b>: ${hit ? `detected on ${hit} of ${visits}` : "not detected"}`;
        if (cnt) {
          const names = who[i].map(nm).sort();
          what = `<br><b>${esc(guildDef(S.guild).label)}</b>: ${k ? `${k} species detected` : "none detected"}` +
            (k ? `<div class="names" style="margin-top:2px">${esc(names.slice(0, 10).join(", "))}${k > 10 ? ` +${k - 10}` : ""}</div>` : "");
        }
        mk.bindPopup(`<h4>${esc(name || loc)}</h4>${visits} visits sampled this week${what}` +
          `<div style="margin-top:6px">${top}</div><div style="margin-top:6px"><a href="https://ebird.org/hotspot/${encodeURIComponent(loc)}" target="_blank" rel="noopener">eBird hotspot page</a></div>`);
        mk.addTo(siteLayer);
      });
    }
    legend(scale);
  }

  function legend(scale) {
    const el = $("#map-legend");
    const hab = `<div class="items">${S.legend.classes.map((c) => `<span title="${esc(c.label)}"><span class="sw" style="background:${c.color}"></span>${esc(c.short)}</span>`).join("")}</div>`;
    let ramp = "";
    if (scale) {
      const cv = document.createElement("canvas"); cv.width = 140; cv.height = 10;
      const ctx = cv.getContext("2d");
      for (let i = 0; i < 140; i++) { ctx.fillStyle = d3.interpolateViridis(i / 139); ctx.fillRect(i, 0, 1, 10); }
      const img = `<img src="${cv.toDataURL()}" alt="" width="140" height="10">`;
      ramp = scale.mode === "sp"
        ? `<div class="ramp"><span>Predicted use</span><span class="scale">0% ${img} 100%</span><span>faded = habitat mix unlike any sampled site · ● detected ○ not detected</span></div>`
        : `<div class="ramp"><span>Expected ${esc(guildDef(S.guild).label)} species per site</span><span class="scale">0 ${img} ${scale.vmax}</span><span>faded = habitat mix unlike any sampled site · darker dots = more of the guild detected</span></div>`;
    }
    el.innerHTML = ramp + ($("#show-habitat").checked ? hab : "");
  }

  boot().catch((e) => {
    console.error(e);
    $("#tiles").innerHTML = `<div class="empty">Couldn't load the data (${esc(e.message)}).</div>`;
  });
})();
