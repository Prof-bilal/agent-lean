'use strict';
// Move an agent's local MCP servers behind the gateway, and put them back.
const { execFileSync, spawnSync } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { isDeepStrictEqual } = require('util');
const { loadJson, writeJson, registryFor } = require('./gateway');

const gatewayCopy = () => path.join(os.homedir(), '.local', 'share', 'agent-lean', 'gateway.js');

// Servers using other settings (url, timeouts, tool filters...) stay direct: the gateway would not honour them.
const MOVABLE = new Set(['type', 'transport', 'command', 'args', 'env', 'environment', 'cwd', 'enabled', 'disabled', 'tools', 'autoApprove']);

function asServer(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
  if (Object.keys(raw).some((key) => !MOVABLE.has(key))) return null;
  if (![undefined, 'stdio', 'local'].includes(raw.type) || ![undefined, 'stdio'].includes(raw.transport)) return null;
  if (raw.enabled === false || raw.disabled === true) return null;
  if (raw.tools !== undefined && !isDeepStrictEqual(raw.tools, ['*'])) return null;
  if (raw.autoApprove !== undefined && !isDeepStrictEqual(raw.autoApprove, [])) return null;
  if (/\$\{|\{env:|\{file:|"\$[A-Za-z_]/.test(JSON.stringify(raw))) return null; // the agent expands these, we would not
  const [command, ...head] = Array.isArray(raw.command) ? raw.command : [raw.command];
  if (typeof command !== 'string' || !command) return null;
  const args = [...head, ...(raw.args || [])];
  if (!args.every((arg) => typeof arg === 'string')) return null;
  return { command, args, env: raw.env || raw.environment || {}, ...(raw.cwd ? { cwd: raw.cwd } : {}) };
}

const get = (data, keys) => keys.reduce((node, key) => node?.[key], data);

function ensure(data, keys) {
  return keys.reduce((node, key) => {
    node[key] ??= {};
    if (typeof node[key] !== 'object' || Array.isArray(node[key])) throw new Error(`"${key}" is not an object`);
    return node[key];
  }, data);
}

function prune(data, keys) {
  for (let depth = keys.length; depth > 0; depth--) {
    const parent = get(data, keys.slice(0, depth - 1));
    const node = parent?.[keys[depth - 1]];
    if (node && Object.keys(node).length === 0) delete parent[keys[depth - 1]];
  }
}

const isOurs = (raw) => JSON.stringify(raw ?? '').includes(JSON.stringify(gatewayCopy()).slice(1, -1));

// shortcut: strict JSON only, so comments are never lost; add a JSONC editor if users need commented configs.
function parse(file) {
  try {
    return loadJson(file, {});
  } catch (error) {
    throw new Error(`${file} is not plain JSON (comments or a syntax error). Nothing was changed. ${error.message}`);
  }
}

function save(file, data, stamp) {
  let mode = 0o600;
  let target = file;
  if (fs.existsSync(file)) {
    target = fs.realpathSync(file); // keep symlinked dotfiles linked
    mode = fs.statSync(target).mode & 0o777;
    fs.copyFileSync(target, `${target}.before-agent-lean-${stamp}`);
  }
  writeJson(target, data, mode);
}

function installJson(agent) {
  const all = agent.files();
  const existing = all.filter((file) => fs.existsSync(file));
  const files = (existing.length ? existing : all.slice(0, 1)).map((file) => ({ file, data: parse(file) }));
  const paths = agent.paths(all);
  const registryFile = registryFor(agent.id);
  const registry = loadJson(registryFile, {});
  const moved = [];
  const skipped = [];

  for (const { data } of files) {
    const lean = get(data, paths[0])?.lean;
    if (lean && !isOurs(lean)) throw new Error('a different MCP server named "lean" already exists. Nothing was changed.');
  }
  for (const { file, data } of files) {
    for (const keys of paths) {
      for (const [name, raw] of Object.entries(get(data, keys) || {})) {
        if (isOurs(raw) || (name === 'servers' && keys.length === 1 && paths.length > 1)) continue;
        const server = asServer(raw);
        if (!server || name.includes('__') || Object.hasOwn(registry, name)) {
          skipped.push(name);
          continue;
        }
        registry[name] = { ...server, from: { file, keys, raw } };
        delete get(data, keys)[name];
        moved.push(name);
      }
    }
    ensure(data, paths[0]).lean = agent.entry(process.execPath, [gatewayCopy(), '--agent', agent.id]);
  }

  fs.mkdirSync(path.dirname(gatewayCopy()), { recursive: true });
  fs.copyFileSync(path.join(__dirname, 'gateway.js'), gatewayCopy());
  writeJson(registryFile, registry); // first, so a failure never loses an entry
  const stamp = Date.now();
  for (const { file, data } of files) save(file, data, stamp);
  return { moved, skipped, files: files.map((f) => f.file) };
}

function uninstallJson(agent) {
  const registryFile = registryFor(agent.id);
  const registry = loadJson(registryFile, {});
  const names = new Set([...agent.files(), ...Object.values(registry).map((e) => e.from.file)]);
  const files = new Map([...names].filter((file) => fs.existsSync(file)).map((file) => [file, parse(file)]));
  const before = new Map([...files].map(([file, data]) => [file, structuredClone(data)]));

  for (const data of files.values()) {
    for (const keys of [['mcpServers'], ['mcp', 'servers'], ['mcp']]) {
      if (isOurs(get(data, keys)?.lean)) {
        delete get(data, keys).lean;
        prune(data, keys);
      }
    }
  }
  const restored = [];
  const kept = {};
  for (const [name, entry] of Object.entries(registry)) {
    const { file, keys, raw } = entry.from;
    if (!files.has(file)) files.set(file, parse(file));
    const servers = ensure(files.get(file), keys);
    if (Object.hasOwn(servers, name) && !isDeepStrictEqual(servers[name], raw)) {
      kept[name] = entry;
      continue;
    }
    servers[name] = raw;
    restored.push(name);
  }

  const stamp = Date.now();
  for (const [file, data] of files) {
    if (!isDeepStrictEqual(data, before.get(file))) save(file, data, stamp); // configs first, registry last
  }
  if (Object.keys(kept).length) writeJson(registryFile, kept);
  else {
    fs.rmSync(registryFile, { force: true });
    fs.rmSync(registryFile.replace(/\.json$/, '.tools.json'), { force: true });
  }
  return { restored, kept: Object.keys(kept) };
}

function run(agent, commands) {
  for (const args of commands) execFileSync(agent.bin, args, { stdio: 'inherit', timeout: 180000 });
}

function install(agent) {
  if (agent.kind === 'plugin') {
    if (agent.installed()) return 'already installed';
    run(agent, agent.add);
    return `installed. Next: ${agent.after}`;
  }
  const { moved, skipped, files } = installJson(agent);
  // cache the tool lists now, so the agent's first start does not wait for every server
  if (moved.length) spawnSync(process.execPath, [gatewayCopy(), '--agent', agent.id, '--refresh'], { stdio: 'inherit', timeout: 300000 });
  return [
    `moved behind lean: ${moved.join(', ') || 'none'}`,
    skipped.length ? `left as they were: ${skipped.join(', ')}` : '',
    `config: ${files.join(', ')}`,
  ].filter(Boolean).join('\n  ');
}

function uninstall(agent) {
  if (agent.kind === 'plugin') {
    // removing the plugin first would strand the servers it moved
    if (Object.keys(loadJson(agent.registry(), {})).length) {
      throw new Error(`your MCP servers are still behind lean. First ${agent.restore}, then run uninstall again.`);
    }
    if (!agent.installed()) return 'not installed';
    run(agent, agent.remove);
    return 'removed';
  }
  const { restored, kept } = uninstallJson(agent);
  return `restored: ${restored.join(', ') || 'none'}${kept.length ? `\n  NOT restored (name taken, kept in registry): ${kept.join(', ')}` : ''}`;
}

function isInstalled(agent) {
  if (agent.kind === 'plugin') return agent.installed();
  return agent.files().some((file) => {
    try {
      const data = loadJson(file, {});
      return [['mcpServers'], ['mcp', 'servers'], ['mcp']].some((keys) => isOurs(get(data, keys)?.lean));
    } catch {
      return false;
    }
  });
}

module.exports = { install, uninstall, isInstalled, asServer, gatewayCopy };
