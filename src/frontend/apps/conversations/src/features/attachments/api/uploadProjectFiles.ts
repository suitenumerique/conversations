import { baseApiUrl, fetchAPI, getCSRFToken } from '@/api';

import { ConversationAttachment } from '../types';
import { getUploadContentType } from '../utils/fileTypes';

import { deleteProjectAttachment } from './useDeleteProjectAttachment';

interface BackendUploadResponse {
  key: string;
}

const createProjectAttachment = async (
  projectId: string,
  file: File,
  replaces?: string,
): Promise<ConversationAttachment> => {
  const response = await fetchAPI(`projects/${projectId}/attachments/`, {
    method: 'POST',
    body: JSON.stringify({
      content_type: getUploadContentType(file),
      file_name: file.name,
      size: file.size,
      ...(replaces ? { replaces } : {}),
    }),
  });

  if (!response.ok) {
    throw new Error(`Failed to create attachment for ${file.name}`);
  }

  return response.json() as Promise<ConversationAttachment>;
};

/** Whether the backend still waits for the bytes of a file; false if unknown. */
const isStillPending = async (
  projectId: string,
  attachmentId: string,
): Promise<boolean> => {
  try {
    const response = await fetchAPI(
      `projects/${projectId}/attachments/${attachmentId}/`,
    );
    if (!response.ok) {
      return false;
    }
    const { upload_state } = (await response.json()) as {
      upload_state: string;
    };
    return upload_state === 'pending';
  } catch {
    return false;
  }
};

const uploadToPresignedUrl = (url: string, file: File): Promise<void> =>
  new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('PUT', url);
    xhr.setRequestHeader('X-amz-acl', 'private');
    xhr.setRequestHeader('Content-Type', getUploadContentType(file));

    xhr.addEventListener('error', reject);
    xhr.addEventListener('abort', reject);
    xhr.addEventListener('readystatechange', () => {
      if (xhr.readyState === 4) {
        if (xhr.status === 200) {
          return resolve();
        }
        reject(new Error(`Failed to upload ${file.name}`));
      }
    });

    xhr.send(file);
  });

const uploadToBackend = (
  projectId: string,
  file: File,
  replaces?: string,
): Promise<BackendUploadResponse> =>
  new Promise((resolve, reject) => {
    const formData = new FormData();
    formData.append('file', file);
    formData.append('file_name', file.name);
    if (replaces) {
      formData.append('replaces', replaces);
    }

    const xhr = new XMLHttpRequest();
    const csrfToken = getCSRFToken();

    xhr.addEventListener('error', reject);
    xhr.addEventListener('abort', reject);
    xhr.addEventListener('readystatechange', () => {
      if (xhr.readyState === 4) {
        if (xhr.status === 201) {
          try {
            return resolve(
              JSON.parse(xhr.responseText) as BackendUploadResponse,
            );
          } catch {
            return reject(new Error('Failed to parse server response'));
          }
        }
        reject(new Error(`Failed to upload ${file.name} to backend`));
      }
    });

    const apiUrl = `${baseApiUrl('1.0')}projects/${projectId}/attachments/backend-upload/`;
    xhr.open('POST', apiUrl);
    xhr.withCredentials = true;
    if (csrfToken) {
      xhr.setRequestHeader('X-CSRFToken', csrfToken);
    }
    xhr.send(formData);
  });

/**
 * Upload files to a project. Supports both presigned URL and backend_to_s3 modes.
 *
 * With presigned URLs, the file is created before its bytes are sent: when the
 * upload then fails, it is deleted, or it would stay pending forever.
 *
 * With `replaces`, the id of a project file, the backend deletes that file
 * once the uploaded one is usable (scanned, and indexed if it can be).
 */
export const uploadProjectFiles = async (
  projectId: string,
  files: File[],
  uploadMode?: string,
  replaces?: string,
): Promise<void> => {
  for (const file of files) {
    if (uploadMode === 'backend_to_s3') {
      await uploadToBackend(projectId, file, replaces);
    } else {
      const attachment = await createProjectAttachment(
        projectId,
        file,
        replaces,
      );
      let isFinalizing = false;
      try {
        if (!attachment.policy) {
          throw new Error('No policy found');
        }
        await uploadToPresignedUrl(attachment.policy, file);
        isFinalizing = true;
        const resp = await fetchAPI(
          `projects/${projectId}/attachments/${attachment.id}/upload-ended/`,
          { method: 'POST' },
        );
        if (!resp.ok) {
          throw new Error(`Failed to finalize upload for ${file.name}`);
        }
      } catch (error) {
        // The backend may have accepted the file although its answer was lost,
        // and already deleted the one it replaces: only delete a pending file
        if (!isFinalizing || (await isStillPending(projectId, attachment.id))) {
          // Best effort: the upload failure is the one to report
          await deleteProjectAttachment({
            projectId,
            attachmentId: attachment.id,
          }).catch(() => undefined);
        }
        throw error;
      }
    }
  }
};
