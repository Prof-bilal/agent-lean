import test from 'node:test';
import assert from 'node:assert';
import { DEFAULTS } from '../logic.js';

const MIN = 60000;
let tabs = [];
let session = {};
let discarded = [];
let access = false;
let answer;
let fresh = {}; // what tabs.get adds, as if a tab changed after the list was read
globalThis.chrome = {
  storage: {
    local: { get: async () => ({ ...DEFAULTS }) },
    session: { get: async () => session, set: async (value) => { session = value; } },
  },
  tabs: {
    query: async () => tabs,
    get: async (id) => ({ ...tabs.find((tab) => tab.id === id), ...fresh }),
    discard: async (id) => { discarded.push(id); return {}; },
  },
  system: { memory: { getInfo: async () => ({ capacity: 100, availableCapacity: 60 }) } },
  permissions: { contains: async () => access, onAdded: { addListener() {} }, onRemoved: { addListener() {} } },
  scripting: {
    executeScript: () => answer(),
    getRegisteredContentScripts: async () => [],
    registerContentScripts: async () => {},
  },
  alarms: { get: async () => true, onAlarm: { addListener() {} } },
  runtime: { onMessage: { addListener() {} } },
};
await import('../background.js');

const old = () => [{ id: 1, lastAccessed: Date.now() - 90 * MIN }];
const recent = () => ({ seen: {}, lastCheck: Date.now() - MIN });
const reset = (state) => { tabs = old(); session = state; discarded = []; fresh = {}; access = false; };

test('an old tab sleeps when checks have been running', async () => {
  reset(recent());
  assert.strictEqual(await run(), 1);
});

test('after a restart or suspend every age starts over', async () => {
  for (const state of [{}, { seen: {}, lastCheck: Date.now() - 60 * MIN }]) {
    reset(state);
    assert.strictEqual(await run(), 0);
    assert.strictEqual(await run(), 0);
  }
});

test('sound counts as use', async () => {
  reset(recent());
  tabs[0].audible = true;
  await run();
  tabs[0].audible = false;
  assert.strictEqual(await run(), 0);
});

test('a tab that changed after the list was read is left alone', async () => {
  reset(recent());
  fresh = { audible: true };
  assert.strictEqual(await run(true), 0);
  assert.deepStrictEqual(discarded, []);
});

test('with site access, only a page that says it has nothing to lose sleeps', async () => {
  const cases = [
    [async () => [{ frameId: 0, result: false }, { frameId: 4, result: false }], 1],
    [async () => [{ frameId: 0, result: false }, { frameId: 6, result: null }], 1],
    [async () => [{ frameId: 0, result: false }, { frameId: 4, result: true }], 0],
    [async () => [{ frameId: 0, result: null }], 0],
    [async () => [{ frameId: 4, result: false }], 0],
    [async () => [], 0],
    [async () => { throw new Error('cannot script'); }, 0],
  ];
  for (const [reply, expected] of cases) {
    reset(recent());
    access = true;
    answer = reply;
    assert.strictEqual(await run(true), expected, String(reply));
  }
});

test('a tab with work counts as used', async () => {
  reset(recent());
  access = true;
  answer = async () => [{ frameId: 0, result: true }];
  await run();
  assert.ok(Date.now() - session.seen[1] < MIN);
});
