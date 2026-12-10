// Side panel: the only place the user approves anything. All host/page text is rendered with textContent.
import { startDecision, originOf } from "./lib/run_state.js";

const SOMETHING_ELSE = "Something else";
const RECONNECTING = "The extension is reconnecting — try Start again in a moment.";
const STOPPING = "Stopping — finishing the current step…";

// ---- pure helpers (tested in Node) -----------------------------------------

export function formatCost(run, total, limit) {
  const d = (n) => Number(n).toFixed(2);
  const hasLimit = limit !== undefined && limit !== null && Number.isFinite(Number(limit));
  return `$${d(run)} this run · $${d(total)}` + (hasLimit ? `/$${d(limit)}` : "");
}

export function askChoices(options) {
  return [...(Array.isArray(options) ? options : []), SOMETHING_ELSE];
}

export const deniedMessage = (origin) => `Webpage Agent can't run on ${origin} without your permission.`;

const requestOrigin = async (chrome, origin) => {
  try { return (await chrome.permissions.request({ origins: [origin + "/*"] })) === true; } catch { return false; }
};

// Must be called straight from the click handler: permissions.request is the first thing it does.
export function startFlow({ chrome, tab, goal, post, say }) {
  const decision = startDecision(tab && tab.url);
  if (!decision.ok) { say(decision.message); return Promise.resolve(false); }
  if (!String(goal || "").trim()) { say("Type what you want the agent to do first."); return Promise.resolve(false); }
  const origin = originOf(tab.url);
  return requestOrigin(chrome, origin).then((granted) => {
    if (!granted) { say(deniedMessage(origin)); return false; }
    return post({ type: "start", goal: String(goal).trim(), tabId: tab.id, url: tab.url }) !== false;
  });
}

// Guards against double submits: busy is set synchronously, and released only if the start did not happen.
// With no connection to the worker nothing starts (checked again after Chrome's permission prompt).
export function createStarter({ chrome, getTab, getGoal, post, say, onBusy, isConnected = () => true }) {
  let starting = false;
  const postIfConnected = (m) => {
    if (!isConnected()) { say(RECONNECTING); return false; }
    post(m);
    return true;
  };
  return function start() {
    if (starting) return Promise.resolve(false);
    if (!isConnected()) { say(RECONNECTING); return Promise.resolve(false); }
    starting = true;
    onBusy(true);
    const release = () => { starting = false; onBusy(false); };
    return startFlow({ chrome, tab: getTab(), goal: getGoal(), post: postIfConnected, say }).then(
      (ok) => { if (ok) starting = false; else release(); return ok; },
      () => { release(); say("Could not start the agent."); return false; },
    );
  };
}

export function stopRun({ post, clearPrompt, say }) {
  clearPrompt();
  say(STOPPING);
  post({ type: "stop" });
}

export function permissionFlow({ chrome, origin, post }) {
  return requestOrigin(chrome, origin).then((granted) => {
    post({ type: "permission_result", origin, granted });
    return granted;
  });
}

// ---- DOM wiring ------------------------------------------------------------

function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined) e.textContent = text;
  if (cls) e.className = cls;
  return e;
}

