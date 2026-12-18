"use strict";

const byId = (id) => document.getElementById(id);
const roles = ["gateway", "orders", "inventory"];
const scenarios = ["normal", "error", "slow", "fanout"];
const buttons = [...scenarios, "recover"].map(byId);
let selected = null;
let busy = false;
let live = true;
let liveStep = 0;
let liveTimer;
let liveGeneration = 0;
let drawing = false;
const recent = [];
const labels = {error: "Inventory error", slow: "Slow lookup"};
const topology = byId("topology");
const canvas = byId("links");
const context = canvas.getContext("2d");
const motion = matchMedia("(prefers-reduced-motion: reduce)");
const colors = {rpc: "#79b8ff", memory: "#62d5bc", control: "#b9a5fd", otlp: "#f0bb76"};
const links = [
  ["gateway", "orders", "rpc"],
  ["orders", "inventory", "rpc"],
  ...roles.flatMap((role) => [
    [role, `${role}-agent`, "memory"],
    [`${role}-agent`, "coordinator", "control"],
    [`${role}-agent`, "collector", "otlp"],
  ]),
  ["collector", "jaeger", "otlp"],
];

async function api(target, path, method = "GET") {
  const response = await fetch(`/api/${target}/${path}`, {
    method,
    headers: {"X-Hindsight-Demo": "1"},
    signal: AbortSignal.timeout(10000),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error);
  return data;
}

function refreshButtons() {
  for (const button of buttons) button.disabled = busy;
  byId("target").disabled = busy;
  byId("recover").disabled = busy || selected?.scenario !== "normal" || selected.requested;
}

function clear(status) {
  selected = null;
  topology.classList.remove("anomaly");
  invalidateGraph();
  document.querySelectorAll(".on").forEach((node) => node.classList.remove("on"));
  byId("trace-id").textContent = "—";
  byId("status").textContent = status;
  byId("control-state").textContent = "—";
  byId("export-state").textContent = "—";
  byId("hops").replaceChildren();
  byId("agents").replaceChildren();
  byId("jaeger-link").hidden = true;
  refreshButtons();
}

function pulse(node) {
  if (node.classList.contains("on")) return;
  node.classList.add("on");
  if (!matchMedia("(prefers-reduced-motion: reduce)").matches) {
    node.animate([{opacity: 0.5}, {opacity: 1}], {duration: 400});
  }
}

function list(id, rows) {
  byId(id).replaceChildren(...rows.map((row) => {
    const item = document.createElement("li");
    item.textContent = row;
    return item;
  }));
}

function render(current, {control, trace, jaeger}) {
  const observation = control[0] || current.observation;
  current.observation = observation;
  const counts = new Map();
  for (const span of trace?.spans ?? []) {
    counts.set(span.processID, (counts.get(span.processID) ?? 0) + 1);
  }
  const agents = new Map();
  const exports = [];
  for (const [process, numSpans] of counts) {
    const info = trace.processes[process];
    const tags = new Map(info.tags.map(({key, value}) => [key, value]));
    const id = tags.get("hindsight.agent.id");
    const pod = tags.get("k8s.pod.name");
    const name = pod || info.serviceName;
    if (id) agents.set(id, name);
    exports.push(`${name} · ${numSpans} ${numSpans === 1 ? "span" : "spans"}`);
    if (roles.includes(info.serviceName)) {
      current.forwarded.add(info.serviceName);
      if ((observation?.agents ?? []).includes(id)) current.protected.add(info.serviceName);
      pulse(byId(`${info.serviceName}-agent`));
    }
  }
  if (observation) {
    pulse(byId("coordinator"));
    const {reason, protected: count, pending, missed, micros, hops = []} = observation;
    byId("control-state").textContent = `${reason} · ${count} protected · ${pending} pending · ${missed} missed · ${(micros / 1000).toFixed(2)} ms to last report`;
    const name = (id) => {
      const short = id.slice(-8);
      return agents.has(id) ? `${agents.get(id)} [${short}]` : `agent [${short}]`;
    };
    const reported = new Set(observation.agents ?? []);
    list("hops", hops.map(({from, to, sent, missed}) => {
      const state = reported.has(to) ? "protection reported" : missed ? "timed out" : sent ? "queued to stream" : "waiting for stream";
      return `${name(from)} → coordinator → ${name(to)} · ${state}`;
    }).sort());
  }
  const count = trace?.spans.length ?? 0;
  if (count) {
    for (const id of ["collector", "jaeger"]) pulse(byId(id));
    byId("jaeger-link").href = jaeger;
    byId("jaeger-link").hidden = false;
    list("agents", exports.sort());
  }
  const complete = count >= current.expected;
  byId("export-state").textContent = `${count} of ${current.expected} spans visible in Jaeger`;
  byId("status").textContent = complete
    ? "Trace recovered. Jaeger confirms the Collector forwarded the spans."
    : current.requested
      ? "Recovery requested. Watching coordinator reports and Jaeger."
      : "Request completed locally. Recover it to export this trace.";
  if (complete) current.finishedAt ??= performance.now();
  invalidateGraph();
  return complete;
}

async function watch(current, version) {
  const deadline = performance.now() + 18000;
  while (selected === current && current.version === version) {
    try {
      const data = await api(current.target, `trace/${current.id}`);
      if (selected !== current || current.version !== version) return;
      if (render(current, data)) return;
    } catch (error) {
      if (selected === current && current.version === version) byId("status").textContent = error.message;
    }
    if (performance.now() > deadline) {
      if (selected === current && current.version === version && current.requested) {
        byId("status").textContent = "Waiting timed out before Jaeger showed the full trace.";
      }
      return;
    }
    await new Promise((resolve) => setTimeout(resolve, 300));
  }
}

function showTrace(current) {
  selected = current;
  byId("trace-id").textContent = current.id;
  topology.classList.toggle("anomaly", Boolean(labels[current.scenario]));
  for (const role of roles) {
    pulse(byId(role));
    pulse(byId(`${role}-agent`));
  }
  startWatch(current);
  drawRecent();
  invalidateGraph();
}

async function run(scenario) {
  clear("Running the demo request…");
  busy = true;
  refreshButtons();
  const target = byId("target").value;
  try {
    const {trace_id: id} = await api(target, `run/${scenario}`, "POST");
    const current = {
      id, target, scenario, version: 0, requested: scenario !== "normal",
      expected: scenario === "fanout" ? 9 : 5,
      startedAt: performance.now(), protected: new Set(), forwarded: new Set(),
    };
    if (labels[scenario]) {
      recent.unshift(current);
      if (recent.length > 5) recent.pop();
    }
    showTrace(current);
  } catch (error) {
    clear(error.message);
  } finally {
    busy = false;
    refreshButtons();
  }
}

function startWatch(current) {
  current.version += 1;
  void watch(current, current.version);
}

async function recover() {
  const current = selected;
  busy = true;
  refreshButtons();
  try {
    const {published} = await api(current.target, `trigger/${current.id}`, "POST");
    if (!published) throw new Error("The gateway could not publish this trigger.");
    current.requested = true;
    startWatch(current);
  } catch (error) {
    byId("status").textContent = error.message;
  } finally {
    busy = false;
    refreshButtons();
  }
}


function drawRecent() {
  byId("recent").replaceChildren(...recent.filter((trace) => trace.target === byId("target").value).map((trace) => {
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.textContent = `${labels[trace.scenario]} · ${trace.id.slice(0, 8)}`;
    if (trace === selected) button.setAttribute("aria-current", "true");
    button.addEventListener("click", () => {
      if (busy) return;
      setLive(false);
      clear("Loading the selected trace…");
      trace.startedAt = performance.now();
      showTrace(trace);
      refreshButtons();
    });
    item.append(button);
    return item;
  }));
}

async function tick(generation) {
  if (!live || generation !== liveGeneration) return;
  if (!busy && !document.hidden) {
    const now = performance.now();
    const waiting = selected?.requested && !selected.finishedAt && now - selected.startedAt < 10000;
    const holding = selected?.finishedAt && now - selected.finishedAt < 3000;
    if (!waiting && !holding) {
      const sequence = ["normal", "normal", "error", "normal", "slow"];
      await run(sequence[liveStep % sequence.length]);
      liveStep += 1;
    }
  }
  if (live && generation === liveGeneration) liveTimer = setTimeout(() => tick(generation), 1800);
}

function setLive(enabled) {
  live = enabled;
  const generation = ++liveGeneration;
  clearTimeout(liveTimer);
  byId("live").setAttribute("aria-pressed", String(live));
  byId("live").querySelector("b").textContent = live ? "Pause live traffic" : "Resume live traffic";
  if (live) liveTimer = setTimeout(() => tick(generation), 500);
}

function point(id, box) {
  const node = byId(id).querySelector("i").getBoundingClientRect();
  return {x: node.x + node.width / 2 - box.x, y: node.y + node.height / 2 - box.y, r: node.width / 2 + 5};
}

function arrowhead(x, y, angle) {
  context.beginPath();
  context.moveTo(x, y);
  context.lineTo(x - 7 * Math.cos(angle - 0.5), y - 7 * Math.sin(angle - 0.5));
  context.lineTo(x - 7 * Math.cos(angle + 0.5), y - 7 * Math.sin(angle + 0.5));
  context.fill();
}

function graphEdge(start, end, kind, active, progress, anomaly) {
  const dx = end.x - start.x;
  const dy = end.y - start.y;
  const angle = Math.atan2(dy, dx);
  const curve = kind === "control" ? 0.16 : kind === "otlp" && dy !== 0 ? -0.16 : 0;
  const ax = start.x + start.r * Math.cos(angle + curve);
  const ay = start.y + start.r * Math.sin(angle + curve);
  const ex = end.x - end.r * Math.cos(angle - curve);
  const ey = end.y - end.r * Math.sin(angle - curve);
  const bx = (ax + ex) / 2 - dy * curve;
  const by = (ay + ey) / 2 + dx * curve;
  const color = anomaly && active ? "#ff897f" : colors[kind];
  context.strokeStyle = color;
  context.fillStyle = color;
  context.globalAlpha = active ? 0.9 : 0.26;
  context.lineWidth = active ? 2 : 1;
  context.setLineDash(kind === "control" || kind === "memory" ? [4, 5] : []);
  context.beginPath();
  context.moveTo(ax, ay);
  context.quadraticCurveTo(bx, by, ex, ey);
  context.stroke();
  context.setLineDash([]);
  arrowhead(ex, ey, Math.atan2(ey - by, ex - bx));
  if (kind === "control") arrowhead(ax, ay, Math.atan2(ay - by, ax - bx));
  if (active && progress !== null) {
    const positions = kind === "control" ? [progress, 1 - progress] : [progress];
    for (const t of positions) {
      const inv = 1 - t;
      const x = inv * inv * ax + 2 * inv * t * bx + t * t * ex;
      const y = inv * inv * ay + 2 * inv * t * by + t * t * ey;
      context.beginPath();
      context.arc(x, y, anomaly ? 4 : 3, 0, Math.PI * 2);
      context.fill();
    }
  }
}

function invalidateGraph() {
  if (drawing) return;
  drawing = true;
  requestAnimationFrame(draw);
}

function draw(now) {
  const box = canvas.getBoundingClientRect();
  const ratio = devicePixelRatio || 1;
  const width = Math.round(box.width * ratio);
  const height = Math.round(box.height * ratio);
  if (canvas.width !== width || canvas.height !== height) {
    canvas.width = width;
    canvas.height = height;
  }
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  context.clearRect(0, 0, box.width, box.height);
  const anomaly = Boolean(labels[selected?.scenario]);
  const age = selected ? now - selected.startedAt : Infinity;
  const animate = !motion.matches && age < (anomaly ? 6500 : 2100);
  const points = new Map([...topology.querySelectorAll(".vertex")].map(({id}) => [id, point(id, box)]));
  for (const [i, [from, to, kind]] of links.entries()) {
    const role = from.replace(/-agent$/, "");
    const active = Boolean(selected) && (
      kind === "rpc" || kind === "memory"
      || kind === "control" && selected.protected.has(role)
      || kind === "otlp" && (from === "collector" ? selected.forwarded.size : selected.forwarded.has(role))
    );
    const progress = animate ? ((Math.max(0, age) / 900) + i * 0.12) % 1 : null;
    graphEdge(points.get(from), points.get(to), kind, active, progress, anomaly);
  }
  drawing = animate;
  if (drawing) requestAnimationFrame(draw);
}

for (const scenario of scenarios) byId(scenario).addEventListener("click", () => {
  setLive(false);
  void run(scenario);
});
byId("recover").addEventListener("click", () => {
  setLive(false);
  void recover();
});
byId("target").addEventListener("change", () => {
  clear("Run a request in the selected deployment.");
  drawRecent();
  if (live) {
    liveStep = 0;
    setLive(true);
  }
});
byId("live").addEventListener("click", () => setLive(!live));
new ResizeObserver(invalidateGraph).observe(topology);
setLive(true);
