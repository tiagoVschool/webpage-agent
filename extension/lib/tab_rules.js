// Pure tab-following rules. No chrome.* or DOM access.

export function shouldAdoptTab({ acting, openerTabId, agentTabId }) {
  return acting === true && openerTabId === agentTabId;
}

export function goBackTarget({ canGoBack, openerTabId, openerExists }) {
  if (canGoBack) return "history";
  if (openerTabId !== undefined && openerExists) return "opener";
  return "stay";
}

// quietMs is raised for a hidden tab, whose timers Chrome slows down.
export function settleDone({ status, msSinceLastEvent, quietMs = 300 }) {
  return status === "complete" && msSinceLastEvent >= quietMs;
}
