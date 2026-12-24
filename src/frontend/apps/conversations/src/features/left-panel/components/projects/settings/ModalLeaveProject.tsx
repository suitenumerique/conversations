import { Button, Modal, ModalSize } from '@gouvfr-lasuite/ui-components';
import { useTranslation } from 'react-i18next';
import { useLocation, useNavigate } from 'react-router';

import { Box, Text, useToast } from '@/components';
import { useLeaveProject } from '@/features/chat/api/useLeaveProject';
import { usePendingChatStore } from '@/features/chat/stores/usePendingChatStore';

interface ModalLeaveProjectProps {
  project: { id: string; title: string };
  onClose: () => void;
  onLeft: () => void;
}

export const ModalLeaveProject = ({
  project,
  onClose,
  onLeft,
}: ModalLeaveProjectProps) => {
  const { t } = useTranslation();
  const { showToast } = useToast();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const pendingProjectId = usePendingChatStore((s) => s.projectId);
  const setPendingProjectId = usePendingChatStore((s) => s.setProjectId);

  const { mutate: leaveProject, isPending } = useLeaveProject({
    onSuccess: () => {
      showToast('success', t('You left the project.'), undefined, 4000);
      // A new chat started in the project would be refused once it is left
      if (pendingProjectId === project.id) {
        setPendingProjectId(null);
      }
      onLeft();
      if (pathname.replace(/\/+$/, '') !== '') {
        void navigate('/');
      }
    },
    onError: (error) => {
      showToast(
        'error',
        error.cause?.[0] ||
          error.message ||
          t('An error occurred while leaving the project'),
        undefined,
        4000,
      );
    },
  });

  return (
    <Modal
      isOpen
      closeOnClickOutside
      onClose={onClose}
      aria-label={t('Leave project')}
      size={ModalSize.MEDIUM}
      rightActions={
        <>
          <Button color="neutral" variant="bordered" onClick={onClose}>
            {t('Cancel')}
          </Button>
          <Button
            color="warning"
            variant="primary"
            disabled={isPending}
            onClick={() => leaveProject({ projectId: project.id })}
          >
            {t('Leave')}
          </Button>
        </>
      }
      title={
        <Text $size="h6" as="h6" $margin={{ all: '0' }} $variation="1000">
          {t('Leave {{title}}', { title: project.title })}
        </Text>
      }
    >
      <Box>
        <Text $size="sm" $variation="600">
          {t(
            'You will lose access to its instructions and files. Your chats from this project will move to Your chats.',
          )}
        </Text>
      </Box>
    </Modal>
  );
};
