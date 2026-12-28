import { Button, Modal, ModalSize } from '@gouvfr-lasuite/ui-components';
import { useTranslation } from 'react-i18next';

import { Box, Text } from '@/components';

interface ModalRemoveAccessProps {
  /** Name of the person, or their email. */
  name: string;
  isRemoving: boolean;
  onClose: () => void;
  onConfirm: () => void;
}

/** Confirm the removal of a person: their chats do not come back with them. */
export const ModalRemoveAccess = ({
  name,
  isRemoving,
  onClose,
  onConfirm,
}: ModalRemoveAccessProps) => {
  const { t } = useTranslation();

  return (
    <Modal
      isOpen
      closeOnClickOutside
      onClose={onClose}
      size={ModalSize.MEDIUM}
      rightActions={
        <>
          <Button color="neutral" variant="bordered" onClick={onClose}>
            {t('Cancel')}
          </Button>
          <Button
            color="error"
            variant="primary"
            disabled={isRemoving}
            onClick={onConfirm}
          >
            {t('Remove access')}
          </Button>
        </>
      }
      title={
        <Text $size="h6" as="h6" $margin={{ all: '0' }} $variation="1000">
          {t('Remove {{name}}', { name })}
        </Text>
      }
    >
      <Box>
        <Text $size="sm" $variation="600">
          {t(
            'They will lose access to the project, and their chats will move out of it. Sharing the project with them again will not bring those chats back.',
          )}
        </Text>
      </Box>
    </Modal>
  );
};
