import {
  keepPreviousData,
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query';

import { APIError, APIList, errorCauses, fetchAPI } from '@/api';
import { ProjectRole } from '@/features/chat/types';

import { KEY_LIST_PROJECT } from './useProjects';

export interface ShareUser {
  id: string;
  full_name: string;
  email: string;
}

interface ShareAbilities {
  destroy: boolean;
  update: boolean;
  partial_update: boolean;
  set_role_to: ProjectRole[];
}

export interface ProjectAccess {
  id: string;
  role: ProjectRole;
  user: ShareUser;
  abilities: ShareAbilities;
}

export interface ProjectInvitation {
  id: string;
  email: string;
  role: ProjectRole;
  created_at: string;
  is_expired: boolean;
  abilities: ShareAbilities;
}

// One page holds everyone with the default member cap (PROJECT_MAX_MEMBERS)
const PAGE_SIZE = 100;

// The backend refuses shorter searches (API_USERS_SEARCH_QUERY_MIN_LENGTH,
// 3 by default); a different setting still shows the backend's own message.
export const SEARCH_MIN_LENGTH = 3;

export const KEY_PROJECT_ACCESSES = 'project-accesses';
export const KEY_PROJECT_INVITATIONS = 'project-invitations';
export const KEY_SHARE_USERS = 'share-users';

const request = async <T,>(
  url: string,
  errorMessage: string,
  init?: RequestInit,
): Promise<T> => {
  const response = await fetchAPI(url, init);
  if (!response.ok) {
    throw new APIError(errorMessage, await errorCauses(response));
  }
  return (response.status === 204 ? undefined : response.json()) as Promise<T>;
};

/** The results of every page: the member cap is a setting, with no upper limit. */
const requestAll = async <T,>(
  url: string,
  errorMessage: string,
): Promise<T[]> => {
  const results: T[] = [];
  for (let page = 1; ; page++) {
    const { results: pageResults, next } = await request<APIList<T>>(
      `${url}?page_size=${PAGE_SIZE}&page=${page}`,
      errorMessage,
    );
    results.push(...pageResults);
    if (!next) {
      return results;
    }
  }
};

export const useProjectAccesses = (projectId: string, enabled: boolean) =>
  useQuery<ProjectAccess[], APIError>({
    queryKey: [KEY_PROJECT_ACCESSES, projectId],
    queryFn: () =>
      requestAll<ProjectAccess>(
        `projects/${projectId}/accesses/`,
        'Failed to get the project accesses',
      ),
    enabled,
  });

export const useProjectInvitations = (projectId: string, enabled: boolean) =>
  useQuery<ProjectInvitation[], APIError>({
    queryKey: [KEY_PROJECT_INVITATIONS, projectId],
    queryFn: () =>
      requestAll<ProjectInvitation>(
        `projects/${projectId}/invitations/`,
        'Failed to get the project invitations',
      ),
    enabled,
  });

/**
 * Users to share the project with; the backend excludes its members.
 *
 * A newer query cancels the request of the previous one. A failed search is
 * not retried: it is rate limited, and a refusal would only come back.
 */
export const useShareUsers = (projectId: string, query: string) =>
  useQuery<ShareUser[], APIError>({
    queryKey: [KEY_SHARE_USERS, projectId, query],
    queryFn: ({ signal }) =>
      request<ShareUser[]>(
        `users/?${new URLSearchParams({ q: query, project_id: projectId }).toString()}`,
        'Failed to search users',
        { signal },
      ),
    enabled: query.trim().length >= SEARCH_MIN_LENGTH,
    placeholderData: keepPreviousData,
    retry: false,
  });

type SharingAction =
  | { kind: 'add-access'; userId: string; role: ProjectRole }
  | { kind: 'update-access'; accessId: string; role: ProjectRole }
  | { kind: 'delete-access'; accessId: string }
  | { kind: 'invite'; email: string; role: ProjectRole }
  | { kind: 'update-invitation'; invitationId: string; role: ProjectRole }
  | { kind: 'delete-invitation'; invitationId: string };

const sendSharingAction = (projectId: string, action: SharingAction) => {
  const base = `projects/${projectId}`;
  const json = (method: string, body: object): RequestInit => ({
    method,
    body: JSON.stringify(body),
  });
  switch (action.kind) {
    case 'add-access':
      return request(
        `${base}/accesses/`,
        'Failed to share the project',
        json('POST', { user: action.userId, role: action.role }),
      );
    case 'update-access':
      return request(
        `${base}/accesses/${action.accessId}/`,
        'Failed to change the role',
        json('PATCH', { role: action.role }),
      );
    case 'delete-access':
      return request(
        `${base}/accesses/${action.accessId}/`,
        'Failed to remove the access',
        { method: 'DELETE' },
      );
    case 'invite':
      return request(
        `${base}/invitations/`,
        'Failed to invite',
        json('POST', { email: action.email, role: action.role }),
      );
    case 'update-invitation':
      return request(
        `${base}/invitations/${action.invitationId}/`,
        'Failed to change the role',
        json('PATCH', { role: action.role }),
      );
    case 'delete-invitation':
      return request(
        `${base}/invitations/${action.invitationId}/`,
        'Failed to remove the invitation',
        { method: 'DELETE' },
      );
  }
};

/**
 * Change who has access to a project. Every change refreshes the accesses,
 * the invitations and the project list (its access count and abilities).
 */
export const useProjectSharingAction = (projectId: string) => {
  const queryClient = useQueryClient();
  return useMutation<unknown, APIError, SharingAction>({
    mutationFn: (action) => sendSharingAction(projectId, action),
    onSettled: () => {
      void queryClient.invalidateQueries({
        queryKey: [KEY_PROJECT_ACCESSES, projectId],
      });
      void queryClient.invalidateQueries({
        queryKey: [KEY_PROJECT_INVITATIONS, projectId],
      });
      void queryClient.invalidateQueries({ queryKey: [KEY_SHARE_USERS] });
      void queryClient.invalidateQueries({ queryKey: [KEY_LIST_PROJECT] });
    },
  });
};
