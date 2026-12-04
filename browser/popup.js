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

const SITE_ACCESS = { origins: ['<all_urls>'] };
async function showProtection() {
  const on = await chrome.permissions.contains(SITE_ACCESS);
  el('protect').hidden = on;
  if (on) {
    el('risk').textContent = 'A sleeping tab reloads when you open it. Tabs with typed text, calls or uploads '
      + 'are left awake where they can be detected; reload tabs opened before you allowed this. '
      + 'Detection can miss things, so pin or keep awake what matters.';
  }
}
el('protect').addEventListener('click', async () => {
  try {
    await chrome.permissions.request(SITE_ACCESS); // must be the first call in the click
    await showProtection();
  } catch (error) {
    say(`Failed: ${error.message}`);
  }
});
await showProtection();

el('lighter').addEventListener('click', async () => {
  try {
    if (!await chrome.permissions.request(SITE_ACCESS)) {
      return say('Site access is required for protected sleep.');
    }
    await chrome.storage.local.set({ idleMinutes: 3, requireProtection: true, paused: false });
    el('idle').value = 3;
    el('paused').checked = false;
    await showProtection();
    say('Protected sleep enabled. Save your work before reloading existing tabs to enable the full page checks.');
  } catch (error) {
    say(`Failed: ${error.message}`);
  }
});

el('usage').addEventListener('click', async () => {
  try {
    if (!await chrome.permissions.request({ permissions: ['nativeMessaging'] })) return;
    const reply = await chrome.runtime.sendMessage('publishStats');
    say(reply?.ok ? 'Tab counts shared.' : 'Usage panel bridge unavailable. Check its registration.');
  } catch {
    say('Could not share tab counts.');
  }
});

const [current] = await chrome.tabs.query({ active: true, currentWindow: true });
el('awake').checked = current.autoDiscardable === false;
el('awake').addEventListener('change', async () => {
  try {
    await chrome.tabs.update(current.id, { autoDiscardable: !el('awake').checked });
  } catch (error) {
    el('awake').checked = !el('awake').checked;
    say(`Failed: ${error.message}`);
  }
});

el('paused').addEventListener('change', () => chrome.storage.local.set({ paused: el('paused').checked }));

el('sleep').addEventListener('click', async () => {
  el('sleep').disabled = true;
  try {
    const reply = await chrome.runtime.sendMessage('sleepOthers');
    say(reply.error ? `Failed: ${reply.error}` : `Put ${reply.count} tabs to sleep.`);
    await showCount();
  } catch (error) {
    say(`Failed: ${error.message}`);
  } finally {
    el('sleep').disabled = false;
  }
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
