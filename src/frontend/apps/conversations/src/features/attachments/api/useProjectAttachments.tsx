import { useQuery } from '@tanstack/react-query';

import { fetchAPI } from '@/api';

export const KEY_PROJECT_ATTACHMENTS = 'project-attachments';

export interface ProjectAttachment {
  id: string;
  key: string;
  content_type: string;
  file_name: string;
  size: number | null;
  upload_state: string;
  index_state: string;
  // SHA-256 of the file, empty for files uploaded before it was stored
  content_hash: string;
  // Id of the file this upload replaces: the backend deletes that one once
  // this one is usable
  replaces: string | null;
  url: string | null;
}

/**
 * Whether the list is about to change on its own: a file is being analyzed or
 * indexed, or a usable replacement still has its old file listed.
 */
export const isSettling = (attachments: ProjectAttachment[]): boolean => {
  const ids = new Set(attachments.map((a) => a.id));
  return attachments.some(
    (a) =>
      a.upload_state === 'analyzing' ||
      a.index_state === 'indexing' ||
      (a.replaces !== null &&
        ids.has(a.replaces) &&
        a.upload_state === 'ready' &&
        a.index_state !== 'failed'),
  );
};

const getProjectAttachments = async (
  projectId: string,
): Promise<ProjectAttachment[]> => {
  const response = await fetchAPI(`projects/${projectId}/attachments/`);

  if (!response.ok) {
    throw new Error('Failed to fetch project attachments');
  }

  return response.json() as Promise<ProjectAttachment[]>;
};

export const useProjectAttachments = (projectId?: string) => {
  return useQuery<ProjectAttachment[]>({
    queryKey: [KEY_PROJECT_ATTACHMENTS, projectId],
    queryFn: () => getProjectAttachments(projectId as string),
    enabled: !!projectId,
    // Poll until the files settle, so the banner clears and a replaced file
    // goes away on their own.
    refetchInterval: (query) =>
      query.state.data && isSettling(query.state.data) ? 3000 : false,
  });
};
