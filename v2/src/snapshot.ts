import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { lstatSync, readFileSync, readdirSync, readlinkSync } from 'node:fs';
import { join, relative } from 'node:path';
import { CliError } from './guard.js';

export interface FileStamp {
  mtime: number;
  size: number;
  mode: number;
  digest?: string;
}

export interface Snapshot {
  head: string | null;
  index: string | null;
  dirty: string[];
  files: Record<string, FileStamp>;
}

const ignored = new Set(['.git', 'node_modules', '.venv', '__pycache__']);

function git(cwd: string, args: string[], allowFailure = false): string | null {
  const result = spawnSync('git', ['--no-optional-locks', '-C', cwd, ...args], {
    encoding: 'utf8',
    maxBuffer: 16 * 1024 * 1024,
    timeout: 15000,
    stdio: ['ignore', 'pipe', 'ignore'],
  });
  if (result.status === 0) return result.stdout;
  if (allowFailure && !result.error) return null;
  throw new CliError('Git inspection failed: ' + args[0]);
}

function gitPaths(text: string): string[] {
  return text.split('\0').filter(Boolean);
}

function listFiles(cwd: string): string[] {
  const files: string[] = [];
  const directories = [cwd];
  for (const current of directories) {
    for (const entry of readdirSync(current, { withFileTypes: true })) {
      if (ignored.has(entry.name)) continue;
      const absolute = join(current, entry.name);
      if (entry.isDirectory()) directories.push(absolute);
      else if (entry.isFile() || entry.isSymbolicLink()) files.push(relative(cwd, absolute));
    }
  }
  return files;
}

function hash(content: Buffer | string): string {
  return createHash('sha256').update(content).digest('hex');
}

export function fileStamps(cwd: string, paths: Iterable<string>, content = false): Record<string, FileStamp> {
  const files: Record<string, FileStamp> = Object.create(null) as Record<string, FileStamp>;
  for (const name of paths) {
    const path = join(cwd, name);
    try {
      const stat = lstatSync(path);
      if (!stat.isFile() && !stat.isSymbolicLink()) continue;
      const stamp: FileStamp = { mtime: stat.mtimeMs, size: stat.size, mode: stat.mode };
      if (content) stamp.digest = hash(stat.isSymbolicLink() ? readlinkSync(path) : readFileSync(path));
      files[name] = stamp;
    } catch (error) {
      if (!(error instanceof Error) || !('code' in error) || error.code !== 'ENOENT') throw error;
    }
  }
  return files;
}

function gitRoot(cwd: string): string | null {
  return git(cwd, ['rev-parse', '--show-toplevel'], true)?.trimEnd() ?? null;
}

export function workingStamps(cwd: string): Record<string, FileStamp> {
  return fileStamps(cwd, listFiles(cwd));
}

export function takeSnapshot(cwd: string): Snapshot {
  const root = gitRoot(cwd);
  if (!root) return { head: null, index: null, dirty: [], files: fileStamps(cwd, listFiles(cwd), true) };
  const head = git(root, ['rev-parse', '--verify', 'HEAD'], true)?.trimEnd() ?? null;
  const index = git(root, ['ls-files', '--stage', '-z'])!;
  const dirty = gitPaths(git(root, ['status', '--porcelain=v1', '--no-renames', '-z', '-uall'])!)
    .map(line => line.slice(3));
  return {
    head,
    index: hash(index),
    dirty,
    files: fileStamps(root, listFiles(root), true),
  };
}

export function snapshotDiff(before: Snapshot, after: Snapshot, readonly: boolean) {
  const names = new Set([...Object.keys(before.files), ...Object.keys(after.files)]);
  const modified = [...names].filter(name => {
    const a = before.files[name];
    const b = after.files[name];
    return a?.digest !== b?.digest || a?.mode !== b?.mode;
  });
  const headChanged = before.head !== after.head;
  const indexChanged = before.index !== after.index;
  if (indexChanged) {
    for (const name of new Set([...before.dirty, ...after.dirty])) {
      if (!modified.includes(name)) modified.push(name);
    }
  }
  modified.sort();
  const violations = readonly ? [...modified] : [];
  if (readonly && headChanged) violations.push('.git/HEAD');
  if (readonly && indexChanged && !modified.length) violations.push('.git/index');
  return {
    head_changed: headChanged,
    index_changed: indexChanged,
    readonly_violation_files: violations,
    modified_files: modified,
    git: {
      before_head: before.head,
      after_head: after.head,
      before_dirty: before.dirty,
      after_dirty: after.dirty,
    },
  };
}

export function collectGitDiff(cwd: string, ref: string): string {
  const root = gitRoot(cwd);
  if (!root) throw new CliError('Review diff requires a Git working tree');
  const revision = git(root, ['rev-parse', '--verify', '--end-of-options', ref + '^{commit}'], true)?.trimEnd();
  if (!revision) throw new CliError('Review base is not a commit');
  const tracked = git(root, ['diff', '--no-ext-diff', '--no-textconv', revision, '--', '.'])!;
  const names = gitPaths(git(root, ['ls-files', '--others', '--exclude-standard', '-z'])!);
  let remaining = 128 * 1024 - Buffer.byteLength(tracked);
  if (remaining < 0) throw new CliError('Review diff exceeds 128 KiB');
  const untracked: string[] = [];
  for (const name of names) {
    const path = join(root, name);
    const stat = lstatSync(path);
    if (!stat.isFile()) {
      if (stat.isSymbolicLink()) {
        const part = '\nUntracked symlink ' + JSON.stringify(name) + ' → ' + JSON.stringify(readlinkSync(path));
        remaining -= Buffer.byteLength(part);
        if (remaining < 0) throw new CliError('Review input exceeds 128 KiB');
        untracked.push(part);
      }
      continue;
    }
    if (stat.size > remaining) throw new CliError('Untracked review input exceeds 128 KiB');
    const contents = readFileSync(path);
    if (contents.includes(0)) {
      const part = '\nUntracked binary file ' + JSON.stringify(name) + ' (' + stat.size + ' bytes)';
      remaining -= Buffer.byteLength(part);
      if (remaining < 0) throw new CliError('Review input exceeds 128 KiB');
      untracked.push(part);
      continue;
    }
    const part = '\nUntracked file ' + JSON.stringify(name) + '\n' + contents.toString('utf8');
    remaining -= Buffer.byteLength(part);
    if (remaining < 0) throw new CliError('Review input exceeds 128 KiB');
    untracked.push(part);
  }
  return tracked + untracked.join('\n');
}
