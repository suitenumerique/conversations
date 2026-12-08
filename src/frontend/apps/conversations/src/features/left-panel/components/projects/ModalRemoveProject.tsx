import { Button, Modal, ModalSize } from '@gouvfr-lasuite/ui-components';
import { t } from 'i18next';
import { useLocation, useNavigate } from 'react-router';

import { Box, Text, useToast } from '@/components';
import { useRemoveProject } from '@/features/chat/api/useRemoveProject';
import { usePendingChatStore } from '@/features/chat/stores/usePendingChatStore';

interface ModalRemoveProjectProps {
  onClose: () => void;
  project: { id: string; title: string };
  // Called once the project is deleted, e.g. to close the settings it was opened from
  onRemoved?: () => void;
}

export const ModalRemoveProject = ({
  onClose,
  project,
  onRemoved,
}: ModalRemoveProjectProps) => {
  const { showToast } = useToast();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const pendingProjectId = usePendingChatStore((s) => s.projectId);
  const setPendingProjectId = usePendingChatStore((s) => s.setProjectId);

  const { mutate: removeProject, isPending: isRemoving } = useRemoveProject({
    onSuccess: () => {
      showToast('success', t('The project has been deleted.'), undefined, 4000);
      // A new chat started in the project would be refused once it is deleted
      if (pendingProjectId === project.id) {
        setPendingProjectId(null);
      }
      onRemoved?.();
      if (pathname.replace(/\/+$/, '') === '') {
        onClose();
      } else {
        void navigate('/');
      }
    },
    onError: (error) => {
      const errorMessage =
        error.cause?.[0] ||
        error.message ||
        t('An error occurred while deleting the project');
      showToast('error', errorMessage, undefined, 4000);
    },
  });

  return (
    <Modal
      isOpen
      closeOnClickOutside
      onClose={() => onClose()}
      aria-label={t('Content modal to delete project')}
      rightActions={
        <>
          <Button
            aria-label={t('Close the modal')}
            color="neutral"
            variant="bordered"
            fullWidth
            onClick={() => onClose()}
          >
            {t('Cancel')}
          </Button>
          <Button
            aria-label={t('Confirm deletion')}
            color="error"
            variant="primary"
            fullWidth
            disabled={isRemoving}
            onClick={() =>
              removeProject({
                projectId: project.id,
              })
            }
          >
            {t('Delete')}
          </Button>
        </>
      }
      size={ModalSize.MEDIUM}
      title={
        <Text
          $size="h6"
          as="h6"
          $margin={{ all: '0' }}
          $align="flex-start"
          $variation="1000"
        >
          {t('Delete {{title}}', { title: project.title })}
        </Text>
      }
    >
      <Box
        className="--conversations--modal-remove-project"
        data-testid="delete-project-confirm"
      >
        <Text $size="sm" $variation="600">
          {t(
            'This will permanently delete the project, its instructions, and its files. Everyone will find their own chats under Your chats.',
          )}
        </Text>
      </Box>
    </Modal>
  );
};
