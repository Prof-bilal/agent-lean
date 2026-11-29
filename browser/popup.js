import { DEFAULTS, hosts } from './logic.js';

const el = (id) => document.getElementById(id);
const say = (text) => { el('message').textContent = text; };

async function showCount() {
  const tabs = await chrome.tabs.query({});
  const asleep = tabs.filter((tab) => tab.discarded).length;
  el('count').textContent = `${asleep} of ${tabs.length} tabs are asleep.`;
}

const settings = await chrome.storage.local.get(DEFAULTS);
el('paused').checked = settings.paused;
el('idle').value = settings.idleMinutes;
el('sites').value = settings.neverSites.join(', ');
await showCount();

el('paused').addEventListener('change', () => chrome.storage.local.set({ paused: el('paused').checked }));

el('sleep').addEventListener('click', async () => {
  const reply = await chrome.runtime.sendMessage('sleepOthers');
  say(reply.error ? `Failed: ${reply.error}` : `Put ${reply.count} tabs to sleep.`);
  await showCount();
});

el('save').addEventListener('click', async () => {
  const idleMinutes = Number(el('idle').value);
  if (!Number.isInteger(idleMinutes) || idleMinutes < 1 || idleMinutes > 1440) {
    return say('Minutes must be a whole number from 1 to 1440.');
  }
  const neverSites = hosts(el('sites').value);
  // Reading addresses needs a permission, asked only when there is a site rule. Must run inside the click.
  if (neverSites.length && !(await chrome.permissions.request({ permissions: ['tabs'] }))) {
    return say('Not saved: site rules need permission to read tab addresses.');
  }
  await chrome.storage.local.set({ idleMinutes, neverSites });
  el('sites').value = neverSites.join(', ');
  say('Saved.');
});
