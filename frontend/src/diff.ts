export type DiffLine = { kind: 'add' | 'remove' | 'context' | 'meta'; text: string };

export function formatDiff(diff: string): DiffLine[] {
  return diff.split('\n').map(text => ({
    kind: text.startsWith('+++') || text.startsWith('---') || text.startsWith('@@') || text.startsWith('diff --git')
      ? 'meta'
      : text.startsWith('+') ? 'add' : text.startsWith('-') ? 'remove' : 'context',
    text,
  }));
}
