'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { execFileSync, spawn } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');
const readline = require('readline');

// everything below runs against a throwaway home
const home = fs.mkdtempSync(path.join(os.tmpdir(), 'agent-lean-'));
process.env.HOME = home;
delete process.env.XDG_CONFIG_HOME;
delete process.env.COPILOT_HOME;
delete process.env.MCP_GATEWAY_REGISTRY;
const { Gateway, shouldStop, writeJson, IDLE_MS } = require('../src/gateway');
const { AGENTS } = require('../src/agents');
const { install, uninstall, isInstalled, asServer, gatewayCopy } = require('../src/configure');

const FAKE = `
const helper = require('child_process').spawn('sleep', ['60'], { stdio: 'ignore' }); // like what npx leaves behind
require('readline').createInterface({ input: process.stdin }).on('line', (line) => {
  const m = JSON.parse(line);
  if (m.id === undefined) return;
  const result = m.method === 'tools/list' ? { tools: [{ name: 'pid', inputSchema: { type: 'object' } }] }
    : { content: [{ type: 'text', text: process.pid + ' ' + helper.pid }] };
  console.log(JSON.stringify({ jsonrpc: '2.0', id: m.id, result }));
});`;
const fake = { command: process.execPath, args: ['-e', FAKE] };
const read = (file) => JSON.parse(fs.readFileSync(file, 'utf8'));

const alive = (pid) => {
  try {
    return !fs.readFileSync(`/proc/${pid}/stat`, 'utf8').includes(') Z ');
  } catch {
    return false;
  }
};

test.after(() => fs.rmSync(home, { recursive: true, force: true }));

test('gateway: lazy start, reuse, idle stop, restart', async () => {
  const registry = path.join(home, 'g', 'servers.json');
  writeJson(registry, { fake, broken: { command: '/nonexistent' } });
  const gateway = new Gateway(registry);
  try {
    assert.deepStrictEqual((await gateway.tools()).map((t) => t.name), ['fake__pid']);
    assert.strictEqual(gateway.children.size, 0, 'listing tools must not leave a server running');
    const call = () => gateway.call({ name: 'fake__pid', arguments: {} });
    const [first, twin] = await Promise.all([call(), call()]);
    assert.deepStrictEqual(first, twin, 'parallel calls share one server');
    const child = gateway.children.get('fake');
    assert.ok(!shouldStop(child, Date.now()), 'just used');
    child.lastUsed = Date.now() - IDLE_MS - 1;
    child.pending.set(0, {});
    assert.ok(!shouldStop(child, Date.now()), 'a call is still running');
    child.pending.clear();
    await gateway.reap();
    assert.ok(child.dead && gateway.children.size === 0);
    const helper = Number(first.content[0].text.split(' ')[1]);
    await new Promise((done) => setTimeout(done, 300));
    assert.ok(!alive(helper), 'stopping a server must stop what it started');
    assert.notDeepStrictEqual(await call(), first, 'should restart');
    await assert.rejects(gateway.call({ name: 'nope__x' }), /unknown server/);
  } finally {
    await gateway.close();
  }
});

test('servers the gateway cannot honour stay direct', () => {
  assert.ok(asServer({ command: 'a', args: ['b'] }));
  assert.deepStrictEqual(asServer({ type: 'local', command: ['a', 'b'] }).args, ['b']);
  for (const raw of [{ url: 'u' }, { command: 'a', enabled: false }, { command: 'a', disabled: true },
    { command: 'a', autoApprove: ['x'] }, { command: 'a', tools: ['x'] }, { command: 'a', timeout: 1 },
    { command: 'a', env: { K: '${env:K}' } }, { command: 'a', env: { K: '$K' } }]) {
    assert.strictEqual(asServer(raw), null, JSON.stringify(raw));
  }
});

for (const agent of AGENTS.filter((a) => a.kind === 'json')) {
  test(`${agent.id}: install, serve through the written entry, uninstall restores`, async () => {
    const [file] = agent.files();
    const paths = agent.paths(agent.files());
    const mine = agent.id === 'opencode' ? { type: 'local', command: [fake.command, ...fake.args] } : fake;
    const original = { theme: 'x' };
    paths[0].reduce((node, key, i) => (node[key] = i === paths[0].length - 1
      ? { fake: mine, web: { url: 'https://example.test' } } : {}), original);
    writeJson(file, original, 0o644);

    install(agent);
    assert.ok(isInstalled(agent));
    const servers = paths[0].reduce((node, key) => node[key], read(file));
    assert.deepStrictEqual(Object.keys(servers).sort(), ['lean', 'web']);
    assert.strictEqual(fs.statSync(file).mode & 0o777, 0o644, 'permissions kept');
    install(agent); // running twice must not lose anything
    assert.ok(fs.existsSync(gatewayCopy()));

    // start the gateway exactly as the agent would
    const entry = servers.lean;
    const [command, ...args] = Array.isArray(entry.command) ? entry.command : [entry.command, ...entry.args];
    const proc = spawn(command, args, { stdio: ['pipe', 'pipe', 'inherit'] });
    const lines = readline.createInterface({ input: proc.stdout });
    proc.stdin.write(JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name: 'fake__pid', arguments: {} } }) + '\n');
    const reply = await new Promise((done) => lines.once('line', (line) => done(JSON.parse(line))));
    assert.match(reply.result.content[0].text, /^\d+ \d+$/);
    proc.stdin.end();
    await new Promise((done) => proc.on('close', done));
    const helper = Number(reply.result.content[0].text.split(' ')[1]);
    await new Promise((done) => setTimeout(done, 300));
    assert.ok(!alive(helper), 'closing the agent must stop everything the server started');

    uninstall(agent);
    assert.ok(!isInstalled(agent));
    assert.deepStrictEqual(read(file), original);
  });
}

test('a commented config is left untouched', () => {
  const agent = AGENTS.find((a) => a.id === 'cursor');
  const [file] = agent.files();
  fs.writeFileSync(file, '{ // mine\n}');
  assert.throws(() => install(agent), /not plain JSON/);
  assert.strictEqual(fs.readFileSync(file, 'utf8'), '{ // mine\n}');
});

test('a foreign "lean" server is never overwritten', () => {
  const agent = AGENTS.find((a) => a.id === 'gemini');
  const [file] = agent.files();
  writeJson(file, { mcpServers: { lean: { command: 'other' }, fake } });
  assert.throws(() => install(agent), /already exists/);
  assert.strictEqual(read(file).mcpServers.fake.command, fake.command);
});

test('cli: help and status run', () => {
  const bin = path.join(__dirname, '..', 'bin', 'agent-lean.js');
  assert.match(execFileSync(process.execPath, [bin, '--help'], { encoding: 'utf8' }), /uninstall/);
  assert.match(execFileSync(process.execPath, [bin, 'status'], { encoding: 'utf8' }), /Command Code/);
});
