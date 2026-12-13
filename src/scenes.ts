import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { CliError } from './guard.js';
import { configDir } from './registry.js';
import type { Access } from './types.js';

export interface Scene {
  id: string;
  access: Access;
  mode: 'cast' | 'supervised';
  maxRounds: number;
  diff: boolean;
  description: string;
  prompt: string;
}

const builtin = fileURLToPath(new URL('../../skill/scenes/', import.meta.url));

export function parseScene(id: string, content: string): Scene {
  const sections = /^---\r?\n([\s\S]*?)\r?\n---\r?\n([\s\S]+)$/.exec(content);
  if (!sections) throw new CliError('Scene ' + id + ' requires front matter and a prompt');
  const options = new Map<string, string>();
  const allowed = new Set(['access', 'mode', 'max_rounds', 'diff', 'description']);
  for (const line of sections[1].split(/\r?\n/)) {
    const parts = /^([a-z_]+):\s*(\S.*)$/.exec(line);
    if (!parts || !allowed.has(parts[1]) || options.has(parts[1])) throw new CliError('Invalid scene metadata for ' + id);
    options.set(parts[1], parts[2].trim());
  }
  const access = options.get('access');
  const mode = options.get('mode');
  const maxRounds = Number(options.get('max_rounds') ?? 1);
  const description = options.get('description');
  const diff = options.get('diff') ?? 'false';
  if ((access !== 'read' && access !== 'write') || (mode !== 'cast' && mode !== 'supervised') ||
      !Number.isInteger(maxRounds) || maxRounds < 1 || maxRounds > 20 ||
      !description || !['true', 'false'].includes(diff) || !sections[2].trim()) {
    throw new CliError('Invalid scene contract for ' + id);
  }
  if (access === 'write' && mode !== 'supervised') throw new CliError('Write scenes require supervised mode');
  return { id, access, mode, maxRounds, diff: diff === 'true', description, prompt: sections[2].trim() };
}

function readDirectory(dir: string, into: Map<string, Scene>, optional: boolean): void {
  try {
    for (const filename of readdirSync(dir)) {
      if (!/^[a-z][a-z0-9_-]{0,31}\.md$/.test(filename)) continue;
      const id = filename.slice(0, -3);
      into.set(id, parseScene(id, readFileSync(join(dir, filename), 'utf8')));
    }
  } catch (error) {
    if (!(optional && error instanceof Error && 'code' in error && error.code === 'ENOENT')) throw error;
  }
}

export function scenes(): Map<string, Scene> {
  const result = new Map<string, Scene>();
  readDirectory(builtin, result, false);
  readDirectory(join(configDir(), 'scenes'), result, true);
  return result;
}

export function compose(scene: Scene, task: string, diff: string | null): string {
  const access = scene.access === 'read'
    ? 'Read-only task. Do not write files, change Git state, or run commands that modify the workspace.'
    : 'Work only within the supplied task scope. Leave integration decisions to the caller.';
  return [
    access,
    scene.prompt,
    'If caller input is required, emit a line in the form CALLCLI_QUESTION <id>: <question> and wait.',
    task ? 'Task\n' + task : '',
    diff === null ? '' : 'Git changes supplied for review\n' + diff,
  ].filter(Boolean).join('\n\n');
}
