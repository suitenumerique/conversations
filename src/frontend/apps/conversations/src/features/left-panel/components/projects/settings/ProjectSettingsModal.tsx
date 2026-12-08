import { Button, Modal, ModalSize } from '@gouvfr-lasuite/cunningham-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { useFeatureEnabled } from '@/core';
import { useProjectAttachments } from '@/features/attachments/api/useProjectAttachments';
import { ChatProject } from '@/features/chat/types';

import { ModalRemoveProject } from '../ModalRemoveProject';
import { getProjectAbilities } from '../projectAbilities';

import { ModalLeaveProject } from './ModalLeaveProject';
import { ProjectFilesTab } from './ProjectFilesTab';
import { ProjectGeneralTab } from './ProjectGeneralTab';
import { ProjectInstructionsTab } from './ProjectInstructionsTab';
import { useProjectFileUploads } from './useProjectFileUploads';
import { useProjectSettingsSave } from './useProjectSettingsSave';

export type ProjectSettingsTab = 'general' | 'instructions' | 'files';

interface ProjectSettingsModalProps {
  project: ChatProject;
  onClose: () => void;
  initialTab?: ProjectSettingsTab;
}

/**
 * Settings of a project, for every role: General, Instructions and Files.
 *
 * Members see everything read-only. General and Instructions are saved with
 * their own "Save changes"; files are uploaded and removed at once.
 */
export const ProjectSettingsModal = ({
  project,
  onClose,
  initialTab = 'general',
}: ProjectSettingsModalProps) => {
  const { t } = useTranslation();
  const fileUploadEnabled = useFeatureEnabled('document-upload');
  const abilities = getProjectAbilities(project);
  const canEdit = abilities.partial_update;
  const canManageFiles = abilities.attachments_manage;

  const [activeTab, setActiveTab] = useState<ProjectSettingsTab>(initialTab);
  const [confirm, setConfirm] = useState<'delete' | 'leave' | null>(null);

  const settings = useProjectSettingsSave(project);
  const { data: attachments = [] } = useProjectAttachments(project.id);
  const uploads = useProjectFileUploads(project.id, attachments);

  // Closing in the middle of an upload would hide its failure
  const close = uploads.isUploading ? () => {} : onClose;

  const tabs = [
    {
      id: 'general',
      label: t('General'),
      title: t('General'),
      content: (
        <ProjectGeneralTab
          draft={settings.general}
          onChange={settings.setGeneral}
          canEdit={canEdit}
          canDelete={abilities.destroy}
          canLeave={abilities.leave}
          onDelete={() => setConfirm('delete')}
          onLeave={() => setConfirm('leave')}
        />
      ),
    },
    {
      id: 'instructions',
      label: t('Instructions'),
      title: t('Instructions'),
      subtitle: t(
        'Use this field to provide any additional context the Assistant may need. This feature is being tested. It may not work as expected.',
      ),
      content: (
        <ProjectInstructionsTab
          value={settings.instructions}
          onChange={settings.setInstructions}
          canEdit={canEdit}
        />
      ),
    },
    ...(fileUploadEnabled
      ? [
          {
            id: 'files',
            label: t('Files'),
            title: t('Files'),
            subtitle: canManageFiles
              ? t(
                  'Add files the Assistant should reference in every conversation.',
                )
              : t('Files the Assistant can use in every conversation.'),
            content: (
              <ProjectFilesTab
                attachments={attachments}
                canManage={canManageFiles}
                uploads={uploads}
              />
            ),
          },
        ]
      : []),
  ];

  const saveActions = {
    general: {
      canSave: settings.canSaveGeneral,
      isDirty: settings.isGeneralDirty,
      save: settings.saveGeneral,
      reset: settings.resetGeneral,
    },
    instructions: {
      canSave: settings.canSaveInstructions,
      isDirty: settings.isInstructionsDirty,
      save: settings.saveInstructions,
      reset: settings.resetInstructions,
    },
  }[activeTab as 'general' | 'instructions'];

  const rightActions =
    canEdit && saveActions ? (
      <>
        <Button
          color="brand"
          variant="bordered"
          disabled={!saveActions.isDirty}
          onClick={saveActions.reset}
        >
          {t('Cancel')}
        </Button>
        <Button
          color="brand"
          variant="primary"
          disabled={!saveActions.canSave}
          onClick={() => void saveActions.save()}
        >
          {t('Save changes')}
        </Button>
      </>
    ) : undefined;

  return (
    <>
      <Modal
        isOpen
        variant="tab"
        size={ModalSize.LARGE}
        aria-label={t('Project settings')}
        sidebarTitle={t('Project settings')}
        tabs={tabs}
        activeTab={activeTab}
        onTabChange={(tabId) => setActiveTab(tabId as ProjectSettingsTab)}
        closeOnClickOutside={!uploads.isUploading}
        onClose={close}
        rightActions={rightActions}
        constraints={{ minHeight: 'min(430px, calc(100dvh - 3rem))' }}
      />
      {confirm === 'delete' && (
        <ModalRemoveProject
          project={project}
          onClose={() => setConfirm(null)}
          onRemoved={onClose}
        />
      )}
      {confirm === 'leave' && (
        <ModalLeaveProject
          project={project}
          onClose={() => setConfirm(null)}
          onLeft={onClose}
        />
      )}
    </>
  );
};
