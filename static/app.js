"use strict";
/* Multi-agent project UI: talks to server.py (/api/health, /api/run).
   If the backend is unreachable (e.g. file://), falls back to a simulated
   demo trace so the UI still demonstrates agent-to-agent communication. */

const FALLBACK_AGENTS = [
  {name:"coordinator", role:"Orchestration", emoji:"🎛️", color:"#f59e0b", desc:"Delegates tasks, collects replies, drives pipelines & negotiation."},
  {name:"researcher",  role:"Research",      emoji:"🔎", color:"#38bdf8", desc:"Turns a task into a brief: keywords + key points."},
  {name:"coder",       role:"Coding",        emoji:"💻", color:"#a78bfa", desc:"Writes code; revises it when the reviewer requests changes."},
  {name:"reviewer",    role:"Review",        emoji:"🧐", color:"#fb7185", desc:"Checks drafts: PASS or NEEDS_CHANGES with concrete issues."},
  {name:"writer",      role:"Writing",       emoji:"✍️", color:"#34d399", desc:"Formats the approved draft into the final deliverable."},
];
const POS = {coordinator:[410,72], researcher:[130,215], coder:[330,265], reviewer:[520,265], writer:[700,215]};

let agents = FALLBACK_AGENTS.slice();
let backendOnline = false;
let allMessages = [];           // every replayed message, for filtering
let currentResults = {};
let counts = {};                // name -> {sent, received}
let replayTimer = null;

const $ = id => document.getElementById(id);
const cap = s => s ? s[0].toUpperCase() + s.slice(1) : s;
const agentByName = n => agents.find(a => a.name === n) || {name:n, color:"#888", emoji:"🤖", role:n};
const sleep = ms => new Promise(r => setTimeout(r, ms));

/* ---------- agent cards + graph ---------- */
function renderAgents(){
  $("agentList").innerHTML = agents.map(a => `
    <article class="agent-card" id="card-${a.name}" style="--c:${a.color}">
      <div class="agent-top">
        <span class="agent-name">${a.emoji} ${a.name}</span>
        <span class="agent-status" id="status-${a.name}">idle</span>
      </div>
      <div class="agent-role">${a.role}</div>
      <p class="agent-desc">${a.desc || ""}</p>
      <div class="agent-counts" id="counts-${a.name}">↓ 0 received · ↑ 0 sent</div>
    </article>`).join("");
  const fa = $("filterAgent");
  fa.innerHTML = '<option value="">All agents</option>' +
    agents.map(a => `<option value="${a.name}">${cap(a.name)}</option>`).join("");
}

function renderGraph(){
  const names = agents.map(a => a.name);
  let edges = "";
  for (const a of names) for (const b of names){
    if (a >= b) continue;
    const [x1,y1] = POS[a] || [0,0], [x2,y2] = POS[b] || [0,0];
    edges += `<line class="edge" id="edge-${a}-${b}" x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}"/>`;
  }
  const nodes = agents.map(a => {
    const [x,y] = POS[a.name] || [410,170];
    return `<g class="node" id="node-${a.name}" style="color:${a.color}">
      <circle cx="${x}" cy="${y}" r="34" stroke="${a.color}"/>
      <text x="${x}" y="${y-2}" text-anchor="middle">${a.emoji}</text>
      <text class="sub" x="${x}" y="${y+16}" text-anchor="middle">${a.name}</text>
      <text class="sub" x="${x}" y="${y+52}" text-anchor="middle">${a.role}</text></g>`;
  }).join("");
  $("graph").innerHTML = edges + nodes;
}

function setStatus(name, state){
  const card = $("card-"+name), badge = $("status-"+name), node = $("node-"+name);
  if (card) card.classList.toggle("working", state==="working");
  if (card) card.classList.toggle("done", state==="done");
  if (badge){ badge.textContent = state; badge.className = "agent-status" + (state!=="idle" ? " "+state : ""); }
  if (node) node.classList.toggle("working", state==="working");
}
function bump(name, kind){
  if (!counts[name]) counts[name] = {sent:0, received:0};
  counts[name][kind]++;
  const el = $("counts-"+name);
  if (el) el.textContent = `↓ ${counts[name].received} received · ↑ ${counts[name].sent} sent`;
}
function flashEdge(from, to, broadcast){
  document.querySelectorAll(".edge.active").forEach(e => e.classList.remove("active"));
  const id = from < to ? `edge-${from}-${to}` : `edge-${to}-${from}`;
  const e = document.getElementById(id);
  if (e){ e.classList.add("active"); if (broadcast) e.classList.add("bcast"); }
}

