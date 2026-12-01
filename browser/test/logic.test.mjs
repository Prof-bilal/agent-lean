import test from 'node:test';
import assert from 'node:assert';
import { DEFAULTS, LOW_MEMORY_BATCH, hosts, listed, sleepable, pick } from '../logic.js';

const MIN = 60000;
const NOW = 1000 * MIN;
const roomy = { capacity: 100, availableCapacity: 60 };
const tight = { capacity: 100, availableCapacity: 5 };
const tab = (id, minutesAgo, extra = {}) => ({ id, lastAccessed: NOW - minutesAgo * MIN, ...extra });

test('site list parsing and matching', () => {
  assert.deepStrictEqual(hosts('https://Mail.Example.com/inbox, github.com\n github.com ,, ::'), ['mail.example.com', 'github.com']);
  assert.deepStrictEqual(hosts('*.github.com www.example.com. my bank localhost'), ['github.com', 'example.com', 'localhost']);
  assert.deepStrictEqual(hosts('%2A.github.com'), ['github.com']);
  assert.ok(listed('https://github.com./', ['github.com']));
  assert.ok(listed('https://gist.github.com/x', ['github.com']));
  assert.ok(!listed('https://notgithub.com/', ['github.com']));
  assert.ok(!listed('not a url', ['github.com']));
});

test('visible, playing, pinned and opted-out tabs stay awake', () => {
  for (const extra of [{ active: true }, { discarded: true }, { audible: true }, { pinned: true }, { autoDiscardable: false }]) {
    assert.ok(!sleepable(tab(1, 99, extra), []), JSON.stringify(extra));
  }
  assert.ok(sleepable(tab(1, 99), []));
});

test('site rules protect, and protect everything whose address cannot be read', () => {
  assert.ok(!sleepable(tab(1, 99, { url: 'https://a.test/' }), ['a.test']));
  assert.ok(!sleepable(tab(1, 99, { url: 'https://b.test/', pendingUrl: 'https://a.test/' }), ['a.test']));
  assert.ok(!sleepable(tab(1, 99), ['a.test']));
  assert.ok(sleepable(tab(1, 99, { url: 'https://b.test/' }), ['a.test']));
});

test('only tabs idle past the limit sleep when memory is fine', () => {
  const tabs = [tab(1, 31), tab(2, 29), tab(3, 100), { id: 4 }];
  assert.deepStrictEqual(pick(tabs, {}, DEFAULTS, roomy, NOW), [3, 1]);
});

test('a tab seen active recently is not idle, whatever lastAccessed says', () => {
  assert.deepStrictEqual(pick([tab(1, 90)], { 1: NOW - MIN }, DEFAULTS, roomy, NOW), []);
});

test('low memory takes the oldest few early, never the just used', () => {
  const tabs = [tab(1, 6), tab(2, 20), tab(3, 10), tab(4, 15), tab(5, 2), tab(6, 40)];
  const picked = pick(tabs, {}, DEFAULTS, tight, NOW);
  assert.deepStrictEqual(picked, [6, 2, 4, 3]);
  assert.strictEqual(picked.length, 1 + LOW_MEMORY_BATCH);
});

test('the button sleeps every other sleepable tab', () => {
  assert.deepStrictEqual(pick([tab(1, 0), tab(2, 0, { active: true }), { id: 3 }], {}, DEFAULTS, roomy, NOW, true), [1, 3]);
});
