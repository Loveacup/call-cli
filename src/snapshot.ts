import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { lstatSync, readFileSync, readdirSync, readlinkSync, realpathSync } from 'node:fs';
import { isAbsolute, join, relative, resolve } from 'node:path';
import { CliError } from './guard.js';

export interface FileStamp {
  mtime: number;
  size: number;
  mode: number;
  digest?: string;
  digest_skipped?: 'size_limit';
}

export interface Snapshot {
  git_root?: string | null;
  head: string | null;
  index: string | null;
  dirty: string[];
  files: Record<string, FileStamp>;
  truncated?: boolean;
}

export const IGNORED_DIRECTORIES = new Set([
  '.git', 'node_modules', '.venv', 'venv', '__pycache__',
  'target', 'dist', 'build', '.next', '.nuxt', '.cache', '.turbo', 'coverage',
]);

const GIT_MAX_CONTENT_BYTES = 4 * 1024 * 1024;
const NONGIT_MAX_CONTENT_BYTES = 1 * 1024 * 1024;
const MAX_FILE_ENTRIES = 2000;
const DIFF_BUDGET_BYTES = 128 * 1024;

function git(cwd: string, args: string[], allowFailure = false): string | null {
  const result = spawnSync('git', ['--no-optional-locks', '-C', cwd, ...args], {
    encoding: 'utf8',
    maxBuffer: 64 * 1024 * 1024,
    timeout: 15000,
    stdio: ['ignore', 'pipe', 'ignore'],
    windowsHide: true,
  });
  if (result.status === 0) return result.stdout;
  if (allowFailure && !result.error) return null;
  throw new CliError('Git inspection failed: ' + args[0]);
}

function gitPaths(text: string): string[] {
  return text.split('\0').filter(Boolean);
}

function listFiles(cwd: string, maxFiles = MAX_FILE_ENTRIES): { paths: string[]; truncated: boolean } {
  const paths: string[] = [];
  const directories = [cwd];
  while (directories.length) {
    const current = directories.shift()!;
    for (const entry of readdirSync(current, { withFileTypes: true })) {
      if (IGNORED_DIRECTORIES.has(entry.name)) continue;
      const absolute = join(current, entry.name);
      if (entry.isDirectory()) {
        directories.push(absolute);
      } else if (entry.isFile() || entry.isSymbolicLink()) {
        if (paths.length >= maxFiles) return { paths, truncated: true };
        paths.push(relative(cwd, absolute).replaceAll('\\', '/'));
      }
    }
  }
  return { paths, truncated: false };
}

function hash(content: Buffer | string): string {
  return createHash('sha256').update(content).digest('hex');
}

export function fileStamps(
  cwd: string,
  paths: Iterable<string>,
  options: { content?: boolean; maxContentBytes?: number; maxEntries?: number } = {},
): Record<string, FileStamp> {
  const content = options.content ?? false;
  const maxContentBytes = options.maxContentBytes ?? NONGIT_MAX_CONTENT_BYTES;
  const maxEntries = options.maxEntries ?? MAX_FILE_ENTRIES;
  const files: Record<string, FileStamp> = Object.create(null) as Record<string, FileStamp>;
  let count = 0;
  for (const name of paths) {
    if (count >= maxEntries) break;
    const path = join(cwd, name);
    try {
      const stat = lstatSync(path);
      if (!stat.isFile() && !stat.isSymbolicLink()) continue;
      const stamp: FileStamp = { mtime: stat.mtimeMs, size: stat.size, mode: stat.mode };
      if (content) {
        if (stat.isSymbolicLink()) {
          stamp.digest = hash(readlinkSync(path));
        } else if (stat.size > maxContentBytes) {
          stamp.digest_skipped = 'size_limit';
        } else {
          stamp.digest = hash(readFileSync(path));
        }
      }
      files[name] = stamp;
      count++;
    } catch (error) {
      if (!(error instanceof Error) || !('code' in error) || error.code !== 'ENOENT') throw error;
    }
  }
  return files;
}

export function canonicalPath(target: string): string {
  try {
    return realpathSync.native(target);
  } catch {
    try {
      return realpathSync(target);
    } catch {
      return resolve(target);
    }
  }
}

export function gitRoot(cwd: string): string | null {
  const root = git(cwd, ['rev-parse', '--show-toplevel'], true)?.trimEnd();
  return root ? canonicalPath(root) : null;
}

export function workingStamps(cwd: string): Record<string, FileStamp> {
  return fileStamps(cwd, listFiles(cwd, MAX_FILE_ENTRIES).paths, { content: false, maxEntries: MAX_FILE_ENTRIES });
}

