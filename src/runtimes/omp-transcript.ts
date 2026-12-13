import { closeSync, lstatSync, openSync, readSync, readdirSync } from 'node:fs';
import { homedir } from 'node:os';
import { isAbsolute, join, relative, sep } from 'node:path';
import { Buffer } from 'node:buffer';
import type { AcpSession } from './acp.js';
import { asList, asObject, asString } from './types.js';

const chunkLimit = 128 * 1024;
const maxLine = 2 * 1024 * 1024;

function encodePath(path: string): string {
  return path.replace(/^[/\\]+|[/\\]+$/g, '').replace(/[/\\:]/g, '-');
}

function insideHome(cwd: string, home: string): string | null {
  const path = relative(home, cwd);
  return path !== '..' && !path.startsWith('..' + sep) && !isAbsolute(path) ? path : null;
}

function findTranscript(root: string, cwd: string, home: string, sessionId: string): string | undefined {
  const short = insideHome(cwd, home);
  const expected = new Set([
    '--' + encodePath(cwd) + '--',
    ...(short === null ? [] : ['-' + encodePath(short)]),
  ]);
  const search = (dir: string) => {
    try {
      return readdirSync(dir, { withFileTypes: true }).find(item =>
        item.isFile() && (item.name === sessionId + '.jsonl' || item.name.endsWith('_' + sessionId + '.jsonl')));
    } catch {
      return undefined;
    }
  };
  for (const name of expected) {
    const dir = join(root, name);
    const item = search(dir);
    if (item) return join(dir, item.name);
  }
  try {
    for (const folder of readdirSync(root, { withFileTypes: true })) {
      if (!folder.isDirectory() || expected.has(folder.name)) continue;
      const dir = join(root, folder.name);
      const item = search(dir);
      if (item) return join(dir, item.name);
    }
  } catch {
    // A first-turn session may still be materializing.
  }
  return undefined;
}

function userText(data: unknown): string | undefined {
  const row = asObject(data);
  const message = asObject(row.message);
  if (row.type !== 'message' || message.role !== 'user') return undefined;
  return asString(message.content) ?? asList(message.content).map(asObject)
    .filter(part => part.type === 'text').map(part => asString(part.text) ?? '').join('');
}

class TranscriptReader {
  private offset = 0;
  private carry: Buffer = Buffer.alloc(0);
  private identity?: number;
  private headerRead = false;
  private matchingSession = false;
  private skipLine = false;
  private readonly seen = new Set<string>();
  private readonly buffer = Buffer.allocUnsafe(chunkLimit);

  constructor(readonly id: string, readonly cwd: string, readonly observe: (text: string) => void) {}

  private line(raw: Buffer): void {
    let row: unknown;
    try {
      row = JSON.parse(raw.toString('utf8'));
    } catch {
      return;
    }
    const entry = asObject(row);
    if (!this.headerRead) {
      if (entry.type !== 'session') return;
      this.headerRead = true;
      this.matchingSession = entry.id === this.id && (!entry.cwd || entry.cwd === this.cwd);
      return;
    }
    if (!this.matchingSession) return;
    const id = asString(entry.id);
    if (!id || this.seen.has(id)) return;
    const text = userText(row);
    if (text) {
      this.seen.add(id);
      this.observe(text);
    }
  }

  read(path: string): void {
    const stat = lstatSync(path);
    if (!stat.isFile()) return;
    if (this.identity !== stat.ino || stat.size < this.offset) {
      this.offset = 0;
      this.identity = stat.ino;
      this.carry = Buffer.alloc(0);
      this.headerRead = false;
      this.matchingSession = false;
      this.skipLine = false;
    }
    if (this.offset >= stat.size) return;
    const fd = openSync(path, 'r');
    try {
      while (this.offset < stat.size) {
        const count = readSync(fd, this.buffer, 0, Math.min(stat.size - this.offset, chunkLimit), this.offset);
        if (!count) break;
        this.offset += count;
        const chunk = this.buffer.subarray(0, count);
        let from = 0;
        for (let newline = chunk.indexOf(10, from); newline !== -1; newline = chunk.indexOf(10, from)) {
          const fragment = chunk.subarray(from, newline);
          if (!this.skipLine && this.carry.length + fragment.length <= maxLine) {
            this.line(this.carry.length ? Buffer.concat([this.carry, fragment]) : fragment);
          }
          this.carry = Buffer.alloc(0);
          this.skipLine = false;
          from = newline + 1;
        }
        const trailing = chunk.subarray(from);
        if (this.carry.length + trailing.length > maxLine) {
          this.carry = Buffer.alloc(0);
          this.skipLine = true;
        } else if (!this.skipLine && trailing.length) {
          this.carry = Buffer.concat([this.carry, trailing]);
        }
      }
    } finally {
      closeSync(fd);
    }
  }
}

export function observeOmpTranscript(session: AcpSession): () => void {
  const { cwd, env } = session.options;
  const home = env.HOME ?? env.USERPROFILE ?? homedir();
  const base = env.OMP_CODING_AGENT_DIR ?? join(home, '.omp', 'agent');
  const root = join(base, 'sessions');
  const reader = new TranscriptReader(session.id, cwd, text => session.observeUser(text));
  let path: string | undefined;
  const check = () => {
    try {
      path ??= findTranscript(root, cwd, home, session.id);
      if (path) reader.read(path);
    } catch (error) {
      if (error instanceof Error && 'code' in error && error.code === 'ENOENT') path = undefined;
    }
  };
  check();
  const timer = setInterval(check, 400);
  timer.unref();
  return () => {
    check();
    clearInterval(timer);
  };
}
