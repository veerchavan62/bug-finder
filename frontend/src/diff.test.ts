import { describe, expect, it } from 'vitest';
import { formatDiff } from './diff';

describe('diff display', () => {
  it('marks additions, removals, and hunk headers', () => {
    expect(formatDiff('@@ -1 +1 @@\n-old\n+new').map(line => line.kind))
      .toEqual(['meta', 'remove', 'add']);
  });
});