function init() {
  const $ = (id) => document.getElementById(id);
  const goal = $("goal"), startBtn = $("start"), stopBtn = $("stop"), notice = $("notice");
  const promptBox = $("prompt"), log = $("log"), cost = $("cost"), summary = $("summary");
  let port = null;
  let active = false;
  let stopping = false;
  let tab = null;
  let lastLimit;

  const post = (m) => { try { port?.postMessage(m); } catch { /* port closed */ } };
  const say = (t) => { notice.textContent = t; };

  function setActive(on) {
    active = on;
    if (!on) stopping = false;
    startBtn.disabled = on;
    goal.disabled = on;
    stopBtn.disabled = !on || stopping;
    stopBtn.textContent = stopping ? "Stopping…" : "Stop";
  }

  const addLog = (t, cls) => {
    log.appendChild(el("li", t, cls));
    log.lastElementChild.scrollIntoView?.({ block: "end" });
  };
  let pending = null; // the prompt on show: {origin, controls}; origin only for a permission prompt
  const clearPrompt = () => {
    pending?.controls.forEach((c) => { c.disabled = true; });
    pending = null;
    promptBox.replaceChildren();
  };

  // Shows one pending block; after any answer its controls are disabled so a double click sends one answer.
  // The answer is kept in the log, so the run's record shows what the user decided after the prompt is gone.
  function showPrompt(text, build, origin) {
    clearPrompt();
    promptBox.appendChild(el("p", text));
    const controls = [];
    const mine = { origin, controls };
    pending = mine;
    const record = (choice) => addLog(`${text} ${choice}`, "answer");
    // Locks the prompt on its first answer; false for any later one. Logs `choice` when given.
    const answered = (choice) => {
      if (controls.some((c) => c.disabled)) return false;
      controls.forEach((c) => { c.disabled = true; });
      if (choice) record(choice);
      return true;
    };
    const send = (msg, choice) => { if (answered(choice)) post(msg); };
    build(promptBox, controls, { send, answered, record, current: () => pending === mine });
  }
  const button = (label, controls, onClick) => {
    const b = el("button", label);
    b.type = "button";
    b.addEventListener("click", onClick);
    controls.push(b);
    return b;
  };

  function showAsk(m) {
    showPrompt(m.question, (box, controls, { send }) => {
      const row = el("div", undefined, "buttons");
      const text = el("input");
      text.type = "text";
      text.placeholder = "Type your answer and press Enter";
      text.hidden = true;
      controls.push(text);
      for (const label of askChoices(m.options)) {
        if (label === SOMETHING_ELSE) {
          row.appendChild(button(label, controls, () => { text.hidden = false; text.focus(); }));
        } else {
          row.appendChild(button(label, controls, () => send({ type: "answer", id: m.id, text: label }, `You answered "${label}".`)));
        }
      }
      text.addEventListener("keydown", (e) => {
        const typed = text.value.trim();
        if (e.key === "Enter" && typed) send({ type: "answer", id: m.id, text: typed }, `You answered "${typed}".`);
      });
      box.append(row, text);
    });
  }

  function showConfirm(m) {
    showPrompt(m.message, (box, controls, { send }) => {
      const row = el("div", undefined, "buttons");
      row.append(
        button("Allow", controls, () => send({ type: "confirm_result", id: m.id, allowed: true }, "You chose Allow.")),
        button("Deny", controls, () => send({ type: "confirm_result", id: m.id, allowed: false }, "You chose Deny.")),
      );
      box.appendChild(row);
    });
  }

  function showWait(m) {
    showPrompt(m.instructions, (box, controls, { send }) => {
      const row = el("div", undefined, "buttons");
      row.appendChild(button("I'm done", controls, () => send({ type: "user_done", id: m.id }, 'You clicked "I\'m done".')));
      box.appendChild(row);
    });
  }

  function showPermission(m) {
    showPrompt(`The agent wants to continue on ${m.origin} — Allow?`, (box, controls, { answered, record, current }) => {
      const row = el("div", undefined, "buttons");
      const decide = (allow) => {
        if (!answered(allow ? null : "You chose Deny.")) return;
        if (!allow) return post({ type: "permission_result", origin: m.origin, granted: false });
        // permissions.request runs inside this click handler, so the user gesture is intact. The log says
        // what came of it: Chrome's own dialog can still be declined, or the agent may have stopped waiting.
        permissionFlow({ chrome, origin: m.origin, post }).then((granted) => record(
          !current() ? "You chose Allow, but the agent had already stopped waiting."
            : granted ? "You chose Allow." : "Not allowed: Chrome's permission was declined."));
      };
      row.append(button("Allow", controls, () => decide(true)), button("Deny", controls, () => decide(false)));
      box.appendChild(row);
    }, m.origin);
  }

  function onMessage(m) {
    switch (m && m.type) {
      case "narrate": addLog(m.text); break;
      case "ask": showAsk(m); break;
      case "confirm": showConfirm(m); break;
      case "wait_for_user": showWait(m); break;
      case "permission": showPermission(m); break;
      case "permission_cancel": // the worker stopped waiting: this prompt can no longer be answered
        if (pending && pending.origin !== undefined && pending.origin === m.origin) clearPrompt();
        break;
      case "status":
        if (m.limit_usd !== undefined && m.limit_usd !== null) lastLimit = m.limit_usd;
        cost.textContent = formatCost(m.cost_usd, m.total_usd, lastLimit);
        break;
      case "error": say(String(m.message)); break;
      case "finished":
        clearPrompt();
        if (notice.textContent === STOPPING) say("");
        if (m.cost_usd !== undefined && m.total_usd !== undefined) {
          cost.textContent = formatCost(m.cost_usd, m.total_usd, lastLimit);
        }
        summary.textContent = m.summary ? String(m.summary) : "Finished: " + m.status;
        setActive(false);
        break;
      default: break;
    }
  }

  function connect() {
    port = chrome.runtime.connect({ name: "panel" });
    port.onMessage.addListener(onMessage);
    port.onDisconnect.addListener(() => {
      port = null;
      if (active) { clearPrompt(); say("Lost contact with the extension. The run was stopped."); setActive(false); }
      setTimeout(connect, 500);
    });
  }

  async function refreshTab() {
    try { [tab] = await chrome.tabs.query({ active: true, currentWindow: true }); } catch { /* keep the old one */ }
  }

  const starter = createStarter({
    chrome, getTab: () => tab, getGoal: () => goal.value, say,
    onBusy: (b) => { startBtn.disabled = b; },
    post: (m) => { log.replaceChildren(); setActive(true); post(m); },
    isConnected: () => port !== null,
  });
  startBtn.addEventListener("click", () => {
    say(""); summary.textContent = ""; cost.textContent = "";
    // No await before this call: the permission prompt needs the click's user gesture.
    starter();
  });
  stopBtn.addEventListener("click", () => { stopping = true; setActive(true); stopRun({ post, clearPrompt, say }); });

  chrome.tabs.onActivated.addListener(refreshTab);
  chrome.tabs.onUpdated.addListener((id, info) => { if (!tab || id === tab.id || info.url) refreshTab(); });
  refreshTab();
  connect();
}

if (typeof document !== "undefined" && typeof chrome !== "undefined" && chrome.runtime?.connect) init();
