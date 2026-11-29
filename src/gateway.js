#!/usr/bin/env node
'use strict';
// One MCP server that starts the real stdio servers only when a tool is called.
// Port of claude-lean/gateway.py. Self-contained: the installer copies this single file.
//   gateway.js --agent <id>             serve on stdin/stdout
//   gateway.js --agent <id> --refresh   start each server once and cache its tool list
const { spawn } = require('child_process');
const crypto = require('crypto');
const fs = require('fs');
const os = require('os');
const path = require('path');
const readline = require('readline');

const IDLE_MS = Number(process.env.MCP_GATEWAY_IDLE_MINUTES || 10) * 60000;
const START_TIMEOUT = 120000; // uvx may download on first start
const PROTOCOL = '2025-06-18';

function loadJson(file, fallback) {
  try {
    return JSON.parse(fs.readFileSync(file, 'utf8'));
  } catch (error) {
    if (error.code === 'ENOENT') return fallback;
    throw error;
  }
}

// Atomic write that keeps the file private: entries may hold API keys.
function writeJson(file, data, mode = 0o600) {
  fs.mkdirSync(path.dirname(file), { recursive: true, mode: 0o700 });
  const temp = `${file}.${process.pid}.${crypto.randomBytes(4).toString('hex')}.tmp`;
  fs.writeFileSync(temp, JSON.stringify(data, null, 2) + '\n', { mode });
  fs.chmodSync(temp, mode);
  fs.renameSync(temp, file);
}

const entryKey = (entry) => crypto.createHash('sha256').update(JSON.stringify(entry)).digest('hex');

class Child {
  constructor(entry) {
    this.pending = new Map(); // request id -> {resolve, reject}, one per call still running
    this.nextId = 0;
    this.lastUsed = Date.now();
    this.dead = false;
    this.proc = spawn(entry.command, entry.args || [], {
      env: { ...process.env, ...(entry.env || {}) },
      cwd: entry.cwd,
      stdio: ['pipe', 'pipe', 'inherit'],
      detached: true, // its own process group, so stop() also reaches what npx or uvx start
    });
    this.exited = new Promise((done) => {
      const end = (reason) => {
        this.dead = true;
        for (const waiter of this.pending.values()) waiter.reject(new Error(reason));
        this.pending.clear();
        done();
      };
      this.proc.on('error', (error) => end(error.message));
      this.proc.on('close', () => end('server exited'));
    });
    this.proc.stdin.on('error', () => {}); // a dead server is reported through 'close'
    // shortcut: child progress and list-changed notifications are dropped; forward them if a server needs it.
    readline.createInterface({ input: this.proc.stdout }).on('line', (line) => {
      let message;
      try {
        message = JSON.parse(line);
      } catch {
        return;
      }
      if (!message) return;
      if (message.method) {
        if (message.id !== undefined) {
          this.send({ jsonrpc: '2.0', id: message.id, error: { code: -32601, message: 'not supported by gateway' } });
        }
        return;
      }
      const waiter = this.pending.get(message.id);
      if (!waiter) return;
      this.pending.delete(message.id);
      if (message.error) waiter.reject(new Error(message.error.message || 'server error'));
      else waiter.resolve(message.result);
    });
  }

  async start() {
    try {
      await this.request('initialize', {
        protocolVersion: PROTOCOL,
        capabilities: {},
        clientInfo: { name: 'agent-lean', version: '0.1.0' },
      }, START_TIMEOUT);
      this.send({ jsonrpc: '2.0', method: 'notifications/initialized' });
    } catch (error) {
      await this.stop();
      throw error;
    }
  }

  send(message) {
    if (!this.dead) this.proc.stdin.write(JSON.stringify(message) + '\n');
  }

  request(method, params, timeout) {
    if (this.dead) return Promise.reject(new Error('server exited'));
    const id = ++this.nextId;
    let timer;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      if (timeout) timer = setTimeout(() => reject(new Error(`${method} timed out`)), timeout);
      this.send({ jsonrpc: '2.0', id, method, params });
    }).finally(() => {
      clearTimeout(timer);
      this.pending.delete(id);
      this.lastUsed = Date.now();
    });
  }

  async listTools() {
    const tools = [];
    let cursor;
    do {
      const result = await this.request('tools/list', cursor ? { cursor } : {}, START_TIMEOUT);
      tools.push(...(result.tools || []));
      cursor = result.nextCursor;
    } while (cursor);
    return tools;
  }

  signal(name) {
    if (!this.proc.pid) return; // never started
    try {
      process.kill(-this.proc.pid, name);
    } catch (error) {
      if (error.code !== 'ESRCH') throw error;
    }
  }

  async stop() {
    this.proc.stdin.end();
    this.signal('SIGTERM');
    const timer = setTimeout(() => this.signal('SIGKILL'), 5000);
    await this.exited;
    clearTimeout(timer);
    this.signal('SIGKILL'); // anything in the group that ignored the polite request
  }
}

// A running call always keeps the server, however long it takes.
const shouldStop = (child, now) => child.pending.size === 0 && now - child.lastUsed >= IDLE_MS;

