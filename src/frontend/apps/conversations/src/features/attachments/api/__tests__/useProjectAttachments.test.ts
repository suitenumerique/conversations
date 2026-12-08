import { ProjectAttachment, isSettling } from '../useProjectAttachments';

const attachment = (fields: Partial<ProjectAttachment>): ProjectAttachment => ({
  id: 'att-1',
  key: 'proj-1/attachments/att-1.txt',
  content_type: 'text/plain',
  file_name: 'notes.txt',
  size: 12,
  upload_state: 'ready',
  index_state: 'indexed',
  content_hash: '',
  replaces: null,
  url: null,
  ...fields,
});

describe('isSettling', () => {
  it('is false once every file is ready', () => {
    expect(isSettling([attachment({})])).toBe(false);
  });

  it('is true while a file is analyzed or indexed', () => {
    expect(isSettling([attachment({ upload_state: 'analyzing' })])).toBe(true);
    expect(isSettling([attachment({ index_state: 'indexing' })])).toBe(true);
  });

  it('is true while a usable replacement waits for its old file to go', () => {
    const old = attachment({ id: 'old' });
    const replacement = attachment({ id: 'new', replaces: 'old' });

    expect(isSettling([old, replacement])).toBe(true);
    expect(isSettling([replacement])).toBe(false);
  });

  it('is false for a replacement that failed: the old file stays', () => {
    const old = attachment({ id: 'old' });

    expect(
      isSettling([
        old,
        attachment({ id: 'new', replaces: 'old', index_state: 'failed' }),
      ]),
    ).toBe(false);
    expect(
      isSettling([
        old,
        attachment({
          id: 'new',
          replaces: 'old',
          upload_state: 'suspicious',
          index_state: 'not_indexed',
        }),
      ]),
    ).toBe(false);
  });
});
