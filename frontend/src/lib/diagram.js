// Turns the diagram JSON from an answer into Graphviz DOT in the CodeSense
// style, then draws it as SVG with Graphviz compiled to WebAssembly.
// Everything runs in the browser: no server, Docker or internet needed.

// colours per role: [fill, border]
const PALETTE = {
  light: {
    text: "#1f2933", edge: "#4a6b8a", edgeLabel: "#52606d", group: "#9aa5b1",
    input: ["#fde4d2", "#d9772f"], main: ["#1f4e79", "#1f4e79"], step: ["#e3edf8", "#3d6ea5"],
    storage: ["#e3f1dc", "#5b8f3e"], decision: ["#fff4c7", "#c79a1d"],
    error: ["#fad6cf", "#c0392b"], result: ["#e3f1dc", "#5b8f3e"],
  },
  dark: {
    text: "#e9edf2", edge: "#8aa4c0", edgeLabel: "#a9b4c0", group: "#55606c",
    input: ["#3b2a1e", "#e5925a"], main: ["#2b6cb0", "#2b6cb0"], step: ["#1b2735", "#6c9cd2"],
    storage: ["#1d2b19", "#7fb75e"], decision: ["#352f16", "#dcb94a"],
    error: ["#3a1e1b", "#e3705f"], result: ["#1d2b19", "#7fb75e"],
  },
};

// labels go into Graphviz HTML-like labels, so escape them
const esc = (s) =>
  String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
const q = (s) => `"${String(s).replace(/\\/g, "\\\\").replace(/"/g, '\\"')}"`;

export function parseSpec(text) {
  try {
    const spec = JSON.parse(text);
    if (!Array.isArray(spec?.nodes) || !Array.isArray(spec?.edges) || spec.nodes.length < 2) return null;
    return spec;
  } catch {
    return null;
  }
}

export function specToDot(spec, theme = "dark") {
  const p = PALETTE[theme] || PALETTE.dark;
  const dir = ["TB", "LR", "BT"].includes(spec.direction) ? spec.direction : "TB";
  const font = "Inter, IBM Plex Sans, Segoe UI, Arial";
  const out = [
    "digraph G {",
    `  graph [rankdir=${dir}, bgcolor="transparent", pad="0.25", nodesep="0.4", ranksep="0.3", fontname=${q(font)}, fontsize=13, fontcolor="${p.text}"];`,
    `  node [shape=box, style="rounded,filled", fontname=${q(font)}, fontsize=13, fontcolor="${p.text}", penwidth=1.4, margin="0.16,0.05", height=0.36];`,
    `  edge [color="${p.edge}", penwidth=1.3, arrowsize=0.7, fontname=${q(font)}, fontsize=11, fontcolor="${p.edgeLabel}"];`,
  ];
  const ids = new Set();
  for (const n of spec.nodes) {
    const role = PALETTE.dark[n.role] ? n.role : "step";
    const [fill, border] = p[role];
    const color = role === "main" ? "#ffffff" : p.text;
    let label = esc(n.label);
    if (spec.direction !== "TB" && role !== "decision" && n.sub) label = `<b>${label}</b>`;
    if (n.sub) label += `<br/><font point-size="11">${esc(n.sub)}</font>`;
    let shape = "";
    if (role === "storage") shape = ', shape=cylinder, style="filled", height=0.55';
    if (role === "decision") shape = ', shape=diamond, style="filled", height=0.75, margin="0.02"';
    out.push(`  ${q(n.id)} [label=<${label}>, fillcolor="${fill}", color="${border}", fontcolor="${color}"${shape}];`);
    ids.add(n.id);
  }
  (spec.groups || []).forEach((g, i) => {
    const members = (g.nodes || []).filter((id) => ids.has(id)).map(q).join("; ");
    if (!members) return;
    out.push(
      `  subgraph cluster_${i} { label=<${esc(g.label)}>; labeljust=l; style="dashed,rounded"; color="${p.group}"; fontsize=11; fontcolor="${p.edgeLabel}"; margin=12; ${members}; }`
    );
  });
  for (const e of spec.edges) {
    if (!ids.has(e.from) || !ids.has(e.to)) continue;
    const attrs = [];
    if (e.label) attrs.push(`label=<&nbsp;${esc(e.label)}&nbsp;>`);
    if (e.style === "dashed") attrs.push("style=dashed");
    if (e.kind === "extends") attrs.push("arrowhead=empty");
    out.push(`  ${q(e.from)} -> ${q(e.to)}${attrs.length ? ` [${attrs.join(", ")}]` : ""};`);
  }
  out.push("}");
  return out.join("\n");
}

// load the WebAssembly engine once, only when the first diagram appears
let enginePromise = null;
const engine = () => {
  if (!enginePromise) {
    enginePromise = import("@hpcc-js/wasm-graphviz").then(({ Graphviz }) => Graphviz.load());
  }
  return enginePromise;
};

// dot source -> object URL of the finished SVG. Kept for the whole session so a
// diagram that is shown again (re-render, theme switch back) appears instantly.
const urls = new Map();

export function cachedUrl(spec, theme) {
  return urls.get(specToDot(spec, theme)) || null;
}

export async function renderUrl(spec, theme) {
  const dot = specToDot(spec, theme);
  if (urls.has(dot)) return urls.get(dot);
  const gv = await engine();
  const svg = gv.dot(dot); // throws if Graphviz cannot lay it out
  const url = URL.createObjectURL(new Blob([svg], { type: "image/svg+xml" }));
  urls.set(dot, url);
  return url;
}
