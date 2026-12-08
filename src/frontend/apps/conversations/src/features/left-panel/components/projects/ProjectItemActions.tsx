import {
  GearRounded,
  More,
  UserAdd,
} from '@gouvfr-lasuite/ui-components/icons';
import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { css } from 'styled-components';

import { DropdownMenu, DropdownMenuOption, Icon } from '@/components';
import { useFeatureEnabled } from '@/core';
import { ChatProject } from '@/features/chat/types';
import { useOwnModal } from '@/features/left-panel/hooks/useModalHook';

import { ProjectShareModal } from './ProjectShareModal';
import { getProjectAbilities } from './projectAbilities';
import { ProjectSettingsModal } from './settings/ProjectSettingsModal';

interface ProjectItemActionsProps {
  project: ChatProject;
}

export const ProjectItemActions = ({ project }: ProjectItemActionsProps) => {
  const { t } = useTranslation();

  const settingsModal = useOwnModal();
  const shareModal = useOwnModal();

  // Members only see the access count: the share modal is for admins and owners
  const canShare =
    useFeatureEnabled('project-sharing') &&
    getProjectAbilities(project).accesses_view;

  const options: DropdownMenuOption[] = useMemo(
    () => [
      {
        label: t('Settings'),
        icon: GearRounded,
        callback: settingsModal.open,
        disabled: false,
        testId: `project-item-actions-settings-${project.id}`,
      },
      ...(canShare
        ? [
            {
              label: t('Share'),
              icon: UserAdd,
              callback: shareModal.open,
              disabled: false,
              testId: `project-item-actions-share-${project.id}`,
            },
          ]
        : []),
    ],
    [t, project.id, settingsModal.open, shareModal.open, canShare],
  );
  const dropdownLabel = useMemo(
    () =>
      t('Actions list for project {{title}}', {
        title: project.title,
      }),
    [t, project.title],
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
          &&:hover {
            background-color: var(
              --c--contextuals--background--semantic--overlay--primary
            );
          }
          &:focus-visible {
            outline: 2px solid
              var(--c--contextuals--content--semantic--brand--tertiary);
            outline-offset: 2px;
          }
        `}
      >
        <Icon
          data-testid={`project-item-actions-button-${project.id}`}
          icon={More}
          $theme="brand"
          $variation="tertiary"
        />
      </DropdownMenu>

      {shareModal.isOpen && (
        <ProjectShareModal onClose={shareModal.close} project={project} />
      )}
      {settingsModal.isOpen && (
        <ProjectSettingsModal onClose={settingsModal.close} project={project} />
      )}
    </>
  );
};
