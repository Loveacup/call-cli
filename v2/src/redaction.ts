const replacement = '[REDACTED]';

interface Node {
  next: Map<string, Node>;
  terminal: boolean;
}

function node(): Node {
  return { next: new Map(), terminal: false };
}

/**
 * A provider can split a credential around event boundaries. Hold only text
 * that could still complete a credential and emit the rest immediately.
 */
export class Redactor {
  private readonly root = node();
  private pending = '';

  constructor(values: Iterable<string>) {
    for (const value of values) {
      if (!value) continue;
      let position = this.root;
      for (const character of value) {
        let next = position.next.get(character);
        if (!next) {
          next = node();
          position.next.set(character, next);
        }
        position = next;
      }
      position.terminal = true;
    }
  }

  private filter(text: string, complete: boolean): { text: string; pending: string } {
    if (!this.root.next.size || !text) return { text, pending: '' };
    const characters = [...text];
    const safe: string[] = [];
    let offset = 0;
    while (offset < characters.length) {
      let cursor = this.root;
      let index = offset;
      let matchAt = -1;
      while (index < characters.length) {
        const next = cursor.next.get(characters[index]);
        if (!next) break;
        cursor = next;
        index++;
        if (cursor.terminal) matchAt = index;
      }
      if (!complete && index === characters.length && cursor.next.size > 0) {
        return { text: safe.join(''), pending: characters.slice(offset).join('') };
      }
      if (matchAt >= 0) {
        safe.push(replacement);
        offset = matchAt;
      } else {
        safe.push(characters[offset++]);
      }
    }
    return { text: safe.join(''), pending: '' };
  }

  clean(value: string): string {
    return this.filter(value, true).text;
  }

  push(value: string): string {
    const result = this.filter(this.pending + value, false);
    this.pending = result.pending;
    return result.text;
  }

  end(): string {
    const result = this.filter(this.pending, true);
    this.pending = '';
    return result.text;
  }
}
