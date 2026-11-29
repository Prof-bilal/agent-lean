import { DEFAULTS, pick } from './logic.js';

const ALARM = 'check';

async function check(manual) {
  const settings = await chrome.storage.local.get(DEFAULTS);
  const { seen = {} } = await chrome.storage.session.get('seen');
  const tabs = await chrome.tabs.query({});
  const now = Date.now();
  // Chrome's lastAccessed marks when a tab became active, so note the active ones on every check;
  // otherwise a tab you read for an hour would look idle the moment you leave it.
  const kept = {};
  for (const tab of tabs) {
    if (tab.active) kept[tab.id] = now;
    else if (seen[tab.id]) kept[tab.id] = seen[tab.id];
  }
  await chrome.storage.session.set({ seen: kept });
  if (settings.paused && !manual) return 0;
  const ids = pick(tabs, kept, settings, await chrome.system.memory.getInfo(), now, manual);
  let count = 0;
  for (const id of ids) {
    try {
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

chrome.alarms.get(ALARM).then((alarm) => alarm || chrome.alarms.create(ALARM, { periodInMinutes: 1 }));
chrome.alarms.onAlarm.addListener(() => run());
chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (message !== 'sleepOthers') return false;
  run(true).then((count) => reply({ count }), (error) => reply({ error: error.message }));
  return true; // reply comes later
});
globalThis.run = run; // for the browser test and benchmark
