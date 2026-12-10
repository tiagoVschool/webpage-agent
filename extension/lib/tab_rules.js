// Pure tab-following rules. No chrome.* or DOM access.

export function shouldAdoptTab({ acting, openerTabId, agentTabId }) {
  return acting === true && openerTabId === agentTabId;
}

export function goBackTarget({ canGoBack, openerTabId, openerExists }) {
  if (canGoBack) return "history";
  if (openerTabId !== undefined && openerExists) return "opener";
  return "stay";
}

// quietMs is raised for a hidden tab, whose timers Chrome slows down. pending: a navigation has started but
// not committed (the tab still shows the old page), so the page that matters hasn't even begun to load.
export function settleDone({ status, msSinceLastEvent, quietMs = 300, pending = false }) {
  return !pending && status === "complete" && msSinceLastEvent >= quietMs;
}
