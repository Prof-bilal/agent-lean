'use strict';
// One entry per supported agent. JSON agents differ only in where servers live and what one entry looks like.
const { execFileSync } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const home = (...parts) => path.join(os.homedir(), ...parts);
const config = (...parts) => path.join(process.env.XDG_CONFIG_HOME || home('.config'), ...parts);

function onPath(bin) {
  return (process.env.PATH || '').split(path.delimiter).some((dir) => dir && fs.existsSync(path.join(dir, bin)));
}

function read(file) {
  try {
    return fs.readFileSync(file, 'utf8');
  } catch (error) {
    if (error.code === 'ENOENT') return '';
    throw error;
  }
}

// OpenCode 2 nests servers under mcp.servers; OpenCode 1 puts them directly under mcp.
function opencodeIsV2(files) {
  if (files.some((file) => /"servers"\s*:/.test(read(file)))) return true;
  try {
    const out = execFileSync('opencode', ['--version'], { encoding: 'utf8', timeout: 10000, stdio: ['ignore', 'pipe', 'ignore'] });
    return /(^|\D)([2-9]|\d\d)\.\d+/.test(out);
  } catch {
    return false;
  }
}

const standard = (command, args) => ({ command, args });

const json = (id, name, bin, files, entry = standard, paths = () => [['mcpServers']]) =>
  ({ id, name, kind: 'json', bin, files, entry, paths });

// The Claude Code and Codex plugins already exist, so those two are installed through their own CLIs.
const plugin = (id, name, bin, spec) => ({ id, name, kind: 'plugin', bin, ...spec });

const AGENTS = [
  plugin('claude', 'Claude Code', 'claude', {
    installed: () => read(home('.claude', 'plugins', 'installed_plugins.json')).includes('"lean@claude-lean"'),
    registry: () => home('.config', 'lean', 'servers.json'),
    add: [['plugin', 'marketplace', 'add', 'Prof-bilal/claude-lean'], ['plugin', 'install', 'lean@claude-lean']],
    remove: [['plugin', 'uninstall', 'lean@claude-lean']],
    after: 'open a new chat and run /lean:import to move your MCP servers behind lean',
    restore: 'run /lean:restore in a Claude Code chat',
  }),
  plugin('codex', 'Codex', 'codex', {
    installed: () => /\[plugins\."codex-lean@/.test(read(path.join(process.env.CODEX_HOME || home('.codex'), 'config.toml'))),
    registry: () => home('.config', 'codex-lean', 'servers.json'),
    add: [['plugin', 'marketplace', 'add', 'Prof-bilal/lean-desktop'], ['plugin', 'add', 'codex-lean@agent-lean']],
    remove: [['plugin', 'remove', 'codex-lean@agent-lean']],
    after: 'in Codex, run $lean-import to move your MCP servers behind lean',
    restore: 'run $lean-restore in Codex',
  }),
  json('copilot', 'GitHub Copilot', 'copilot',
    () => [path.join(process.env.COPILOT_HOME || home('.copilot'), 'mcp-config.json')],
    (command, args) => ({ type: 'local', command, args, env: {}, tools: ['*'] })),
  json('cursor', 'Cursor', 'cursor-agent', () => [home('.cursor', 'mcp.json')],
    (command, args) => ({ type: 'stdio', command, args })),
  json('gemini', 'Gemini CLI', 'gemini', () => [home('.gemini', 'settings.json')]),
  json('antigravity', 'Antigravity', 'agy',
    () => [home('.gemini', 'config', 'mcp_config.json'), home('.gemini', 'antigravity', 'mcp_config.json')]),
  json('opencode', 'OpenCode', 'opencode',
    () => [config('opencode', 'opencode.json'), config('opencode', 'opencode.jsonc')],
    (command, args) => ({ type: 'local', command: [command, ...args] }),
    // import from both layouts; the lean entry goes to the first path listed
    (files) => (opencodeIsV2(files) ? [['mcp', 'servers'], ['mcp']] : [['mcp']])),
  json('windsurf', 'Windsurf (Devin Desktop)', 'windsurf', () => [config('devin', 'mcp_config.json')]),
  json('cline', 'Cline', 'cline',
    () => [home('.cline', 'data', 'settings', 'cline_mcp_settings.json'), home('.cline', 'cline_mcp_settings.json')]),
  json('command-code', 'Command Code', 'command-code', () => [home('.commandcode', 'mcp.json')],
    (command, args) => ({ transport: 'stdio', enabled: true, command, args })),
];

function detect(agent) {
  if (onPath(agent.bin)) return true;
  return agent.kind === 'json' && agent.files().some((file) => fs.existsSync(file));
}

module.exports = { AGENTS, detect, onPath };