class Gateway {
  constructor(registry) {
    this.registry = registry;
    this.cache = registry.replace(/\.json$/, '') + '.tools.json';
    this.children = new Map();
    this.starting = new Map(); // so two calls don't start the same server twice
  }

  servers() {
    return loadJson(this.registry, {});
  }

  async child(name) {
    const running = this.children.get(name);
    if (running && !running.dead) {
      running.lastUsed = Date.now();
      return running;
    }
    if (!this.starting.has(name)) {
      const start = (async () => {
        const entry = this.servers()[name];
        const child = new Child(entry);
        await child.start();
        this.children.set(name, child);
        this.remember(name, entry, await child.listTools());
        child.lastUsed = Date.now();
        return child;
      })().finally(() => this.starting.delete(name));
      this.starting.set(name, start);
    }
    return this.starting.get(name);
  }

  remember(name, entry, tools) {
    const cache = loadJson(this.cache, {});
    cache[name] = { key: entryKey(entry), tools };
    writeJson(this.cache, cache);
  }

  async tools() {
    const lists = await Promise.all(Object.entries(this.servers()).map(async ([name, entry]) => {
      let cached = loadJson(this.cache, {})[name];
      if (!cached || cached.key !== entryKey(entry)) {
        try {
          const wasRunning = this.children.has(name);
          const child = await this.child(name);
          cached = loadJson(this.cache, {})[name];
          if (!wasRunning && child.pending.size === 0) await this.drop(name);
        } catch (error) { // one broken server must not hide the rest
          console.error(`gateway: ${name}: ${error.message}`);
          return [];
        }
      }
      return cached.tools.map((tool) => ({ ...tool, name: `${name}__${tool.name}` }));
    }));
    return lists.flat();
  }

  async call(params) {
    const at = params.name.indexOf('__');
    const name = params.name.slice(0, at);
    if (at < 0 || !Object.hasOwn(this.servers(), name)) throw new Error(`unknown server: ${name || params.name}`);
    const child = await this.child(name);
    return child.request('tools/call', { ...params, name: params.name.slice(at + 2) });
  }

  async drop(name) {
    const child = this.children.get(name);
    this.children.delete(name);
    if (child) await child.stop();
  }

  async reap(now = Date.now()) {
    const stale = [...this.children].filter(([, child]) => shouldStop(child, now));
    await Promise.all(stale.map(([name]) => this.drop(name)));
  }

  async close() {
    await Promise.all([...this.children.keys()].map((name) => this.drop(name)));
  }
}

function serve(gateway) {
  const reply = (id, body) => process.stdout.write(JSON.stringify({ jsonrpc: '2.0', id, ...body }) + '\n');

  async function handle({ id, method, params }) {
    try {
      if (method === 'initialize') {
        return reply(id, { result: {
          protocolVersion: params?.protocolVersion || PROTOCOL,
          capabilities: { tools: {} },
          serverInfo: { name: 'agent-lean', version: '0.1.0' },
        } });
      }
      if (method === 'ping') return reply(id, { result: {} });
      if (method === 'tools/list') return reply(id, { result: { tools: await gateway.tools() } });
      if (method === 'tools/call') return reply(id, { result: await gateway.call(params) });
      return reply(id, { error: { code: -32601, message: 'method not found' } });
    } catch (error) {
      if (method === 'tools/call') {
        return reply(id, { result: { isError: true, content: [{ type: 'text', text: `gateway: ${error.message}` }] } });
      }
      return reply(id, { error: { code: -32603, message: error.message } });
    }
  }

  setInterval(() => gateway.reap(), 30000).unref();
  const shutdown = () => {
    // a server still starting is not in `children` yet; it exits when our pipes close
    gateway.close().finally(() => process.exit(0));
  };
  process.on('SIGTERM', shutdown);
  process.on('SIGINT', shutdown);
  // shortcut: cancel notifications are ignored, so a cancelled call finishes in the background.
  readline.createInterface({ input: process.stdin })
    .on('line', (line) => {
      let message;
      try {
        message = JSON.parse(line);
      } catch {
        return;
      }
      if (message && message.id !== undefined && message.method) handle(message);
    })
    .on('close', shutdown);
}

async function refresh(gateway) {
  for (const name of Object.keys(gateway.servers())) {
    try {
      const child = await gateway.child(name);
      console.log(`${name}: ${(await child.listTools()).length} tools`);
    } catch (error) {
      console.log(`${name}: FAILED ${error.message}`);
    }
    await gateway.drop(name);
  }
}

const registryFor = (agent) => process.env.MCP_GATEWAY_REGISTRY
  || path.join(os.homedir(), '.config', 'agent-lean', `${agent}.json`);

module.exports = { Gateway, shouldStop, loadJson, writeJson, registryFor, IDLE_MS };

if (require.main === module) {
  const agent = process.argv[process.argv.indexOf('--agent') + 1];
  if (!process.argv.includes('--agent') || !/^[a-z-]+$/.test(agent || '')) {
    console.error('usage: gateway.js --agent <id> [--refresh]');
    process.exit(2);
  }
  const gateway = new Gateway(registryFor(agent));
  if (process.argv.includes('--refresh')) refresh(gateway);
  else serve(gateway);
}
