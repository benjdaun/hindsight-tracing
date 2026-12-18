"use strict";

const byId = (id) => document.getElementById(id);
const roles = ["gateway", "orders", "inventory"];
const scenarios = ["normal", "error", "slow", "fanout"];
const buttons = [...scenarios, "recover"].map(byId);
let selected = null;
let busy = false;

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
    if (roles.includes(info.serviceName)) pulse(byId(`${info.serviceName}-agent`));
  }
  if (observation) {
    pulse(byId("coordinator"));
    pulse(byId("control-branch"));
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
    for (const id of ["collector", "jaeger", "export-branch"]) pulse(byId(id));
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

async function run(scenario) {
  clear("Running the demo request…");
  busy = true;
  refreshButtons();
  const target = byId("target").value;
  try {
    const {trace_id: id} = await api(target, `run/${scenario}`, "POST");
    const current = {id, target, scenario, version: 0, requested: scenario !== "normal", expected: scenario === "fanout" ? 9 : 5};
    selected = current;
    byId("trace-id").textContent = id;
    for (const role of roles) pulse(byId(role));
    pulse(byId("gateway").parentElement);
    pulse(document.querySelector(".vertical"));
    startWatch(current);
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

for (const scenario of scenarios) byId(scenario).addEventListener("click", () => run(scenario));
byId("recover").addEventListener("click", recover);
byId("target").addEventListener("change", () => clear("Run a request in the selected deployment."));
