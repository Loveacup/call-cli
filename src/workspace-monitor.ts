import { lstatSync, watch, type FSWatcher } from 'node:fs';
import { isAbsolute, join, normalize, relative } from 'node:path';
import { gitRoot, gitWorkingStamps, IGNORED_DIRECTORIES, workingStamps, type FileStamp } from './snapshot.js';
import type { RuntimeEvent } from './types.js';

type Stamps = Record<string, FileStamp>;

function changed(a?: FileStamp, b?: FileStamp): boolean {
  return a?.mtime !== b?.mtime || a?.size !== b?.size || a?.mode !== b?.mode;
}

function missing(error: unknown): boolean {
  return error instanceof Error && 'code' in error && (error.code === 'ENOENT' || error.code === 'ENOTDIR');
}

function trackedPath(root: string, name: string): string | null {
  const item = relative(root, join(root, normalize(name))).replaceAll('\\', '/');
  if (!item || isAbsolute(item) || item === '..' || item.startsWith('../')) return null;
  if (item.split('/').some(part => IGNORED_DIRECTORIES.has(part))) return null;
  return item;
}

interface MonitorOptions {
  sampleEveryMs?: number;
  debounceMs?: number;
  onError?: (error: unknown) => void;
}

/**
 * Watch path-level updates where the host supports them. Periodic metadata
 * reconciliation catches coalesced notifications, directory moves and file
 * creation on filesystems without a recursive event stream.
 */
export class WorkspaceMonitor {
  private known: Stamps;
  private readonly dirty = new Set<string>();
  private readonly gitRepoRoot: string | null;
  private readonly sampleEveryMs: number;
  private readonly debounceMs: number;
  private readonly report: (error: unknown) => void;
  private watcher?: FSWatcher;
  private sampling?: ReturnType<typeof setInterval>;
  private batch?: ReturnType<typeof setTimeout>;
  private fullScan = false;
  private closed = false;

  constructor(readonly root: string, readonly observe: (event: RuntimeEvent) => void, options: MonitorOptions = {}) {
    this.gitRepoRoot = gitRoot(root);
    this.sampleEveryMs = options.sampleEveryMs ?? (this.gitRepoRoot ? 3000 : 1500);
    this.debounceMs = options.debounceMs ?? 70;
    this.report = options.onError ?? (() => {});
    this.known = this.snapshot();
  }

  private snapshot(): Stamps {
    return this.gitRepoRoot ? gitWorkingStamps(this.root, this.gitRepoRoot) : workingStamps(this.root);
  }

  start(): void {
    if (this.closed || this.sampling) return;
    this.sampling = setInterval(() => this.reconcile(), this.sampleEveryMs);
    this.sampling.unref();
    try {
      this.watcher = watch(this.root, { recursive: true, persistent: false }, (event, name) => {
        if (this.closed) return;
        if (name) {
          const path = trackedPath(this.root, name);
          if (!path) return;
          this.dirty.add(path);
        } else this.fullScan = true;
        if (event === 'rename') this.fullScan = true;
        this.schedule();
      });
      this.watcher.on('error', error => {
        this.watcher?.close();
        this.watcher = undefined;
        this.report(error);
      });
    } catch (error) {
      this.report(error);
    }
  }

  private schedule(): void {
    if (this.batch) return;
    this.batch = setTimeout(() => {
      this.batch = undefined;
      this.flush();
    }, this.debounceMs);
    this.batch.unref();
  }

  private observeChange(name: string, ts: number): void {
    this.observe({ kind: 'cwd_write', ts, target: name });
  }

  private readOne(name: string, ts: number): void {
    let stamp: FileStamp | undefined;
    try {
      const stat = lstatSync(join(this.root, name));
      if (stat.isDirectory()) {
        this.fullScan = true;
        return;
      }
      if (stat.isFile() || stat.isSymbolicLink()) {
        stamp = { mtime: stat.mtimeMs, size: stat.size, mode: stat.mode };
      }
    } catch (error) {
      if (!missing(error)) {
        this.report(error);
        return;
      }
    }
    if (changed(this.known[name], stamp)) this.observeChange(name, ts);
    if (stamp) this.known[name] = stamp;
    else delete this.known[name];
  }

  flush(): void {
    if (this.closed) return;
    if (this.gitRepoRoot || this.fullScan) {
      this.reconcile();
      return;
    }
    const ts = Date.now();
    for (const name of this.dirty) this.readOne(name, ts);
    this.dirty.clear();
    if (this.fullScan) this.reconcile();
  }

  reconcile(): void {
    if (this.closed) return;
    let next: Stamps;
    try {
      next = this.snapshot();
    } catch (error) {
      this.report(error);
      return;
    }
    const ts = Date.now();
    for (const name of new Set([...Object.keys(this.known), ...Object.keys(next)])) {
      if (changed(this.known[name], next[name])) this.observeChange(name, ts);
    }
    this.known = next;
    this.fullScan = false;
    this.dirty.clear();
  }

  close(): void {
    if (this.closed) return;
    try {
      this.reconcile();
    } finally {
      this.closed = true;
      this.watcher?.close();
      clearInterval(this.sampling);
      clearTimeout(this.batch);
      this.dirty.clear();
    }
  }
}
