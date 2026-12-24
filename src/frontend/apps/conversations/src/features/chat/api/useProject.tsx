import { useQuery } from '@tanstack/react-query';

import { APIError, errorCauses, fetchAPI } from '@/api';
import { ChatProject } from '@/features/chat/types';

import { KEY_LIST_PROJECT } from './useProjects';

export const projectQueryKey = (projectId?: string) => [
  KEY_LIST_PROJECT,
  'detail',
  projectId,
];

export const getProject = async (projectId: string): Promise<ChatProject> => {
  const response = await fetchAPI(`projects/${projectId}/`);
  if (!response.ok) {
    throw new APIError(
      'Failed to get the project',
      await errorCauses(response),
    );
  }
  return response.json() as Promise<ChatProject>;
};

/**
 * A project the user has access to; a 404 means no access (or no project).
 *
 * Always loaded again on mount: another member may have changed it.
 */
export const useProject = (projectId?: string) =>
  useQuery<ChatProject, APIError>({
    queryKey: projectQueryKey(projectId),
    queryFn: () => getProject(projectId as string),
    enabled: !!projectId,
    refetchOnMount: 'always',
    retry: false,
  });