export function gitWorkingStamps(cwd: string, repoRoot: string): Record<string, FileStamp> {
  const raw = git(cwd, ['status', '--porcelain=v1', '--no-renames', '-z', '-uall', '--', '.'], true);
  if (raw === null) return workingStamps(cwd);
  const realCwd = canonicalPath(cwd);
  const realRoot = canonicalPath(repoRoot);
  const stamps: Record<string, FileStamp> = Object.create(null) as Record<string, FileStamp>;
  let count = 0;
  for (const line of gitPaths(raw)) {
    if (count >= MAX_FILE_ENTRIES) break;
    const repoPath = line.slice(3);
    if (!repoPath) continue;
    const relPath = relative(realCwd, join(realRoot, repoPath)).replaceAll('\\', '/');
    if (!relPath || isAbsolute(relPath) || relPath === '..' || relPath.startsWith('../')) continue;
    if (relPath.split('/').some(part => IGNORED_DIRECTORIES.has(part))) continue;
    try {
      const stat = lstatSync(join(realCwd, relPath));
      if (!stat.isFile() && !stat.isSymbolicLink()) continue;
      stamps[relPath] = { mtime: stat.mtimeMs, size: stat.size, mode: stat.mode };
      count++;
    } catch (error) {
      if (!(error instanceof Error) || !('code' in error) || error.code !== 'ENOENT') throw error;
      stamps[relPath] = { mtime: -1, size: -1, mode: 0 };
      count++;
    }
  }
  return stamps;
}

export function takeSnapshot(cwd: string): Snapshot {
  const root = gitRoot(cwd);
  if (!root) {
    const listed = listFiles(cwd, MAX_FILE_ENTRIES);
    const files = fileStamps(cwd, listed.paths, {
      content: true, maxContentBytes: NONGIT_MAX_CONTENT_BYTES, maxEntries: MAX_FILE_ENTRIES,
    });
    return { git_root: null, head: null, index: null, dirty: [], files, ...(listed.truncated ? { truncated: true } : {}) };
  }
  const head = git(root, ['rev-parse', '--verify', 'HEAD'], true)?.trimEnd() ?? null;
  const index = git(root, ['ls-files', '--stage', '-z'])!;
  const dirty = [...new Set(gitPaths(git(root, ['status', '--porcelain=v1', '--no-renames', '-z', '-uall'])!)
    .map(line => line.slice(3)))];
  const truncated = dirty.length > MAX_FILE_ENTRIES;
  const files = fileStamps(root, dirty.slice(0, MAX_FILE_ENTRIES), {
    content: true, maxContentBytes: GIT_MAX_CONTENT_BYTES, maxEntries: MAX_FILE_ENTRIES,
  });
  return {
    git_root: root,
    head,
    index: hash(index),
    dirty,
    files,
    ...(truncated ? { truncated: true } : {}),
  };
}

function stampChanged(a?: FileStamp, b?: FileStamp): boolean {
  if (!a || !b) return a !== b;
  if (a.mode !== b.mode) return true;
  if (a.digest !== undefined || b.digest !== undefined) {
    return a.digest !== b.digest || a.digest_skipped !== b.digest_skipped;
  }
  return a.mtime !== b.mtime || a.size !== b.size;
}

