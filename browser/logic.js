// Which tabs to put to sleep. No browser calls here, so it can be tested with node.
export const DEFAULTS = {
  paused: false,
  requireProtection: false,
  idleMinutes: 30,
  lowMemoryPercent: 15, // below this share of free memory, tabs sleep sooner
  lowMemoryIdleMinutes: 5,
  neverSites: [],
};
export const LOW_MEMORY_BATCH = 3; // a few per check, so memory is measured again before taking more

const bare = (host) => host.replace(/\.$/, '');

/** Host names from what the user typed, e.g. "https://Mail.example.com/inbox, github.com". */
export function hosts(text) {
  const found = text.split(/[\s,]+/).filter(Boolean).map((word) => {
    try {
      // Chromium encodes the "*" of "*.example.com" as %2A.
      const host = bare(new URL(word.includes('://') ? word : `https://${word}`).hostname)
        .replace(/^(\*|%2a)\./i, '').replace(/^www\./, '');
      return host.includes('.') || host === 'localhost' || host.startsWith('[') ? host : '';
    } catch {
      return '';
    }
  });
  return [...new Set(found.filter(Boolean))];
}

/** True if the address belongs to one of the sites or their subdomains. */
export function listed(url, sites) {
  let host;
  try {
    host = bare(new URL(url).hostname);
  } catch {
    return false;
  }
  return sites.some((site) => host === site || host.endsWith(`.${site}`));
}

export function sleepable(tab, sites) {
  if (tab.active || tab.discarded || tab.audible || tab.pinned || tab.autoDiscardable === false) return false;
  if (!sites.length) return true;
  // With site rules but no readable address (permission removed), keep the tab.
  const urls = [tab.url, tab.pendingUrl].filter(Boolean);
  return urls.length > 0 && !urls.some((url) => listed(url, sites));
}

/**
 * Ids of the tabs to discard now.
 * seen: {tabId: time it was last the active tab of its window}. memory: chrome.system.memory.getInfo().
 * manual: the user asked to sleep every other tab, however recently it was used.
 */
export function pick(tabs, seen, settings, memory, now, manual = false) {
  const candidates = tabs.filter((tab) => sleepable(tab, settings.neverSites));
  if (manual) return candidates.map((tab) => tab.id);
  const idle = candidates
    .map((tab) => ({ id: tab.id, used: Math.max(tab.lastAccessed || 0, seen[tab.id] || 0) }))
    .filter((tab) => tab.used > 0) // unknown age: wait until it has been seen
    .map((tab) => ({ id: tab.id, minutes: (now - tab.used) / 60000 }))
    .sort((a, b) => b.minutes - a.minutes);
  const due = idle.filter((tab) => tab.minutes >= settings.idleMinutes);
  const low = (memory.availableCapacity / memory.capacity) * 100 < settings.lowMemoryPercent;
  const early = low
    ? idle.filter((tab) => tab.minutes < settings.idleMinutes && tab.minutes >= settings.lowMemoryIdleMinutes)
      .slice(0, LOW_MEMORY_BATCH)
    : [];
  return [...due, ...early].map((tab) => tab.id);
}
