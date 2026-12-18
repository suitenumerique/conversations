import { Edit, More, Trash } from '@gouvfr-lasuite/ui-components/icons';
import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { css } from 'styled-components';

import { DropdownMenu, DropdownMenuOption, Icon } from '@/components';
import { useOwnModal } from '@/features/left-panel/hooks/useModalHook';

import { ModalRemoveConversation } from './ModalRemoveConversation';
import { ModalRenameConversation } from './ModalRenameConversation';

interface ConversationItemActionsProps {
  conversation: { id: string; title?: string };
}

export const ConversationItemActions = ({
  conversation,
}: ConversationItemActionsProps) => {
  const { t } = useTranslation();

  const deleteModal = useOwnModal();
  const renameModal = useOwnModal();

  const options: DropdownMenuOption[] = [
    {
      label: t('Rename chat'),
      icon: Edit,
      callback: renameModal.open,
      disabled: false,
      testId: `conversation-item-actions-rename-${conversation.id}`,
    },
    {
      label: t('Delete chat'),
      icon: Trash,
      callback: deleteModal.open,
      disabled: false,
      testId: `conversation-item-actions-remove-${conversation.id}`,
    },
  ];
  const dropdownLabel = useMemo(
    () =>
      t('Actions list for conversation {{title}}', {
        title: conversation.title || t('Untitled conversation'),
      }),
    [t, conversation.title],
  );

  return (
    <>
      <DropdownMenu
        options={options}
        label={dropdownLabel}
        buttonCss={css`
          display: flex;
          align-items: center;
          justify-content: center;
          width: 24px;
          height: 24px;
          padding: 4px;
          border-radius: 4px;
          &:hover {
            background-color: var(
              --c--contextuals--background--semantic--overlay--primary
            ) !important;
          }
          &:focus-visible {
            outline: 2px solid
              var(--c--contextuals--content--semantic--brand--tertiary);
            outline-offset: 2px;
          }
        `}
      >
        <Icon
          data-testid={`conversation-item-actions-button-${conversation.id}`}
          icon={More}
          $theme="brand"
          $variation="tertiary"
        />
      </DropdownMenu>

      {deleteModal.isOpen && (
        <ModalRemoveConversation
          onClose={deleteModal.close}
          conversation={conversation}
        />
      )}
      {renameModal.isOpen && (
        <ModalRenameConversation
          onClose={renameModal.close}
          conversation={conversation}
        />
      )}
    </>
  );
};