export function snapshotDiff(before: Snapshot, after: Snapshot, readonly: boolean, cwd?: string) {
  const names = new Set([...Object.keys(before.files), ...Object.keys(after.files)]);
  const modifiedSet = new Set<string>();
  for (const name of names) {
    if (stampChanged(before.files[name], after.files[name])) modifiedSet.add(name);
  }
  const beforeDirty = new Set(before.dirty);
  const afterDirty = new Set(after.dirty);
  for (const name of afterDirty) {
    if (!beforeDirty.has(name)) modifiedSet.add(name);
  }
  for (const name of beforeDirty) {
    if (!afterDirty.has(name)) modifiedSet.add(name);
  }
  const headChanged = before.head !== after.head;
  const indexChanged = before.index !== after.index;
  const root = after.git_root ?? before.git_root ?? (cwd ? gitRoot(cwd) : null);
  const addGitPaths = (args: string[]) => {
    if (!root) return;
    for (const path of gitPaths(git(root, args, true) ?? '')) modifiedSet.add(path);
  };
  if (headChanged && root) {
    if (before.head && after.head) addGitPaths(['diff', '--name-only', '-z', before.head, after.head, '--']);
    else if (!before.head && after.head) addGitPaths(['diff-tree', '--no-commit-id', '--name-only', '-r', '--root', '-z', after.head]);
    else if (before.head && !after.head) {
      addGitPaths(['diff', '--cached', '--name-only', '-z']);
      addGitPaths(['diff', '--name-only', '-z']);
    }
  }
  if (indexChanged) {
    for (const name of new Set([...before.dirty, ...after.dirty])) modifiedSet.add(name);
    addGitPaths(['diff', '--cached', '--name-only', '-z']);
  }
  const modified = [...modifiedSet].sort();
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

function truncateUtf8Bytes(text: string, maxBytes: number): string {
  if (maxBytes <= 0) return '';
  const buffer = Buffer.from(text, 'utf8');
  if (buffer.length <= maxBytes) return text;
  let end = maxBytes;
  while (end > 0 && (buffer[end] & 0xc0) === 0x80) end--;
  return buffer.subarray(0, end).toString('utf8');
}

function formatTruncationNotice(omitted: string[]): string {
  if (!omitted.length) return '';
  const unique = [...new Set(omitted)];
  const shown: string[] = [];
  let bytes = 0;
  for (const name of unique) {
    const item = JSON.stringify(name);
    const added = (shown.length ? 2 : 0) + Buffer.byteLength(item);
    if (shown.length >= 30 || bytes + added > 2048) break;
    shown.push(item);
    bytes += added;
  }
  const rest = unique.length - shown.length;
  const suffix = rest > 0 ? ' (+' + rest + ' more)' : '';
  return '\n\n[TRUNCATED: Review payload exceeded 128 KiB. Omitted or truncated files: ' +
    shown.join(', ') + suffix + '. Inspect omitted files directly using native read tools.]';
}

export function collectGitDiff(cwd: string, ref: string): string {
  const root = gitRoot(cwd);
  if (!root) throw new CliError('Review diff requires a Git working tree');
  const revision = git(root, ['rev-parse', '--verify', '--end-of-options', ref + '^{commit}'], true)?.trimEnd();
  if (!revision) throw new CliError('Review base is not a commit');
  const tracked = git(root, ['diff', '--no-ext-diff', '--no-textconv', revision, '--', '.'])!;
  const names = gitPaths(git(root, ['ls-files', '--others', '--exclude-standard', '-z'])!);

  interface UntrackedEntry {
    name: string;
    size: number;
    kind: 'file' | 'binary' | 'symlink';
    part?: string;
  }

  const entries: UntrackedEntry[] = [];
  for (const name of names) {
    const path = join(root, name);
    let stat;
    try {
      stat = lstatSync(path);
    } catch (error) {
      if (error instanceof Error && 'code' in error && error.code === 'ENOENT') continue;
      throw error;
    }
    if (!stat.isFile()) {
      if (stat.isSymbolicLink()) {
        entries.push({
          name,
          size: stat.size,
          kind: 'symlink',
          part: '\nUntracked symlink ' + JSON.stringify(name) + ' → ' + JSON.stringify(readlinkSync(path)),
        });
      }
      continue;
    }
    if (stat.size > DIFF_BUDGET_BYTES) {
      entries.push({ name, size: stat.size, kind: 'file' });
      continue;
    }
    const contents = readFileSync(path);
    if (contents.includes(0)) {
      entries.push({
        name,
        size: stat.size,
        kind: 'binary',
        part: '\nUntracked binary file ' + JSON.stringify(name) + ' (' + stat.size + ' bytes)',
      });
    } else {
      entries.push({
        name,
        size: stat.size,
        kind: 'file',
        part: '\nUntracked file ' + JSON.stringify(name) + '\n' + contents.toString('utf8'),
      });
    }
  }

  if (entries.every(entry => entry.part !== undefined)) {
    const full = tracked + entries.map(entry => entry.part!).join('\n');
    if (Buffer.byteLength(full) <= DIFF_BUDGET_BYTES) return full;
  }

  const statText = (git(root, ['diff', '--stat', revision, '--', '.'], true) ?? '').trimEnd();
  const trackedNames = gitPaths(git(root, ['diff', '--name-only', '-z', revision, '--', '.'], true) ?? '');
  const headerSections = ['[Review diff degraded: exceeded 128 KiB budget]'];
  if (statText) headerSections.push('Git diff --stat:\n' + statText);
  if (entries.length) {
    const summary = entries.map(entry => '- ' + JSON.stringify(entry.name) + ' (' + entry.size + ' bytes' +
      (entry.kind !== 'file' ? ', ' + entry.kind : '') + ')').join('\n');
    headerSections.push('Untracked files (' + entries.length + '):\n' + summary);
  }
  const reserveNoticeBytes = 2500;
  let header = headerSections.join('\n\n') + '\n\n';
  if (Buffer.byteLength(header) > DIFF_BUDGET_BYTES - reserveNoticeBytes) {
    header = truncateUtf8Bytes(header, Math.max(0, DIFF_BUDGET_BYTES - reserveNoticeBytes - 2)) + '\n\n';
  }
  let remaining = Math.max(0, DIFF_BUDGET_BYTES - Buffer.byteLength(header) - reserveNoticeBytes);
  let body = '';
  const omitted: string[] = [];

  if (tracked) {
    const trackedBytes = Buffer.byteLength(tracked);
    if (trackedBytes <= remaining) {
      body += tracked;
      remaining -= trackedBytes;
    } else {
      const slice = truncateUtf8Bytes(tracked, remaining);
      body += slice;
      remaining = 0;
      omitted.push(...(trackedNames.length ? trackedNames : ['<tracked diff>']));
    }
  }

  for (const entry of entries) {
    const piece = entry.part === undefined ? undefined : (body ? '\n' + entry.part : entry.part);
    if (piece !== undefined && Buffer.byteLength(piece) <= remaining) {
      body += piece;
      remaining -= Buffer.byteLength(piece);
    } else {
      omitted.push(entry.name);
    }
  }

  const notice = formatTruncationNotice(omitted);
  const maxBodyBytes = Math.max(0, DIFF_BUDGET_BYTES - Buffer.byteLength(header) - Buffer.byteLength(notice));
  if (Buffer.byteLength(body) > maxBodyBytes) {
    body = truncateUtf8Bytes(body, maxBodyBytes);
  }
  return header + body + notice;
}
