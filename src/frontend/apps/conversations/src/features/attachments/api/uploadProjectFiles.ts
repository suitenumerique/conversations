import { baseApiUrl, fetchAPI, getCSRFToken } from '@/api';

import { ConversationAttachment } from '../types';
import { getUploadContentType } from '../utils/fileTypes';

interface BackendUploadResponse {
  key: string;
}

const createProjectAttachment = async (
  projectId: string,
  file: File,
  replaceId?: string,
): Promise<ConversationAttachment> => {
  const uploadPath = replaceId ? `${replaceId}/replace/` : '';
  const response = await fetchAPI(
    `projects/${projectId}/attachments/${uploadPath}`,
    {
      method: 'POST',
      body: JSON.stringify({
        content_type: getUploadContentType(file),
        file_name: file.name,
        size: file.size,
      }),
    },
  );

  if (!response.ok) {
    throw new Error(`Failed to create attachment for ${file.name}`);
  }

  return response.json() as Promise<ConversationAttachment>;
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
  replaceId?: string,
): Promise<BackendUploadResponse> =>
  new Promise((resolve, reject) => {
    const formData = new FormData();
    formData.append('file', file);
    formData.append('file_name', file.name);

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

    const uploadPath = replaceId ? `${replaceId}/replace/` : 'backend-upload/';
    const apiUrl = `${baseApiUrl('1.0')}projects/${projectId}/attachments/${uploadPath}`;
    xhr.open('POST', apiUrl);
    xhr.withCredentials = true;
    if (csrfToken) {
      xhr.setRequestHeader('X-CSRFToken', csrfToken);
    }
    xhr.send(formData);
  });

const uploadWithPolicy = async (
  projectId: string,
  file: File,
  replaceId?: string,
) => {
  const attachment = await createProjectAttachment(projectId, file, replaceId);
  const attachmentPath = `projects/${projectId}/attachments/${attachment.id}/`;
  try {
    if (!attachment.policy) throw new Error('No policy found');
    await uploadToPresignedUrl(attachment.policy, file);
    const response = await fetchAPI(`${attachmentPath}upload-ended/`, {
      method: 'POST',
    });
    if (!response.ok)
      throw new Error(`Failed to finalize upload for ${file.name}`);
  } catch (error) {
    if (replaceId) {
      const cancel = `${attachmentPath}cancel-replacement/`;
      await fetchAPI(cancel, { method: 'POST' }).catch(() => undefined);
    }
    throw error;
  }
};

export const replaceProjectFile = async (
  projectId: string,
  attachmentId: string,
  file: File,
  uploadMode?: string,
): Promise<void> => {
  if (uploadMode === 'backend_to_s3') {
    await uploadToBackend(projectId, file, attachmentId);
  } else {
    await uploadWithPolicy(projectId, file, attachmentId);
  }
};

/**
 * Upload files to a project. Supports both presigned URL and backend_to_s3 modes.
 */
export const uploadProjectFiles = async (
  projectId: string,
  files: File[],
  uploadMode?: string,
): Promise<void> => {
  for (const file of files) {
    if (uploadMode === 'backend_to_s3') {
      await uploadToBackend(projectId, file);
    } else {
      await uploadWithPolicy(projectId, file);
    }
  }
};
