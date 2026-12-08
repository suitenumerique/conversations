import {
  UseMutationOptions,
  useMutation,
  useQueryClient,
} from '@tanstack/react-query';

import { APIError, errorCauses, fetchAPI } from '@/api';

import { KEY_LIST_CONVERSATION } from './useConversations';
import { KEY_LIST_PROJECT } from './useProjects';

interface LeaveProjectProps {
  projectId: string;
}

export const leaveProject = async ({
  projectId,
}: LeaveProjectProps): Promise<void> => {
  const response = await fetchAPI(`projects/${projectId}/leave/`, {
    method: 'POST',
  });

  if (!response.ok) {
    throw new APIError(
      'Failed to leave the project',
      await errorCauses(response),
    );
  }
};

type UseLeaveProjectOptions = UseMutationOptions<
  void,
  APIError,
  LeaveProjectProps
>;

export const useLeaveProject = (options?: UseLeaveProjectOptions) => {
  const queryClient = useQueryClient();
  return useMutation<void, APIError, LeaveProjectProps>({
    mutationFn: leaveProject,
    ...options,
    onSuccess: (data, variables, onMutateResult, context) => {
      void queryClient.invalidateQueries({
        queryKey: [KEY_LIST_PROJECT],
      });
      // The user's conversations of the project move to "Your chats"
      void queryClient.invalidateQueries({
        queryKey: [KEY_LIST_CONVERSATION],
      });
      if (options?.onSuccess) {
        void options.onSuccess(data, variables, onMutateResult, context);
      }
    },
  });
};
