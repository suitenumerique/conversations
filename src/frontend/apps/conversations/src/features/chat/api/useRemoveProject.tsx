import {
  UseMutationOptions,
  useMutation,
  useQueryClient,
} from '@tanstack/react-query';

import { APIError, errorCauses, fetchAPI } from '@/api';

import { KEY_LIST_CONVERSATION } from './useConversations';
import { KEY_LIST_PROJECT } from './useProjects';

interface RemoveProjectProps {
  projectId: string;
}

export const removeProject = async ({
  projectId,
}: RemoveProjectProps): Promise<void> => {
  const response = await fetchAPI(`projects/${projectId}/`, {
    method: 'DELETE',
  });

  if (!response.ok) {
    throw new APIError(
      'Failed to delete the project',
      await errorCauses(response),
    );
  }
};

type UseRemoveProjectOptions = UseMutationOptions<
  void,
  APIError,
  RemoveProjectProps
>;

export const useRemoveProject = (options?: UseRemoveProjectOptions) => {
  const queryClient = useQueryClient();
  return useMutation<void, APIError, RemoveProjectProps>({
    mutationFn: removeProject,
    ...options,
    onSuccess: (data, variables, onMutateResult, context) => {
      void queryClient.invalidateQueries({
        queryKey: [KEY_LIST_PROJECT],
      });
      // The project's conversations are kept and move to "Your chats"
      void queryClient.invalidateQueries({
        queryKey: [KEY_LIST_CONVERSATION],
      });
      if (options?.onSuccess) {
        void options.onSuccess(data, variables, onMutateResult, context);
      }
    },
    onError: (error, variables, onMutateResult, context) => {
      if (options?.onError) {
        void options.onError(error, variables, onMutateResult, context);
      }
    },
  });
};
