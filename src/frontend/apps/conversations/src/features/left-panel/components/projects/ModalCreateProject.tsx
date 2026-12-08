import {
  Button,
  Input,
  Modal,
  ModalSize,
} from '@gouvfr-lasuite/cunningham-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router';

import { isRateLimitError, rateLimitMessage } from '@/api';
import { Text, useToast } from '@/components';
import { useCreateProject } from '@/features/chat/api/useCreateProject';
import { usePendingChatStore } from '@/features/chat/stores/usePendingChatStore';
import { ChatProject } from '@/features/chat/types';

import { ProjectSettingsModal } from './settings/ProjectSettingsModal';

const DEFAULT_ICON = 'folder';
const DEFAULT_COLOR = 'color_6';

interface ModalCreateProjectProps {
  onClose: () => void;
}

/**
 * Create a project from its name, then open its settings.
 *
 * The project exists once the name is confirmed: closing the settings keeps
 * it with its name, default icon and color.
 */
export const ModalCreateProject = ({ onClose }: ModalCreateProjectProps) => {
  const { t } = useTranslation();
  const { showToast } = useToast();
  const navigate = useNavigate();
  const setProjectId = usePendingChatStore((s) => s.setProjectId);
  const { mutateAsync: createProject, isPending } = useCreateProject();

  const [name, setName] = useState('');
  const [created, setCreated] = useState<ChatProject | null>(null);

  if (created) {
    return <ProjectSettingsModal project={created} onClose={onClose} />;
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const title = name.trim();
    if (!title) return;
    try {
      const project = await createProject({
        title,
        icon: DEFAULT_ICON,
        color: DEFAULT_COLOR,
      });
      showToast('success', t('The project has been created.'), undefined, 4000);
      // Start a new conversation in the project, under its settings
      setProjectId(project.id);
      void navigate('/chat');
      setCreated(project);
    } catch (error) {
      // A rate limited creation reports the framework default wording, which
      // counts in raw seconds: replace it with the product message.
      const err = error as { cause?: string[]; message?: string };
      showToast(
        'error',
        isRateLimitError(error)
          ? rateLimitMessage(error, t)
          : err.cause?.[0] ||
              err.message ||
              t('An error occurred while creating the project'),
        undefined,
        4000,
      );
    }
  };

  return (
    <Modal
      isOpen
      closeOnClickOutside
      onClose={onClose}
      aria-label={t('Content modal to create a project')}
      size={ModalSize.SMALL}
      title={
        <Text $size="h6" as="h6" $margin={{ all: '0' }} $variation="1000">
          {t('New project')}
        </Text>
      }
      rightActions={
        <>
          <Button color="brand" variant="bordered" onClick={onClose}>
            {t('Cancel')}
          </Button>
          <Button
            color="brand"
            variant="primary"
            type="submit"
            form="create-project-form"
            disabled={!name.trim() || isPending}
          >
            {t('Create project')}
          </Button>
        </>
      }
    >
      <form
        id="create-project-form"
        data-testid="create-project-form"
        onSubmit={(e) => void handleSubmit(e)}
      >
        <Input
          type="text"
          aria-label={t('Project name')}
          label={t('Project name')}
          maxLength={100}
          value={name}
          fullWidth
          // eslint-disable-next-line jsx-a11y/no-autofocus
          autoFocus
          onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
            setName(e.target.value)
          }
        />
      </form>
    </Modal>
  );
};
