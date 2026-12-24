import fetchMock from 'fetch-mock';

import { uploadProjectFiles } from '../uploadProjectFiles';

const LIST_URL = 'http://test.jest/api/v1.0/projects/proj-1/attachments/';
const FILE = new File(['notes'], 'notes.txt', { type: 'text/plain' });

/** An upload to storage that answers with `status`. */
const stubStorage = (status: number) => {
  class StorageRequest extends EventTarget {
    readyState = 0;
    status = 0;
    open() {}
    setRequestHeader() {}
    send() {
      this.readyState = 4;
      this.status = status;
      this.dispatchEvent(new Event('readystatechange'));
    }
  }
  vi.stubGlobal('XMLHttpRequest', StorageRequest);
};

describe('uploadProjectFiles', () => {
  beforeEach(() => {
    fetchMock.restore();
    fetchMock.post(LIST_URL, {
      status: 201,
      body: { id: 'att-1', policy: 'http://storage.test/upload' },
    });
    fetchMock.delete(`${LIST_URL}att-1/`, 204);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('deletes the created file when the storage refuses the upload', async () => {
    stubStorage(500);

    await expect(uploadProjectFiles('proj-1', [FILE])).rejects.toThrow(
      'Failed to upload notes.txt',
    );

    expect(fetchMock.called(`${LIST_URL}att-1/`, 'DELETE')).toBe(true);
  });

  it.each([
    // The backend never got the request: the file would stay pending forever
    ['pending', true],
    // It did, only its answer was lost: the file is good, and may already have
    // replaced another
    ['analyzing', false],
    ['ready', false],
  ])(
    'after a failed finalization, a file still %s is deleted: %s',
    async (upload_state, deleted) => {
      stubStorage(200);
      fetchMock.post(`${LIST_URL}att-1/upload-ended/`, {
        throws: new TypeError('Failed to fetch'),
      });
      fetchMock.get(`${LIST_URL}att-1/`, { id: 'att-1', upload_state });

      await expect(uploadProjectFiles('proj-1', [FILE])).rejects.toThrow(
        'Failed to fetch',
      );

      expect(fetchMock.called(`${LIST_URL}att-1/`, 'DELETE')).toBe(deleted);
    },
  );

  it('keeps the file when its state is unknown after a failed finalization', async () => {
    stubStorage(200);
    fetchMock.post(`${LIST_URL}att-1/upload-ended/`, 500);
    fetchMock.get(`${LIST_URL}att-1/`, 500);

    await expect(uploadProjectFiles('proj-1', [FILE])).rejects.toThrow(
      'Failed to finalize upload for notes.txt',
    );

    expect(fetchMock.called(`${LIST_URL}att-1/`, 'DELETE')).toBe(false);
  });

  it('reports the upload failure even when the deletion fails too', async () => {
    stubStorage(500);
    fetchMock.delete(`${LIST_URL}att-1/`, 500, { overwriteRoutes: true });

    await expect(uploadProjectFiles('proj-1', [FILE])).rejects.toThrow(
      'Failed to upload notes.txt',
    );
  });

  it('keeps an uploaded file', async () => {
    stubStorage(200);
    fetchMock.post(`${LIST_URL}att-1/upload-ended/`, 200);

    await uploadProjectFiles('proj-1', [FILE]);

    expect(fetchMock.called(`${LIST_URL}att-1/`, 'DELETE')).toBe(false);
  });
});
