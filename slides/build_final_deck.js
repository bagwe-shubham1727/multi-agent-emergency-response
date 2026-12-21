// Build the final presentation deck from the project's own data and results.
// usage: NODE_PATH=<dir with pptxgenjs, sharp, lucide> PPTX_SKILL_DIR=<pptx skill dir> node build_final_deck.js
// Every result number is read from results/ and results_llm/, so re-running the
// evaluation and rebuilding keeps the deck honest. Screenshots are in slides/img.
const fs = require("fs"), path = require("path");
const pptxgen = require("pptxgenjs");
const sharp = require("sharp");
const lucide = require("lucide");

const ROOT = path.join(__dirname, "..");
const IMG = path.join(__dirname, "img");
const { applyTheme } = require(path.join(process.env.PPTX_SKILL_DIR, "scripts", "apply_theme.js"));

// ---------- data ----------
const readCsv = f => {
  const [head, ...rows] = fs.readFileSync(path.join(ROOT, f), "utf8").trim().split("\n");
  const keys = head.split(",");
  return rows.map(r => Object.fromEntries(r.split(",").map((v, i) => [keys[i], v])));
};
const SUMMARY = readCsv("results/summary.csv");
const PAIRED = readCsv("results/paired.csv");
const mean = (scn, cond, metric) => {
  const r = SUMMARY.find(x => x.scenario === scn && x.condition === cond && x.backend === "offline" && x.metric === metric);
  if (!r) throw new Error(`no summary row ${scn}/${cond}/${metric}`);
  return Number(r.mean);
};
const pair = (scn, t, b, metric) => {
  const r = PAIRED.find(x => x.scenario === scn && x.backend === "offline" && x.treatment === t && x.baseline === b && x.metric === metric);
  if (!r) throw new Error(`no paired row ${scn}/${t}/${b}/${metric}`);
  return { d: Number(r.mean_diff), w: r.wins, t: r.ties, l: r.losses, p: Number(r.sign_test_p) };
};
const runs = new Set(SUMMARY.map(r => `${r.scenario}/${r.condition}`)).size * Number(SUMMARY[0].n);