/* ---------- timeline ---------- */
function renderTimeline(){
  const fa = $("filterAgent").value, ft = $("filterType").value;
  const shown = allMessages.filter(m =>
    (!fa || m.sender===fa || m.receiver===fa) && (!ft || m.type===ft));
  $("timeline").innerHTML = shown.length ? shown.map(m => {
    const s = agentByName(m.sender), r = m.receiver==="*" ? "everyone" : cap(m.receiver);
    const time = m.timestamp ? new Date(m.timestamp*1000).toLocaleTimeString() : "";
    return `<li class="msg">
      <div class="msg-head">
        <span style="color:${s.color}">${s.emoji}</span>
        <span class="badge-sender" style="color:${s.color}">${m.sender}</span><span>→</span><span>${r}</span>
        <span class="badge-type ${m.type||""}">${m.type||"TASK"}</span><time>${time}</time>
      </div>
      <div class="msg-body">${escapeHtml(m.content||"")}</div></li>`;
  }).join("") : `<li class="empty">No messages match this filter.</li>`;
  $("timeline").scrollTop = $("timeline").scrollHeight;
}
function escapeHtml(s){
  return String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

/* ---------- output tabs ---------- */
document.querySelectorAll(".tab").forEach(tab => {
  tab.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach(t => t.classList.remove("active"));
    tab.classList.add("active");
    showStage(tab.dataset.stage);
  });
});
function showStage(stage){
  let text;
  if (stage === "final") text = currentResults.writer || currentResults.coder || Object.values(currentResults).pop();
  else text = currentResults[stage];
  $("outputView").textContent = text || `No ${stage} output yet — run a task first.`;
}
function updateStats(durationMs){
  $("statMessages").textContent = allMessages.length;
  $("statAgentsTalked").textContent = new Set(allMessages.flatMap(m => [m.sender, m.receiver])).size;
  $("statDuration").textContent = durationMs != null ? durationMs + " ms" : "—";
}

/* ---------- replay a message trace with animation ---------- */
async function replay(messages){
  if (replayTimer) clearTimeout(replayTimer);
  agents.forEach(a => setStatus(a.name, "idle"));
  for (const m of messages){
    setStatus(m.sender, "working");
    if (m.receiver !== "*") setStatus(m.receiver, "working");
    flashEdge(m.sender, m.receiver === "*" ? "coordinator" : m.receiver, m.receiver === "*");
    bump(m.sender, "sent");
    if (m.receiver === "*") agents.forEach(a => { if (a.name !== m.sender) bump(a.name, "received"); });
    else bump(m.receiver, "received");
    allMessages.push(m);
    renderTimeline(); updateStats(null);
    await sleep(420);
    setStatus(m.sender, "idle");
    if (m.receiver !== "*") setStatus(m.receiver, "idle");
  }
  agents.forEach(a => setStatus(a.name, "done"));
}

/* ---------- simulated demo trace (backend offline) ---------- */
function demoTrace(task){
  const t = (task || "your task").trim();
  const now = Date.now()/1000;
  const M = (sender, receiver, type, content) => ({sender, receiver, type, content, timestamp: now});
  const coder = `"""Generated for: ${t.slice(0,120)}"""\n\ndef solution() -> str:\n    # TODO: implement\n    raise NotImplementedError\n`;
  const brief = `Research brief for: ${t}\nKey points:\n- ${t}`;
  return {
    results: {
      researcher: brief,
      coder: coder.replaceAll("TODO: implement\n    raise NotImplementedError", "return 'done'"),
      writer: `# ${t.slice(0,100)}\n\n${brief}\n\n(Code revised after reviewer feedback.)\n\n---\nProduced via researcher -> coder -> reviewer -> writer pipeline.`,
    },
    messages: [
      M("coordinator","*","ANNOUNCE",`New task: ${t.slice(0,120)}`),
      M("coordinator","researcher","TASK",t),
      M("researcher","coordinator","RESULT",brief),
      M("coordinator","coder","TASK",brief),
      M("coder","coordinator","RESULT",coder),
      M("coordinator","reviewer","TASK",coder),
      M("reviewer","coordinator","RESULT","NEEDS_CHANGES\n- contains TODO placeholder(s)\n- raises NotImplementedError (unimplemented)"),
      M("coordinator","coder","TASK",coder + "\n\nFeedback: NEEDS_CHANGES"),
      M("coder","coordinator","RESULT",coder.replace("TODO: implement\n    raise NotImplementedError","return 'done'")),
      M("coordinator","writer","TASK",coder),
      M("writer","coordinator","RESULT",`# ${t.slice(0,100)}\n\nDone.`),
      M("coordinator","*","ANNOUNCE","Task complete."),
    ],
    duration_ms: 0,
  };
}

