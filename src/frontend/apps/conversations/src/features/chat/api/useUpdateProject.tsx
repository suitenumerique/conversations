import {
  UseMutationOptions,
  useMutation,
  useQueryClient,
} from '@tanstack/react-query';

import { APIError, errorCauses, fetchAPI } from '@/api';

import { projectQueryKey } from './useProject';
import { KEY_LIST_PROJECT } from './useProjects';

interface UpdateProjectProps {
  projectId: string;
  title?: string;
  icon?: string;
  color?: string;
  llm_instructions?: string;
}

export const updateProject = async ({
  projectId,
  ...fields
}: UpdateProjectProps): Promise<void> => {
  const response = await fetchAPI(`projects/${projectId}/`, {
    method: 'PATCH',
    body: JSON.stringify(fields),
  });

  if (!response.ok) {
    throw new APIError(
      'Failed to update the project',
      await errorCauses(response),
    );
  }
};

type UseUpdateProjectOptions = UseMutationOptions<
  void,
  APIError,
  UpdateProjectProps
>;

export const useUpdateProject = (options?: UseUpdateProjectOptions) => {
  const queryClient = useQueryClient();
  return useMutation<void, APIError, UpdateProjectProps>({
    mutationFn: async (variables) => {
      // A first load still on its way would be reused by the invalidation
      // below, and bring back the values from before the update
      await queryClient.cancelQueries({
        queryKey: projectQueryKey(variables.projectId),
      });
      return updateProject(variables);
    },
    ...options,
    onSuccess: (data, variables, onMutateResult, context) => {
      void queryClient.invalidateQueries({
        queryKey: [KEY_LIST_PROJECT],
      });
      if (options?.onSuccess) {
        void options.onSuccess(data, variables, onMutateResult, context);
      }
    },
    onError: (error, variables, onMutateResult, context) => {
      // The load cancelled above would otherwise never happen
      void queryClient.invalidateQueries({
        queryKey: projectQueryKey(variables.projectId),
      });
      if (options?.onError) {
        void options.onError(error, variables, onMutateResult, context);
      }
    },
  });
};