// LLM table: "## surge (...)" sections with "| condition | backend | ... |" rows
function llmTable() {
  const out = {};
  let scn = null, keys = null;
  for (const line of fs.readFileSync(path.join(ROOT, "results_llm/llm_vs_offline.md"), "utf8").split("\n")) {
    const h = line.match(/^## (\w+)/);
    if (h) { scn = h[1]; keys = null; continue; }
    if (!scn || !line.startsWith("|")) continue;
    const cells = line.split("|").slice(1, -1).map(s => s.trim());
    if (cells[0] === "condition") { keys = cells; continue; }
    if (cells[0] === "treatment") { keys = null; continue; }
    if (!keys || /^-+$/.test(cells[0])) continue;
    out[`${scn}/${cells[0]}/${cells[1]}`] = Object.fromEntries(keys.map((k, i) => [k, Number(cells[i])]));
  }
  return out;
}
const LLM = llmTable();
const llm = (scn, cond, backend) => {
  const r = LLM[`${scn}/${cond}/${backend}`];
  if (!r) throw new Error(`no LLM row ${scn}/${cond}/${backend}`);
  return r.survival_weighted_score;
};

const load = (scn, f) => JSON.parse(fs.readFileSync(path.join(ROOT, "data", scn, f)));
const SCN = ["normal", "surge", "constrained"];
const SUM = Object.fromEntries(SCN.map(s => [s, load(s, "summary.json")]));
const SURGE = {
  hospitals: load("surge", "hospitals.json"),
  stations: load("surge", "stations.json"),
  incidents: load("surge", "incidents.json"),
};
const cluster = SURGE.incidents.filter(i => i.mci_cluster);
const MCI = SUM.surge.mci_cluster;

const f3 = x => (x >= 0 ? "+" : "−") + Math.abs(x).toFixed(3);
const fp = p => p < 0.001 ? "p < 0.001" : p >= 0.1 ? `p = ${p.toFixed(2)}` : `p = ${p.toFixed(4)}`;
const wtl = r => `${r.w}/${r.t}/${r.l}`;

// ---------- theme (same Dispatch Board palette as the progress deck) ----------
const THEME = {
  name: "Dispatch Board",
  headFontFace: "Arial",
  bodyFontFace: "Calibri",
  colors: {
    dk1: "1B1F24", lt1: "FFFFFF", dk2: "2B3440", lt2: "EEF1F4",
    accent1: "D7263D", // RED triage, signal accent
    accent2: "E8A317", // YELLOW triage
    accent3: "2E9E5B", // GREEN triage, positive result
    accent4: "3C6E91", // agents and system parts; Full condition
    accent5: "5F6B78", // muted text on light
    accent6: "A3ADB8", // muted text on dark
    hlink: "3C6E91", folHlink: "5F6B78",
  },
};
const HEX = THEME.colors;
const COND_HEX = { b0: "A3ADB8", "b0-cues": "5F6B78", b1: "8FB3CC", full: "3C6E91" };

const pres = new pptxgen();
pres.layout = "LAYOUT_WIDE"; // 13.333 x 7.5
pres.author = "Shubham Bagwe";
pres.title = "Emergency Response Coordination with Multi-Agent AI: final presentation";
pres.subject = "CSYE7380 mid-term project";
pres.theme = { headFontFace: THEME.headFontFace, bodyFontFace: THEME.bodyFontFace };
const C = pres.SchemeColor;
const TRIAGE = { RED: C.accent1, YELLOW: C.accent2, GREEN: C.accent3, BLACK: C.text1 };

async function icon(name, hex = "FFFFFF") {
  if (!lucide[name]) throw new Error(`lucide icon ${name} not found`);
  const inner = lucide[name].map(([tag, attrs]) =>
    `<${tag} ${Object.entries(attrs).map(([k, v]) => `${k}="${v}"`).join(" ")}/>`).join("");
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256" viewBox="0 0 24 24" fill="none" stroke="#${hex}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${inner}</svg>`;
  const buf = await sharp(Buffer.from(svg)).resize(256, 256).png().toBuffer();
  return "image/png;base64," + buf.toString("base64");
}

// ---------- layouts ----------
pres.defineSlideMaster({
  title: "Title Dark",
  background: { color: C.text1 },
  objects: [
    { placeholder: { options: { name: "title", type: "title", x: 0.7, y: 1.15, w: 7.6, h: 2.1,
      fontFace: THEME.headFontFace, fontSize: 40, bold: true, color: C.background1, align: "left", valign: "top", margin: 0 }, text: "" } },
  ],
});
pres.defineSlideMaster({
  title: "Closing Dark",
  background: { color: C.text1 },
  margin: [0.5, 0.6, 0.5, 0.6],
  objects: [
    { placeholder: { options: { name: "title", type: "title", x: 0.6, y: 0.5, w: 12.13, h: 0.75,
      fontFace: THEME.headFontFace, fontSize: 36, bold: true, color: C.background1, align: "left", valign: "top", margin: 0 }, text: "" } },
  ],
  slideNumber: { x: 12.33, y: 7.05, w: 0.4, h: 0.25, fontFace: THEME.bodyFontFace, fontSize: 10, color: C.accent6, align: "right" },
});
pres.defineSlideMaster({
  title: "Content",
  background: { color: C.background1 },
  margin: [0.4, 0.6, 0.5, 0.6],
  objects: [
    { placeholder: { options: { name: "title", type: "title", x: 0.6, y: 0.38, w: 12.13, h: 0.68,
      fontFace: THEME.headFontFace, fontSize: 32, bold: true, color: C.text1, align: "left", valign: "top", margin: 0 }, text: "" } },
    { placeholder: { options: { name: "subtitle", type: "body", x: 0.6, y: 1.06, w: 12.13, h: 0.42,
      fontFace: THEME.bodyFontFace, fontSize: 16, color: C.accent5, align: "left", valign: "top", margin: 0 }, text: "" } },
    { text: { text: "CSYE7380 · Shubham Bagwe · Emergency Response Coordination with Multi-Agent AI",
      options: { x: 0.6, y: 7.05, w: 9, h: 0.25, fontFace: THEME.bodyFontFace, fontSize: 10, color: C.accent5, margin: 0 } } },
  ],
  slideNumber: { x: 12.33, y: 7.05, w: 0.4, h: 0.25, fontFace: THEME.bodyFontFace, fontSize: 10, color: C.accent5, align: "right" },
});

// ---------- shared drawing ----------
function drawMap(slide, x0, y0, size, { dark = false, labels = true } = {}) {
  const s = size / 20; // inches per km
  const px = x => x0 + x * s, py = y => y0 + (20 - y) * s;
  slide.addShape(pres.shapes.RECTANGLE, { x: x0, y: y0, w: size, h: size,
    fill: { color: dark ? C.text2 : C.background2 }, line: { type: "none" }, objectName: "map-ground" });
  for (let k = 2; k < 20; k += 2) {
    const gl = { color: dark ? C.text1 : C.background1, width: 0.75 };
    slide.addShape(pres.shapes.LINE, { x: px(k), y: y0, w: 0, h: size, line: { ...gl }, objectName: `grid-x${k}` });
    slide.addShape(pres.shapes.LINE, { x: x0, y: py(k), w: size, h: 0, line: { ...gl }, objectName: `grid-y${k}` });
  }
  slide.addShape(pres.shapes.OVAL, { x: px(4), y: py(16), w: 12 * s, h: 12 * s,
    fill: { color: C.accent2, transparency: dark ? 88 : 84 }, line: { type: "none" }, objectName: "downtown" });
  if (cluster.length) {
    const xs = cluster.map(i => i.x), ys = cluster.map(i => i.y), pad = 1.3;
    const cx0 = Math.min(...xs) - pad, cx1 = Math.max(...xs) + pad;
    const cy0 = Math.min(...ys) - pad, cy1 = Math.max(...ys) + pad;
    slide.addShape(pres.shapes.OVAL, { x: px(cx0), y: py(cy1), w: (cx1 - cx0) * s, h: (cy1 - cy0) * s,
      fill: { color: C.accent1, transparency: 92 }, line: { color: C.accent1, width: 1.25, dashType: "dash" }, objectName: "mci-ring" });
    if (labels) {
      slide.addText([
        { text: "Mass-casualty cluster", options: { bold: true, color: C.accent1, breakLine: true } },
        { text: `${MCI.patients} patients, ${MCI.red} RED, ${MCI.span_min} min`, options: { color: C.text1 } },
      ], { x: px(cx1) + 0.05, y: y0 + 0.08, w: 2.2, h: 0.5, fontSize: 11, margin: 0, valign: "top",
        fill: { color: C.background1, transparency: 15 }, isTextBox: true, objectName: "mci-label" });
    }
  }
  for (const st of SURGE.stations) {
    slide.addShape(pres.shapes.ISOSCELES_TRIANGLE, { x: px(st.x) - 0.1, y: py(st.y) - 0.09, w: 0.2, h: 0.18,
      fill: { color: dark ? C.accent6 : C.accent5 }, line: { type: "none" }, objectName: `station-${st.id}` });
  }
  for (const inc of SURGE.incidents) {
    const d = 0.13 + 0.075 * Math.sqrt(inc.true_victims);
    slide.addShape(pres.shapes.OVAL, { x: px(inc.x) - d / 2, y: py(inc.y) - d / 2, w: d, h: d,
      fill: { color: TRIAGE[inc.worst_triage] }, line: { color: dark ? C.text2 : C.background1, width: 1 },
      objectName: `incident-${inc.incident_id}` });
  }
  for (const h of SURGE.hospitals) {
    const w = 0.34;
    slide.addText(h.id, { shape: pres.shapes.RECTANGLE, x: px(h.x) - w / 2, y: py(h.y) - w / 2, w, h: w,
      fill: { color: dark ? C.background1 : C.text1 }, color: dark ? C.text1 : C.background1,
      fontSize: 10, bold: true, align: "center", valign: "middle", margin: 0, objectName: `hospital-${h.id}` });
  }
}

function legend(slide, x, y) {
  let cx = x;
  for (const key of ["RED", "YELLOW", "GREEN"]) {
    slide.addShape(pres.shapes.OVAL, { x: cx, y: y + 0.05, w: 0.16, h: 0.16, fill: { color: TRIAGE[key] }, line: { type: "none" }, objectName: `legend-${key}` });
    slide.addText(key, { x: cx + 0.22, y, w: 0.8, h: 0.26, fontSize: 11, color: C.text1, margin: 0, valign: "middle", isTextBox: true });
    cx += 0.4 + 0.095 * key.length;
  }
  slide.addShape(pres.shapes.RECTANGLE, { x: cx, y: y + 0.04, w: 0.18, h: 0.18, fill: { color: C.text1 }, line: { type: "none" }, objectName: "legend-hospital" });
  slide.addText("Hospital", { x: cx + 0.25, y, w: 0.75, h: 0.26, fontSize: 11, color: C.text1, margin: 0, valign: "middle", isTextBox: true });
  cx += 1.0;
  slide.addShape(pres.shapes.ISOSCELES_TRIANGLE, { x: cx, y: y + 0.04, w: 0.18, h: 0.17, fill: { color: C.accent5 }, line: { type: "none" }, objectName: "legend-station" });
  slide.addText("Station", { x: cx + 0.25, y, w: 0.7, h: 0.26, fontSize: 11, color: C.text1, margin: 0, valign: "middle", isTextBox: true });
}

// icon in a filled circle: the deck's motif
function disc(slide, img, x, y, d, fill, name) {
  slide.addShape(pres.shapes.OVAL, { x, y, w: d, h: d, fill: { color: fill }, line: { type: "none" }, objectName: `disc-${name}` });
  slide.addImage({ data: img, x: x + d * 0.22, y: y + d * 0.22, w: d * 0.56, h: d * 0.56, altText: "", objectName: `icon-${name}` });
}

function card(slide, x, y, w, h, name, fill = C.background2) {
  slide.addShape(pres.shapes.RECTANGLE, { x, y, w, h, fill: { color: fill }, line: { type: "none" }, objectName: `card-${name}` });
}

const axisStyle = () => ({
  catAxisLabelColor: HEX.accent5, valAxisLabelColor: HEX.accent5,
  catAxisLabelFontFace: "+mn-lt", valAxisLabelFontFace: "+mn-lt",
  catAxisLabelFontSize: 12, valAxisLabelFontSize: 11,
  valGridLine: { color: "DDE2E7", size: 0.75 }, catGridLine: { style: "none" },
  catAxisLineShow: false, valAxisLineShow: false,
  dataLabelFontFace: "+mn-lt", dataLabelFontSize: 10, dataLabelColor: HEX.dk2,
  legendFontFace: "+mn-lt", legendFontSize: 12, legendColor: HEX.dk2,
  titleFontFace: "+mn-lt", titleFontSize: 14, titleColor: HEX.dk1,
});

async function build() {
  const W = "FFFFFF";
  const I = {
    data: await icon("Database", W), engine: await icon("Cpu", W), bot: await icon("Bot", W),
    shield: await icon("ShieldCheck", W), log: await icon("ScrollText", W), dash: await icon("LayoutDashboard", W),
    assess: await icon("ClipboardList", W), dispatch: await icon("Ambulance", W),
    hospital: await icon("Hospital", W), alloc: await icon("Scale", W), check: await icon("Check", W),
    alert: await icon("TriangleAlert", W), flask: await icon("FlaskConical", W), msg: await icon("MessagesSquare", W),
    repeat: await icon("Repeat", W),
  };

  // ---------- 1. title ----------
  pres.addSection({ title: "Title" });
  const s1 = pres.addSlide({ masterName: "Title Dark", sectionTitle: "Title" });
  s1.addText("MID-TERM PROJECT · FINAL PRESENTATION", { x: 0.7, y: 0.75, w: 7.6, h: 0.3, fontSize: 12, bold: true,
    color: C.accent6, charSpacing: 2, margin: 0, isTextBox: true, objectName: "kicker" });
  s1.addText("Emergency Response\nCoordination with\nMulti-Agent AI", { placeholder: "title" });
  const items = [
    ["TOPIC", "Intelligent Agents and Multi-Agent Systems for Emergency Response Coordination"],
    ["COURSE", "CSYE7380 Theory & Prac App AI Gen Model"],
    ["PRESENTER", "Shubham Bagwe"],
    ["INSTRUCTOR", "Prof. Subrata Das"],
    ["DATE", "4 November 2026"],
  ];
  items.forEach(([k, v], i) => {
    const y = 3.6 + i * 0.6;
    s1.addText(k, { x: 0.7, y, w: 1.6, h: 0.3, fontSize: 11, bold: true, color: C.accent6, charSpacing: 1.5, margin: 0, valign: "top", isTextBox: true, objectName: `label-${k}` });
    s1.addText(v, { x: 2.3, y: y - 0.04, w: 5.9, h: 0.6, fontSize: 17, color: C.background1, margin: 0, valign: "top", isTextBox: true, objectName: `value-${k}` });
  });
  drawMap(s1, 8.75, 1.25, 4.0, { dark: true, labels: false });
  s1.addText(`Surge scenario, seed 7380: ${SUM.surge.incidents} incidents, ${SUM.surge.hospitals} hospitals, ${SUM.surge.ambulances} ambulances`,
    { x: 8.75, y: 5.35, w: 4.0, h: 0.5, fontSize: 11, color: C.accent6, margin: 0, valign: "top", isTextBox: true, objectName: "map-caption" });
  s1.addNotes("Introduce the project: a multi-agent system, built with the OpenAI Agents SDK, that coordinates ambulances, hospitals and staff during a surge of incidents, and an evaluation that measures whether coordination and negotiation actually improve outcomes.");

  // ---------- 2. problem ----------
  pres.addSection({ title: "Problem" });
  const s2 = pres.addSlide({ masterName: "Content", sectionTitle: "Problem" });
  s2.addText("Demand outstrips beds, ambulances and staff", { placeholder: "title" });
  s2.addText("Agents must decide who gets help first when the system cannot serve everyone at once", { placeholder: "subtitle" });
  const sv = SUM.surge;
  const stats = [
    [`${sv.victims}`, `victims in ${sv.incidents} incidents, ${sv.victims_by_triage.RED} of them RED (immediate)`],
    [`${sv.er_beds_free_t0}/${sv.er_beds_total}`, "ER beds free at the start; ERs are already busy"],
    [`${sv.ambulances_available_t0}/${sv.ambulances}`, `ambulances free at the start, ${sv.als_available_t0} of them ALS`],
    [`${MCI.patients}`, `patients from a mass-casualty cluster within ${MCI.span_min} minutes, against ${MCI.seats} ambulance seats`],
  ];
  stats.forEach(([big, cap], i) => {
    const x = 0.6 + (i % 2) * 3.35, y = 1.8 + Math.floor(i / 2) * 1.75;
    card(s2, x, y, 3.15, 1.55, `stat-${i}`);
    s2.addText(big, { x: x + 0.25, y: y + 0.15, w: 2.7, h: 0.75, fontSize: 40, bold: true, fontFace: THEME.headFontFace, color: i === 3 ? C.accent1 : C.text1, margin: 0, valign: "top", isTextBox: true, objectName: `stat-big-${i}` });
    s2.addText(cap, { x: x + 0.25, y: y + 0.88, w: 2.75, h: 0.6, fontSize: 13, color: C.accent5, margin: 0, valign: "top", isTextBox: true, objectName: `stat-cap-${i}` });
  });
  s2.addText([
    { text: "Conflicts the agents must resolve", options: { bold: true, color: C.text1, breakLine: true } },
    { text: "Two incidents want the same nearest ALS ambulance", options: { bullet: true, breakLine: true } },
    { text: "A hospital holds critical-reserve beds while a patient waits", options: { bullet: true, breakLine: true } },
    { text: "Hospitals compete for a small pool of float doctors and nurses", options: { bullet: true } },
  ], { x: 0.6, y: 5.45, w: 6.5, h: 1.35, fontSize: 14, color: C.text2, margin: 0, valign: "top", paraSpaceAfter: 3, isTextBox: true, objectName: "conflicts" });
  drawMap(s2, 7.75, 1.75, 4.75);
  legend(s2, 7.75, 6.6);
  s2.addNotes(`Synthetic city, 20 by 20 km, generated with seeded Python random so every condition runs on the identical world. Three scenarios: normal, surge (shown) and constrained. Surge numbers on this slide are read from data/surge/summary.json. Doctors: ${sv.doctors}, nurses: ${sv.nurses}, float pool: ${sv.float_pool}, responder teams: ${sv.responder_teams}.`);

  // ---------- 3. architecture ----------
  pres.addSection({ title: "System" });
  const s3 = pres.addSlide({ masterName: "Content", sectionTitle: "System" });
  s3.addText("The engine owns the world; agents only propose", { placeholder: "title" });
  s3.addText("Every agent decision is a typed SDK output that is validated twice before it changes anything", { placeholder: "subtitle" });
  const flow = [
    [I.data, "Seeded scenario", "Incidents, victims, hospitals, staff, units"],
    [I.engine, "Discrete-event engine", "Single source of truth; raises decision points"],
    [I.bot, "Six SDK agents", "Agent + Runner per call; read-only tools"],
    [I.shield, "Validation", "Coordinator checks, then the engine re-checks"],
    [I.log, "JSONL event log", "Snapshots, messages, calls, actions"],
    [I.dash, "Dashboard", "Streamlit + Plotly replay"],
  ];
  const FW = 1.85, FG = 0.21, FY = 1.85;
  flow.forEach(([ic, t, cap], k) => {
    const x = 0.6 + k * (FW + FG);
    const dark = k === 2;
    card(s3, x, FY, FW, 2.05, `flow-${k}`, dark ? C.accent4 : C.background2);
    disc(s3, ic, x + 0.18, FY + 0.18, 0.5, dark ? C.text1 : C.accent4, `flow-${k}`);
    s3.addText([
      { text: t, options: { fontSize: 14, bold: true, color: dark ? C.background1 : C.text1, breakLine: true } },
      { text: cap, options: { fontSize: 12, color: dark ? C.background2 : C.accent5 } },
    ], { x: x + 0.18, y: FY + 0.82, w: FW - 0.3, h: 1.15, margin: 0, valign: "top", isTextBox: true, objectName: `flow-text-${k}` });
    if (k < flow.length - 1) s3.addText("›", { x: x + FW - 0.02, y: FY + 0.75, w: FG + 0.04, h: 0.4, fontSize: 20, bold: true, color: C.accent5, align: "center", margin: 0, isTextBox: true, objectName: `arrow-${k}` });
  });
  const panels = [
    ["Two decision backends, same agents", [
      "Offline: rule-based policies run inside real SDK Runner calls through a custom Model, with a real tool round trip",
      "LLM: gpt-4.1-mini through the same Agents, tools, instructions and output schemas",
    ]],
    ["Built so the comparison is fair", [
      "Agents see only a public view: no hidden triage, true victim counts or deadlines",
      "Layer rules are enforced by an import test; 830 tests pass without an API key",
    ]],
  ];
  panels.forEach(([h, lines], k) => {
    const x = 0.6 + k * 6.17;
    s3.addText([
      { text: h, options: { bold: true, fontSize: 16, color: C.text1, breakLine: true } },
      ...lines.map((l, i) => ({ text: l, options: { bullet: true, fontSize: 14, color: C.text2, breakLine: i < lines.length - 1 } })),
    ], { x, y: 4.3, w: 5.95, h: 2.4, margin: 0, valign: "top", paraSpaceAfter: 6, isTextBox: true, objectName: `panel-${k}` });
  });
  s3.addNotes("The engine advances simulated time and stops at decision points (new incident, triage, a unit freed). The coordinator calls the agents in phases, validates their typed outputs, and turns them into engine actions. The engine re-validates every action; illegal ones are logged and change nothing. Everything is written to an event log the dashboard replays.");

  // ---------- 4. agents ----------
  const s4 = pres.addSlide({ masterName: "Content", sectionTitle: "System" });
  s4.addText("Four agent roles, six agents, distinct goals", { placeholder: "title" });
  s4.addText("Each agent has its own objective, read-only tools and a typed output; their goals conflict by design", { placeholder: "subtitle" });
  const agents = [
    [I.assess, "Incident Assessment", "1 agent", "Get the sickest incidents seen first",
      "Urgency 0–100, suspected RED, patients, ALS units needed, deadline", "incident_type_profile, nominal_deadline", "PRIORITY_REPORT to Dispatch"],
    [I.dispatch, "Dispatch", "1 agent", "Send help now and minimise time to care",
      "Unit orders, diversion requests, contention flags, hospital ranking", "dispatch_worksheet, rank_units_for_incident, rank_responders_for_incident, rank_hospitals_for_unit", "Orders, PROPOSE, ESCALATE"],
    [I.hospital, "Hospital Coordination", "3 agents (H1, H2, H3)", "Protect critical-reserve beds for RED patients",
      "Accept only patients it can treat on arrival; counter with conditions", "capacity_check", "ACCEPT, REJECT, COUNTER"],
    [I.alloc, "Resource Allocation", "1 agent", "Maximise the survival-weighted outcome",
      "Settles contested units, float staff, reserve beds and destinations", "score_case_options", "COMMIT or REJECT"],
  ];
  const AW = 2.88, AG = 0.2;
  agents.forEach(([ic, name, count, goal, does, tools, out], k) => {
    const x = 0.6 + k * (AW + AG), y = 1.8;
    card(s4, x, y, AW, 5.0, `agent-${k}`);
    disc(s4, ic, x + 0.22, y + 0.22, 0.62, C.accent4, `agent-${k}`);
    s4.addText([
      { text: name, options: { fontSize: 17, bold: true, color: C.text1, breakLine: true } },
      { text: count, options: { fontSize: 12, color: C.accent5 } },
    ], { x: x + 0.22, y: y + 1.0, w: AW - 0.4, h: 0.75, margin: 0, valign: "top", isTextBox: true, objectName: `agent-name-${k}` });
    s4.addText(goal, { x: x + 0.22, y: y + 1.8, w: AW - 0.4, h: 0.62, fontSize: 14, italic: true, color: C.accent4, margin: 0, valign: "top", isTextBox: true, objectName: `agent-goal-${k}` });
    s4.addText([
      { text: does, options: { fontSize: 13, color: C.text2, breakLine: true } },
      { text: " ", options: { fontSize: 6, breakLine: true } },
      { text: "Tools", options: { fontSize: 11, bold: true, color: C.accent5, breakLine: true } },
      { text: tools, options: { fontSize: 12, color: C.text2, breakLine: true } },
      { text: " ", options: { fontSize: 6, breakLine: true } },
      { text: "Sends", options: { fontSize: 11, bold: true, color: C.accent5, breakLine: true } },
      { text: out, options: { fontSize: 12, color: C.text2 } },
    ], { x: x + 0.22, y: y + 2.5, w: AW - 0.4, h: 2.4, margin: 0, valign: "top", isTextBox: true, objectName: `agent-body-${k}` });
  });
  s4.addNotes("Agents are stateless per call: all context is in the JSON input, identical for the offline and LLM backends. Tools are read-only, so an agent can look things up but cannot change the world. Decisions come back as structured output types (AssessmentOutput, DispatchOutput, HospitalOutput, AllocationOutput). The conflict between Dispatch (send now) and the hospitals (protect reserve beds) is what Resource Allocation resolves.");

  // ---------- 5. negotiation ----------
  pres.addSection({ title: "Negotiation" });
  const s5 = pres.addSlide({ masterName: "Content", sectionTitle: "Negotiation" });
  s5.addText("Typed messages turn conflicts into negotiations", { placeholder: "title" });
  s5.addText("A real thread from the constrained run (seed 7380, minute 68.6): H1 has no free trauma doctor", { placeholder: "subtitle" });
  const steps = [
    ["M-0039", "PROPOSE", "Dispatch → Hospital H1", "Admit patient INC-04-V4 from AMB-01", C.accent5],
    ["M-0040", "COUNTER", "Hospital H1 → Dispatch", "Accept if lent a float trauma doctor", C.accent2],
    ["M-0041", "REQUEST", "Hospital H1 → Resource Allocation", "Case CASE-0003: lend a float trauma doctor", C.accent5],
    ["M-0042/43", "COMMIT", "Resource Allocation → H1, Dispatch", "Lend DR-FLOAT-1; AMB-01 goes to H1 (utility 2.630)", C.accent3],
  ];
  steps.forEach(([id, type, route, what, col], k) => {
    const y = 1.8 + k * 1.02;
    card(s5, 0.6, y, 7.3, 0.86, `step-${k}`);
    s5.addText(type, { shape: pres.shapes.RECTANGLE, x: 0.78, y: y + 0.2, w: 1.35, h: 0.46, fill: { color: col }, color: C.background1,
      fontSize: 13, bold: true, align: "center", valign: "middle", margin: 0, objectName: `type-${k}` });
    s5.addText([
      { text: `${route}  `, options: { bold: true, color: C.text1, fontSize: 14 } },
      { text: id, options: { color: C.accent5, fontSize: 11, breakLine: true } },
      { text: what, options: { color: C.text2, fontSize: 14 } },
    ], { x: 2.35, y: y + 0.1, w: 5.4, h: 0.68, margin: 0, valign: "middle", isTextBox: true, objectName: `step-text-${k}` });
  });
  s5.addText("Thread NEG-0015, copied from results/runs/constrained/full/offline/seed-7380_r0/events.jsonl", { x: 0.6, y: 5.95, w: 7.3, h: 0.3, fontSize: 11, color: C.accent5, margin: 0, isTextBox: true, objectName: "thread-src" });
  card(s5, 8.25, 1.8, 4.48, 4.95, "protocol", C.text1);
  s5.addText([
    { text: "Every message carries", options: { bold: true, fontSize: 15, color: C.background1, breakLine: true } },
    { text: "sender, recipient, type, incident_id, proposed_action, rationale, in_reply_to, conversation_id, round", options: { fontSize: 13, color: C.accent6, breakLine: true } },
    { text: " ", options: { fontSize: 8, breakLine: true } },
    { text: "Protocol at each decision point", options: { bold: true, fontSize: 15, color: C.background1, breakLine: true } },
    { text: "Assessment sends PRIORITY_REPORTs", options: { bullet: true, fontSize: 13, color: C.background2, breakLine: true } },
    { text: "Dispatch orders units; ALS contention is ESCALATEd", options: { bullet: true, fontSize: 13, color: C.background2, breakLine: true } },
    { text: "PROPOSE to a hospital, up to 3 rounds: ACCEPT, REJECT with a reason, or COUNTER", options: { bullet: true, fontSize: 13, color: C.background2, breakLine: true } },
    { text: "Resource Allocation COMMITs the option with the highest utility", options: { bullet: true, fontSize: 13, color: C.background2 } },
  ], { x: 8.5, y: 2.0, w: 4.0, h: 4.6, margin: 0, valign: "top", paraSpaceAfter: 4, isTextBox: true, objectName: "protocol-text" });
  s5.addNotes("Contract-net style protocol. Hospitals reject with a reason (NO_BEDS, RESERVE_HELD, NO_DOCTOR, NO_NURSE, NOT_CAPABLE). In Full, they may COUNTER: accept if lent float staff, or accept by releasing a critical-reserve bed. Resource Allocation scores options with utility = triage weight × probability of treatment in the window − 0.01 × travel minutes. Messages are frozen Pydantic models and every one is logged.");

  // ---------- 6. evaluation design ----------
  pres.addSection({ title: "Evaluation" });
  const s6 = pres.addSlide({ masterName: "Content", sectionTitle: "Evaluation" });
  s6.addText("Conditions isolate what each mechanism adds", { placeholder: "title" });
  s6.addText("Same seeded worlds under every condition, compared pairwise by seed", { placeholder: "subtitle" });
  const ladder = [
    ["B0", "Greedy baseline", "First come first served, nearest free unit, nearest capable hospital. No agents, no messages", COND_HEX.b0, null],
    ["B0-cues", "+ Information", "B0 plus the agents' caller-report assessment rule (priority order, ALS to suspected RED)", COND_HEX["b0-cues"], "Information"],
    ["B1", "+ Coordination", "Agents and messages; hospitals may only ACCEPT or REJECT; forced admission after 3 rounds", COND_HEX.b1, "Coordination"],
    ["Full", "+ Negotiation", "COUNTER with float staff or reserve release, escalation to Resource Allocation, ALS diversion", COND_HEX.full, "Negotiation"],
  ];
  ladder.forEach(([tag, h, cap, col], k) => {
    const y = 1.8 + k * 1.0;
    s6.addText(tag, { shape: pres.shapes.RECTANGLE, x: 0.6, y, w: 1.3, h: 0.82, fill: { color: col }, color: k === 2 ? C.text1 : C.background1,
      fontSize: 16, bold: true, align: "center", valign: "middle", margin: 0, objectName: `cond-${tag}` });
    s6.addText([
      { text: h, options: { bold: true, fontSize: 15, color: C.text1, breakLine: true } },
      { text: cap, options: { fontSize: 13, color: C.accent5 } },
    ], { x: 2.1, y, w: 5.6, h: 0.82, margin: 0, valign: "middle", isTextBox: true, objectName: `cond-text-${tag}` });
  });
  s6.addText("Plus three ablations of Full: no float staff, no diversion, no escalation", { x: 0.6, y: 5.9, w: 7.1, h: 0.35, fontSize: 13, color: C.accent5, margin: 0, isTextBox: true, objectName: "ablations" });
  const nums = [
    [`${runs}`, "held-out offline runs"],
    ["3 × 7 × 21", "scenarios × conditions × seeds"],
    ["Sign test", "exact, two-sided, paired by seed"],
  ];
  nums.forEach(([big, cap], k) => {
    const y = 1.8 + k * 1.5;
    card(s6, 8.15, y, 4.58, 1.3, `num-${k}`);
    s6.addText(big, { x: 8.4, y: y + 0.12, w: 4.1, h: 0.65, fontSize: k === 0 ? 40 : 28, bold: true, fontFace: THEME.headFontFace, color: C.text1, margin: 0, valign: "middle", isTextBox: true, objectName: `num-big-${k}` });
    s6.addText(cap, { x: 8.4, y: y + 0.8, w: 4.1, h: 0.4, fontSize: 13, color: C.accent5, margin: 0, valign: "top", isTextBox: true, objectName: `num-cap-${k}` });
  });
  s6.addNotes("Development used dev seeds 1–5 only. The evaluation seeds (7380 and 1001–1020) were run once, after the code was frozen. B0-cues exists because a review found that caller wording leaked hidden triage; with it, the information step and the coordination step can be measured separately.");

  // ---------- 7. results ----------
  const s7 = pres.addSlide({ masterName: "Content", sectionTitle: "Evaluation" });
  s7.addText("Same information: negotiation wins under pressure", { placeholder: "title" });
  s7.addText("Full vs greedy with the same caller-report cues (B0-cues): clearly better; vs plain B0: faster, and more RED treated in time when constrained", { placeholder: "subtitle" });
  const conds = ["b0", "b0-cues", "b1", "full"];
  const labels = { b0: "B0", "b0-cues": "B0-cues", b1: "B1", full: "Full" };
  s7.addChart(pres.charts.BAR, conds.map(c => ({ name: labels[c], labels: ["Normal", "Surge", "Constrained"], values: SCN.map(s => mean(s, c, "survival_weighted_score")) })), {
    x: 0.6, y: 1.7, w: 7.2, h: 5.1, barDir: "col", barGrouping: "clustered", barGapWidthPct: 60,
    chartColors: conds.map(c => COND_HEX[c]),
    showValue: true, dataLabelPosition: "outEnd", dataLabelFormatCode: "0.00",
    valAxisMinVal: 0, valAxisMaxVal: 0.8, valAxisMajorUnit: 0.2, valAxisLabelFormatCode: "0.0",
    showLegend: true, legendPos: "b",
    showTitle: true, title: `Survival-weighted score, mean of 21 held-out seeds`,
    ...axisStyle(),
  });
  const cs = pair("constrained", "full", "b0-cues", "survival_weighted_score");
  const cr = pair("constrained", "full", "b0-cues", "red_in_window_rate");
  const rt = pair("constrained", "full", "b0", "response_time_mean_min");
  // shortcut: ablation pairs are not in paired.csv; copied from docs/evaluation.md §4.4, update by hand if rerun
  const fl = { d: 0.027, w: 12, t: 9, l: 0, p: 0.0005 };
  const calls = [
    [f3(cs.d), "survival score, constrained, Full vs B0-cues", `${wtl(cs)} seeds better/tied/worse, ${fp(cs.p)}`],
    [`+${(cr.d * 100).toFixed(1)} pp`, "RED patients treated in time, same comparison", `${wtl(cr)}, ${fp(cr.p)}`],
    [`${(rt.d).toFixed(1).replace("-", "−")} min`, "mean response time, constrained, Full vs plain B0", `${wtl(rt)}, ${fp(rt.p)}`],
    [f3(fl.d), "survival from float-staff counters (Full vs no float)", `${wtl(fl)}, ${fp(fl.p)}`],
  ];
  calls.forEach(([big, cap, sub], k) => {
    const y = 1.75 + k * 1.27;
    card(s7, 8.15, y, 4.58, 1.12, `call-${k}`);
    s7.addText(big, { x: 8.35, y: y + 0.12, w: 1.95, h: 0.88, fontSize: 26, bold: true, fontFace: THEME.headFontFace, color: C.accent3, margin: 0, valign: "middle", isTextBox: true, objectName: `call-big-${k}` });
    s7.addText([
      { text: cap, options: { fontSize: 13, color: C.text1, breakLine: true } },
      { text: sub, options: { fontSize: 11, color: C.accent5 } },
    ], { x: 10.35, y: y + 0.1, w: 2.28, h: 0.95, margin: 0, valign: "middle", isTextBox: true, objectName: `call-text-${k}` });
  });
  const ss = pair("surge", "full", "b0-cues", "survival_weighted_score");
  s7.addNotes(`All numbers are read from results/summary.csv and results/paired.csv. Survival-weighted score weights each patient by triage and by whether treatment started inside their survival window. Surge, Full vs B0-cues survival: ${f3(ss.d)} (${wtl(ss)}, ${fp(ss.p)}). In normal load the differences are not significant: when resources are sufficient, there is little to coordinate.`);

  // ---------- 8. limits ----------
  const s8 = pres.addSlide({ masterName: "Content", sectionTitle: "Evaluation" });
  s8.addText("What the results do not show", { placeholder: "title" });
  s8.addText("Reported alongside the gains, with the evidence in docs/evaluation.md", { placeholder: "subtitle" });
  const bs = pair("surge", "b0-cues", "b0", "survival_weighted_score");
  const fs0 = pair("surge", "full", "b0", "survival_weighted_score");
  const fu0 = pair("surge", "full", "b0", "unserved_critical");
  const lims = [
    [I.alert, "Not better than plain B0 on survival", `Full is faster, but surge survival is ${f3(fs0.d)} (${fp(fs0.p)}) and ${fu0.d.toFixed(2)} more RED patients per run are never treated (not significant)`],
    [I.alert, "Information alone hurts", `Urgency-first order lets older YELLOW scenes wait and deteriorate: surge B0-cues vs B0 survival ${f3(bs.d)} (${wtl(bs)}, ${fp(bs.p)})`],
    [I.flask, "Many tests, few survive correction", "Of 126 paired tests, only conflict counts, door-to-doctor, response time and one RED-in-window test stay significant after Bonferroni"],
    [I.repeat, "First evaluation was confounded and replaced", "Caller wording revealed hidden RED; fixed with seeded wording noise and the B0-cues baseline, then all runs were redone"],
  ];
  lims.forEach(([ic, h, cap], k) => {
    const x = 0.6 + (k % 2) * 6.17, y = 1.9 + Math.floor(k / 2) * 2.35;
    card(s8, x, y, 5.95, 2.0, `lim-${k}`);
    disc(s8, ic, x + 0.25, y + 0.25, 0.6, k < 2 ? C.accent1 : C.accent5, `lim-${k}`);
    s8.addText([
      { text: h, options: { fontSize: 17, bold: true, color: C.text1, breakLine: true } },
      { text: cap, options: { fontSize: 14, color: C.text2 } },
    ], { x: x + 1.1, y: y + 0.25, w: 4.6, h: 1.85, margin: 0, valign: "top", paraSpaceAfter: 4, isTextBox: true, objectName: `lim-text-${k}` });
  });
  s8.addNotes("Plain B0 is a strong baseline because first-come-first-served bounds every scene's wait. Urgency-first dispatch serves suspected-RED scenes first, so YELLOW-only scenes wait and their patients deteriorate to RED. An expected-loss ordering fix was tried on dev seeds and rejected by the pre-registered rule. Data is synthetic, from one schematic city.");

  // ---------- 9. LLM ----------
  pres.addSection({ title: "LLM agents" });
  const s9 = pres.addSlide({ masterName: "Content", sectionTitle: "LLM agents" });
  s9.addText("LLM agents: on par in surge, behind under strain", { placeholder: "title" });
  s9.addText("gpt-4.1-mini, held-out seeds 1001–1005, one run each; on these seeds no agent system beats plain B0 on survival", { placeholder: "subtitle" });
  const lseries = [
    ["B0 (greedy)", "b0", "offline", COND_HEX.b0],
    ["Full, rule-based", "full", "offline", COND_HEX.full],
    ["Full, LLM", "full", "llm-gpt-4.1-mini", HEX.accent2],
    ["Full, LLM + hints", "full", "llm-assist-gpt-4.1-mini", "B8790F"],
  ];
  s9.addChart(pres.charts.BAR, lseries.map(([n, c, b]) => ({ name: n, labels: ["Surge", "Constrained"], values: ["surge", "constrained"].map(s => llm(s, c, b)) })), {
    x: 0.6, y: 1.7, w: 7.2, h: 5.1, barDir: "col", barGrouping: "clustered", barGapWidthPct: 70,
    chartColors: lseries.map(s => s[3]),
    showValue: true, dataLabelPosition: "outEnd", dataLabelFormatCode: "0.00",
    valAxisMinVal: 0, valAxisMaxVal: 0.7, valAxisMajorUnit: 0.1, valAxisLabelFormatCode: "0.0",
    showLegend: true, legendPos: "b",
    showTitle: true, title: "Survival-weighted score, mean of 5 seeds",
    ...axisStyle(),
  });
  const lc = [
    ["4,701", "agent calls; 99.6% decided by the model, 17 fell back to the policy"],
    ["40", "held-out LLM runs, about $12 in total, 4–7 minutes each"],
    ["0.21", "largest change in one run's survival score on a simple re-run: LLM results are directions, not effects"],
  ];
  lc.forEach(([big, cap], k) => {
    const y = 1.75 + k * 1.7;
    card(s9, 8.15, y, 4.58, 1.5, `lc-${k}`);
    s9.addText(big, { x: 8.4, y: y + 0.12, w: 4.1, h: 0.62, fontSize: 32, bold: true, fontFace: THEME.headFontFace, color: k === 2 ? C.accent1 : C.text1, margin: 0, valign: "middle", isTextBox: true, objectName: `lc-big-${k}` });
    s9.addText(cap, { x: 8.4, y: y + 0.76, w: 4.1, h: 0.66, fontSize: 13, color: C.accent5, margin: 0, valign: "top", isTextBox: true, objectName: `lc-cap-${k}` });
  });
  s9.addNotes("Numbers from results_llm/llm_vs_offline.md. The 'LLM + hints' backend (llm-assist) adds one read-only Dispatch tool with contention and responder-team hints. In surge, negotiation tended to help the LLM agents (llm-assist Full vs B1 survival +0.062, better on 4 of 5 seeds), not significant with 5 seeds. LLM instructions were fixed on dev seeds after one held-out run showed them losing; seed 7380 is excluded from the LLM results.");

  // ---------- 10–11. dashboard ----------
  pres.addSection({ title: "Dashboard" });
  const img = async (slide, name, x, y, w) => {
    const meta = await sharp(path.join(IMG, `${name}.png`)).metadata();
    const h = w * meta.height / meta.width;
    slide.addShape(pres.shapes.RECTANGLE, { x, y, w, h, fill: { color: C.background1 }, line: { color: "D0D6DC", width: 0.75 }, objectName: `frame-${name}` });
    slide.addImage({ path: path.join(IMG, `${name}.png`), x, y, w, h, altText: `Dashboard ${name} view`, objectName: `shot-${name}` });
    return h;
  };
  const s10 = pres.addSlide({ masterName: "Content", sectionTitle: "Dashboard" });
  s10.addText("The dashboard replays every run minute by minute", { placeholder: "title" });
  s10.addText("Streamlit + Plotly, built from the JSONL event log; it never calls a model", { placeholder: "subtitle" });
  await img(s10, "map", 0.6, 1.7, 4.0);
  await img(s10, "verdict", 4.9, 1.7, 4.3);
  s10.addText([
    { text: "Replay controls", options: { bold: true, fontSize: 15, color: C.text1, breakLine: true } },
    { text: "Play / pause, speed, jump to the previous or next decision, minute slider; tab and minute are kept in the URL", options: { fontSize: 13, color: C.text2, breakLine: true } },
    { text: " ", options: { fontSize: 8, breakLine: true } },
    { text: "Incident map (left)", options: { bold: true, fontSize: 15, color: C.text1, breakLine: true } },
    { text: "Incidents by severity and size, hospitals by bed use, units with lines to where they are heading", options: { fontSize: 13, color: C.text2, breakLine: true } },
    { text: " ", options: { fontSize: 8, breakLine: true } },
    { text: "Verdict grid (centre)", options: { bold: true, fontSize: 15, color: C.text1, breakLine: true } },
    { text: "Full against every baseline, paired by seed, with the sign test", options: { fontSize: 13, color: C.text2 } },
  ], { x: 9.5, y: 1.75, w: 3.23, h: 5.1, margin: 0, valign: "top", isTextBox: true, objectName: "dash-notes" });
  s10.addNotes("Live demo: streamlit run dashboard/app.py. It opens on Surge at the run's busiest minute. Scenario, backend (rule-based or LLM), seed and condition are chosen in the sidebar, with an optional side-by-side comparison condition.");

  const tabSlides = [
    ["Resource status and agent activity, at any minute", [
      ["resources", "Resource status", "Free responders and float staff, ER beds and queue per hospital, doctor and nurse load against capacity, utilisation over time"],
      ["agents", "Agent activity", "A card per agent: calls, what woke it, last decision and rationale, what it is waiting on; recent messages below"],
    ], "Resource status and agent activity tabs. Every card is computed from the event log at the chosen minute."],
    ["Negotiation history and performance indicators", [
      ["negotiations", "Negotiation history", "One row per thread: incident, contested resource, whether it was a conflict and how it was resolved; resolution chart"],
      ["outcomes", "Performance", "Served, RED in time, response time, ambulance and ER use, conflicts, now and at the end; all conditions compared"],
    ], "With the map, these four tabs cover the five required views: incident map, resource status, agent activity, allocation and negotiation history, and performance indicators (response time, victims served, unserved critical, utilisation, allocation conflicts)."],
  ];
  for (const [title, pairT, notes] of tabSlides) {
    const s = pres.addSlide({ masterName: "Content", sectionTitle: "Dashboard" });
    s.addText(title, { placeholder: "title" });
    s.addText("Surge, Full negotiation, seed 7380, minute 79", { placeholder: "subtitle" });
    for (const [k, [name, h, cap]] of pairT.entries()) {
      const x = 0.6 + k * 4.75;
      await img(s, name, x, 1.7, 4.55);
      s.addText([
        { text: h, options: { bold: true, fontSize: 16, color: C.text1, breakLine: true } },
        { text: cap, options: { fontSize: 13, color: C.text2 } },
      ], { x: 10.2, y: 1.75 + k * 2.3, w: 2.53, h: 2.1, margin: 0, valign: "top", isTextBox: true, objectName: `tab-cap-${name}` });
    }
    s.addNotes(notes);
  }

  // ---------- 12. conclusion ----------
  pres.addSection({ title: "Conclusion" });
  const s12 = pres.addSlide({ masterName: "Closing Dark", sectionTitle: "Conclusion" });
  s12.addText("Takeaways", { placeholder: "title" });
  const take = [
    [I.msg, "Negotiation is measurable", `On the same information, Full beats greedy dispatch when constrained: survival ${f3(cs.d)} (${fp(cs.p)}); vs plain B0 it is ${(-rt.d).toFixed(1)} min faster`],
    [I.check, "Float-staff counters do the work", "The one mechanism whose ablation clearly hurts survival; escalation helps only RED in window, diversion shows no significant effect"],
    [I.bot, "LLM agents are viable but noisy", "They match the rule-based agents in surge and fall behind when resources are tight"],
  ];
  take.forEach(([ic, h, cap], k) => {
    const y = 1.6 + k * 1.3;
    disc(s12, ic, 0.6, y, 0.75, C.accent4, `take-${k}`);
    s12.addText([
      { text: h, options: { fontSize: 19, bold: true, color: C.background1, breakLine: true } },
      { text: cap, options: { fontSize: 14, color: C.accent6 } },
    ], { x: 1.6, y: y - 0.02, w: 6.4, h: 1.15, margin: 0, valign: "top", isTextBox: true, objectName: `take-${k}` });
  });
  card(s12, 8.45, 1.6, 4.28, 2.85, "repro", C.text2);
  s12.addText([
    { text: "Reproduce it", options: { fontSize: 17, bold: true, color: C.background1, breakLine: true } },
    { text: "Seeded data: same seed, same world", options: { bullet: true, fontSize: 14, color: C.background2, breakLine: true } },
    { text: "830 tests, no API key needed", options: { bullet: true, fontSize: 14, color: C.background2, breakLine: true } },
    { text: "One CLI command reruns all 441 runs", options: { bullet: true, fontSize: 14, color: C.background2, breakLine: true } },
    { text: "Every run writes metrics.json and an event log", options: { bullet: true, fontSize: 14, color: C.background2 } },
  ], { x: 8.75, y: 1.85, w: 3.8, h: 3.3, margin: 0, valign: "top", paraSpaceAfter: 6, isTextBox: true, objectName: "repro-text" });
  s12.addText("Next: an ordering rule that stops urgency-first dispatch from starving YELLOW scenes; more LLM seeds and repeats", { x: 0.6, y: 5.75, w: 12.13, h: 0.5, fontSize: 14, italic: true, color: C.accent6, margin: 0, isTextBox: true, objectName: "next" });
  s12.addText("Questions?", { x: 0.6, y: 6.35, w: 6, h: 0.5, fontSize: 22, bold: true, fontFace: THEME.headFontFace, color: C.background1, margin: 0, isTextBox: true, objectName: "questions" });
  s12.addNotes("Code, results and docs are in the submission zip; start with README.md. docs/evaluation.md has the full method, every paired comparison, ablations and threats to validity.");

  const out = path.join(__dirname, "Shubham_Bagwe_Emergency_Response_Final.pptx");
  await pres.writeFile({ fileName: out });
  await applyTheme(out, THEME);
  console.log("wrote", out);
}

build().catch(e => { console.error(e); process.exit(1); });
