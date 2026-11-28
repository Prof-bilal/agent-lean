#!/usr/bin/env node
'use strict';
const readline = require('readline/promises');
const { AGENTS, detect } = require('../src/agents');
const { install, uninstall, isInstalled } = require('../src/configure');
const { loadJson, registryFor } = require('../src/gateway');

const USAGE = `agent-lean: start MCP servers only when your coding agent needs them

  agent-lean [install]    choose agents and set agent-lean up in them
  agent-lean status       show where agent-lean is installed
  agent-lean uninstall    remove it and restore your MCP servers

  --agents claude,cursor  pick agents without the checklist
Agent ids: ${AGENTS.map((a) => a.id).join(', ')}`;

function status() {
  for (const agent of AGENTS) {
    const on = isInstalled(agent);
    const registry = agent.kind === 'plugin' ? agent.registry() : registryFor(agent.id);
    const count = on ? Object.keys(loadJson(registry, {})).length : 0;
    const state = on ? `installed, ${count} server(s) behind lean` : detect(agent) ? 'found, not installed' : 'not found';
    console.log(`${agent.name.padEnd(26)}${state}`);
  }
}

async function choose(candidates, verb) {
  if (!process.stdin.isTTY) throw new Error('no terminal for the checklist; pass --agents');
  candidates.forEach((agent, i) => console.log(`  ${i + 1}. ${agent.name}`));
  const terminal = readline.createInterface({ input: process.stdin, output: process.stdout });
  const answer = (await terminal.question(`\nNumbers to ${verb} (e.g. 1,3), "all", or Enter to cancel: `)).trim();
  terminal.close();
  if (answer === 'all') return candidates;
  const picked = answer.split(/[\s,]+/).filter(Boolean).map((n) => candidates[Number(n) - 1]);
  if (picked.includes(undefined)) throw new Error(`invalid choice: ${answer}`);
  return [...new Set(picked)];
}

async function main() {
  const argv = process.argv.slice(2);
  const command = argv[0] && !argv[0].startsWith('-') ? argv.shift() : 'install';
  if (argv.includes('--help') || argv.includes('-h') || command === 'help') return console.log(USAGE);
  if (command === 'status') return status();
  if (command !== 'install' && command !== 'uninstall') throw new Error(`unknown command: ${command}\n\n${USAGE}`);

  const action = command === 'install' ? install : uninstall;
  let agents;
  if (argv[0] === '--agents' && argv[1]) {
    agents = argv[1].split(',').map((id) => {
      const agent = AGENTS.find((a) => a.id === id);
      if (!agent) throw new Error(`unknown agent: ${id}`);
      return agent;
    });
  } else if (argv.length) {
    throw new Error(`unknown option: ${argv.join(' ')}\n\n${USAGE}`);
  } else {
    const candidates = AGENTS.filter(command === 'install' ? detect : isInstalled);
    if (!candidates.length) return console.log(command === 'install' ? 'No supported agent found.' : 'agent-lean is not installed anywhere.');
    agents = await choose(candidates, command);
    if (!agents.length) return console.log('Nothing changed.');
  }

  for (const agent of agents) {
    try {
      if (command === 'install' && agent.kind === 'plugin' && !detect(agent)) throw new Error(`${agent.bin} not found`);
      console.log(`\n${agent.name}\n  ${action(agent)}`);
    } catch (error) { // one failing agent must not stop the others
      console.error(`\n${agent.name}\n  FAILED: ${error.message}`);
      process.exitCode = 1;
    }
  }
}

main().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});
