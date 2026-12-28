import fetchMock from 'fetch-mock';

import { uploadProjectFiles } from '../uploadProjectFiles';

const LIST_URL = 'http://test.jest/api/v1.0/projects/proj-1/attachments/';
const CANCEL_URL = `${LIST_URL}att-1/cancel-upload/`;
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
    fetchMock.post(CANCEL_URL, 204);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('cancels the created file when the storage refuses the upload', async () => {
    stubStorage(500);

    await expect(uploadProjectFiles('proj-1', [FILE])).rejects.toThrow(
      'Failed to upload notes.txt',
    );

    expect(fetchMock.called(CANCEL_URL)).toBe(true);
  });

  it('leaves it to the backend to keep or delete a file after a failed finalization', async () => {
    // Its answer was lost: only the backend knows whether it accepted the file,
    // which may then have replaced another
    stubStorage(200);
    fetchMock.post(`${LIST_URL}att-1/upload-ended/`, {
      throws: new TypeError('Failed to fetch'),
    });
    fetchMock.post(CANCEL_URL, 400, { overwriteRoutes: true });

    await expect(uploadProjectFiles('proj-1', [FILE])).rejects.toThrow(
      'Failed to fetch',
    );

    expect(fetchMock.called(CANCEL_URL)).toBe(true);
    expect(fetchMock.called(`${LIST_URL}att-1/`, 'DELETE')).toBe(false);
  });

  it('reports the upload failure even when the cancellation fails too', async () => {
    stubStorage(500);
    fetchMock.post(CANCEL_URL, 500, { overwriteRoutes: true });

    await expect(uploadProjectFiles('proj-1', [FILE])).rejects.toThrow(
      'Failed to upload notes.txt',
    );
  });

  it('keeps an uploaded file', async () => {
    stubStorage(200);
    fetchMock.post(`${LIST_URL}att-1/upload-ended/`, 200);

    await uploadProjectFiles('proj-1', [FILE]);

    expect(fetchMock.called(CANCEL_URL)).toBe(false);
  });
});