/* ---------- run ---------- */
async function runTask(){
  const task = $("taskInput").value.trim();
  const err = $("errorBox"); err.hidden = true;
  if (!task){ err.textContent = "Please enter a task first."; err.hidden = false; return; }
  const btn = $("runBtn"); btn.disabled = true; btn.textContent = "⏳ Agents running…";
  $("runMeta").textContent = !backendOnline
    ? "backend offline — showing simulated demo trace"
    : ($("useLlm").checked ? "LLM agents are working — Parallel+LLM can take 1–2 minutes, please wait…" : "");
  try {
    let data;
    if (backendOnline){
      const resp = await fetch("/api/run", {
        method:"POST", headers:{"Content-Type":"application/json"},
        body: JSON.stringify({
          task, mode: $("modeSelect").value,
          rounds: parseInt($("roundsSelect").value, 10),
          provider: $("providerSelect").value || undefined,
          use_llm: $("useLlm").checked,
        }),
      });
      data = await resp.json();
      if (!resp.ok) throw new Error(data.error || ("HTTP " + resp.status));
    } else {
      data = demoTrace(task);
      await sleep(300);
    }
    currentResults = data.results || {};
    allMessages = []; counts = {};
    renderAgents();
    await replay(data.messages || []);
    updateStats(data.duration_ms);
    showStage("final");
    document.querySelectorAll(".tab").forEach(t => t.classList.toggle("active", t.dataset.stage==="final"));
    $("runMeta").textContent = `${data.messages.length} messages · ${data.llm ? "LLM" : "offline rules"} · ${data.duration_ms ?? 0} ms`;
  } catch (e){
    err.textContent = "Error: " + e.message + (backendOnline ? "" : " (is server.py running?)");
    err.hidden = false;
  } finally {
    btn.disabled = false; btn.textContent = "▶ Run agents";
  }
}

/* ---------- health check ---------- */
async function checkHealth(){
  try {
    const resp = await fetch("/api/health", {cache:"no-store"});
    if (!resp.ok) throw new Error("bad status");
    const h = await resp.json();
    backendOnline = true;
    if (Array.isArray(h.agents) && h.agents.length) agents = h.agents;
    $("backendStatus").className = "pill pill-ok";
    $("backendStatus").textContent = "● backend online";
    if (h.mode === "llm") {
      const who = h.llm_provider ? `${h.llm_provider}${h.llm_model ? " / " + h.llm_model : ""}` : "key found";
      $("modeBadge").textContent = "mode: LLM (" + who + ")";
      $("modeBadge").title = "API key detected on the server (.env) — agents will use the LLM";
    } else {
      $("modeBadge").textContent = "mode: offline rules — add GEMINI_API_KEY to .env";
      $("modeBadge").title = "No API key found by the server. Restart the server after editing .env, then hard-refresh (Ctrl+F5).";
    }
  } catch {
    backendOnline = false;
    $("backendStatus").className = "pill pill-bad";
    $("backendStatus").textContent = "● backend offline (demo mode)";
    $("modeBadge").textContent = "mode: simulated demo — run: python server.py";
  }
  renderAgents(); renderGraph();
}

/* ---------- wiring ---------- */
$("runBtn").addEventListener("click", runTask);
$("demoBtn").addEventListener("click", () => {
  $("taskInput").value = "Build a small todo app with add, complete and delete features";
  $("taskInput").focus();
});
$("clearBtn").addEventListener("click", () => {
  allMessages = []; currentResults = {}; counts = {};
  agents.forEach(a => setStatus(a.name, "idle"));
  renderAgents(); renderTimeline(); showStage("final"); updateStats(null);
  $("outputView").textContent = "Cleared. Run a task to see agents communicate.";
  $("runMeta").textContent = "";
});
$("filterAgent").addEventListener("change", renderTimeline);
$("filterType").addEventListener("change", renderTimeline);
$("taskInput").addEventListener("keydown", e => { if (e.key==="Enter" && (e.ctrlKey || e.metaKey)) runTask(); });

renderAgents(); renderGraph(); renderTimeline();
checkHealth();
// Re-check periodically so adding/editing a key in .env shows up without a
// manual refresh (server re-reads .env on every health call).
setInterval(checkHealth, 15000);
