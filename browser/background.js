import { busy } from './busy.js';
import { DEFAULTS, pick, sleepable } from './logic.js';

const ALARM = 'check';
const GAP_MS = 5 * 60000;
const SITE_ACCESS = { origins: ['<all_urls>'] };
const PAGE_TIMEOUT_MS = 3000;

// guard.js is in pages exactly while site access is granted.
async function syncGuard() {
  const allowed = await chrome.permissions.contains(SITE_ACCESS);
  const registered = (await chrome.scripting.getRegisteredContentScripts({ ids: ['guard'] })).length > 0;
  if (allowed && !registered) {
    await chrome.scripting.registerContentScripts([{
      id: 'guard', js: ['guard.js'], matches: SITE_ACCESS.origins, allFrames: true, runAt: 'document_start', world: 'MAIN',
    }]);
  } else if (!allowed && registered) {
    await chrome.scripting.unregisterContentScripts({ ids: ['guard'] });
  }
}

/** True if the tab has work to lose, or cannot be asked (error, frozen, not scriptable). */
async function hasWork(tabId) {
  let timer;
  try {
    const frames = await Promise.race([
      chrome.scripting.executeScript({
        target: { tabId, allFrames: true }, world: 'MAIN', injectImmediately: true, func: busy,
      }),
      new Promise((_, reject) => { timer = setTimeout(reject, PAGE_TIMEOUT_MS, new Error('no answer')); }),
    ]);
    // The page itself must say no. A subframe that cannot run scripts (sandboxed) gives no result.
    const page = frames.find((frame) => frame.frameId === 0);
    return page?.result !== false || frames.some((frame) => frame.result === true);
  } catch {
    return true;
  } finally {
    clearTimeout(timer);
  }
}

async function check(manual) {
  const settings = await chrome.storage.local.get(DEFAULTS);
  const { seen = {}, lastCheck = 0 } = await chrome.storage.session.get(['seen', 'lastCheck']);
  const tabs = await chrome.tabs.query({});
  const now = Date.now();
  // Chrome's lastAccessed marks when a tab became active, so note the active ones on every check;
  // otherwise a tab you read for an hour would look idle the moment you leave it.
  // After a restart, reload or suspend the ages mean nothing, so every tab starts over.
  const stale = now - lastCheck > GAP_MS;
  const kept = {};
  for (const tab of tabs) {
    if (stale || tab.active || tab.audible) kept[tab.id] = now;
    else if (seen[tab.id]) kept[tab.id] = seen[tab.id];
  }
  await chrome.storage.session.set({ seen: kept, lastCheck: now });
  if (settings.paused && !manual) return 0;
  const ids = pick(tabs, kept, settings, await chrome.system.memory.getInfo(), now, manual);
  const guarded = await chrome.permissions.contains(SITE_ACCESS);
  if (settings.requireProtection && !guarded) return 0;
  let count = 0;
  for (const id of ids) {
    try {
      if (guarded && await hasWork(id)) {
        kept[id] = now; // counts as use, so it does not take a low-memory slot on the next check
        await chrome.storage.session.set({ seen: kept });
        continue;
      }
      // Look again: the tab may have started playing or been pinned since the list was read.
      if (!sleepable(await chrome.tabs.get(id), settings.neverSites)) continue;
      if (await chrome.tabs.discard(id)) count += 1;
    } catch (error) {
      console.warn(`could not discard tab ${id}: ${error.message}`); // closed or activated meanwhile
    }
  }
  return count;
}

// One check at a time: the alarm and the popup button can arrive together.
let queue = Promise.resolve();
function run(manual = false) {
  const result = queue.then(() => check(manual));
  queue = result.catch((error) => console.error(error));
  return result;
}

async function publishStats() {
  if (!await chrome.permissions.contains({ permissions: ['nativeMessaging'] })) return false;
  const tabs = await chrome.tabs.query({});
  const reply = await chrome.runtime.sendNativeMessage('com.agentlean.browser_stats', {
    total: tabs.length, asleep: tabs.filter((tab) => tab.discarded).length,
  });
  return reply?.ok === true;
}

const publishQuietly = () => publishStats().catch(() => {});
chrome.alarms.get(ALARM).then((alarm) => alarm || chrome.alarms.create(ALARM, { periodInMinutes: 1 }));
chrome.alarms.onAlarm.addListener(() => run().then(publishQuietly, () => {}));
chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (message === 'publishStats') {
    publishStats().then((ok) => reply({ ok }), () => reply({ ok: false }));
    return true;
  }
  if (message !== 'sleepOthers') return false;
  run(true).then((count) => {
    reply({ count });
    return publishQuietly();
  }, (error) => reply({ error: error.message }));
  return true; // reply comes later
});
const guard = () => syncGuard().catch((error) => console.error(error));
chrome.permissions.onAdded.addListener(guard);
chrome.permissions.onRemoved.addListener(guard);
guard();
globalThis.run = run; // for the browser test and benchmark
