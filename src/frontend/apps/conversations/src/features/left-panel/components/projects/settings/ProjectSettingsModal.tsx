import { Button, Modal, ModalSize } from '@gouvfr-lasuite/ui-components';
import { MouseEvent, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { useFeatureEnabled } from '@/core';
import { useProjectAttachments } from '@/features/attachments/api/useProjectAttachments';
import { ChatProject } from '@/features/chat/types';

import { ModalRemoveProject } from '../ModalRemoveProject';
import { getProjectAbilities } from '../projectAbilities';

import { ModalFileConflict } from './ModalFileConflict';
import { ModalLeaveProject } from './ModalLeaveProject';
import { ProjectFilesTab } from './ProjectFilesTab';
import { ProjectGeneralTab } from './ProjectGeneralTab';
import { ProjectInstructionsTab } from './ProjectInstructionsTab';
import { useProjectFileUploads } from './useProjectFileUploads';
import { useProjectSettingsSave } from './useProjectSettingsSave';

export type ProjectSettingsTab = 'general' | 'instructions' | 'files';

interface ProjectSettingsModalProps {
  /** Without a project, the first "Save changes" creates it. */
  project?: ChatProject;
  onClose: () => void;
  onCreated?: (project: ChatProject) => void;
  initialTab?: ProjectSettingsTab;
}

/**
 * Move the focus from a clicked button to its dialog.
 *
 * "Cancel" and "Save changes" disable themselves once clicked: the browser
 * then drops the focus on the page body, out of the dialog, which no longer
 * closes on Escape.
 */
const keepFocusInDialog = (event: MouseEvent<HTMLElement>) => {
  event.currentTarget.closest<HTMLElement>('[role="dialog"]')?.focus();
};

/**
 * Settings of a project, for every role: General, Instructions and Files.
 *
 * Members see everything read-only. General and Instructions are saved with
 * their own "Save changes"; files are uploaded and removed at once. A new
 * project only gets files once saved.
 */
export const ProjectSettingsModal = ({
  project: initialProject,
  onClose,
  onCreated,
  initialTab = 'general',
}: ProjectSettingsModalProps) => {
  const { t } = useTranslation();
  const fileUploadEnabled = useFeatureEnabled('document-upload');

  const [activeTab, setActiveTab] = useState<ProjectSettingsTab>(initialTab);
  const [confirm, setConfirm] = useState<'delete' | 'leave' | null>(null);

  const settings = useProjectSettingsSave(initialProject ?? null, onCreated);
  const { project } = settings;
  const abilities = project ? getProjectAbilities(project) : null;
  const canEdit = abilities?.partial_update ?? true;
  const canManageFiles = abilities?.attachments_manage ?? false;

  const { data: attachments = [] } = useProjectAttachments(project?.id);
  const uploads = useProjectFileUploads(project?.id ?? '', attachments);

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
          onSubmit={() => {
            if (settings.canSaveGeneral) void settings.saveGeneral();
          }}
          canEdit={canEdit}
          focusName={!initialProject}
          canDelete={!!abilities?.destroy}
          canLeave={!!abilities?.leave}
          isUploading={uploads.isUploading}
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
        'Tell the Assistant how to behave in this project: tone, format, rules, or background info.',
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
            subtitle:
              canManageFiles || !project
                ? t(
                    'Add files the Assistant should reference in every conversation.',
                  )
                : t('Files the Assistant can use in every conversation.'),
            content: (
              <ProjectFilesTab
                attachments={attachments}
                canManage={canManageFiles}
                isNew={!project}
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
          onClick={(event) => {
            keepFocusInDialog(event);
            saveActions.reset();
          }}
        >
          {t('Cancel')}
        </Button>
        <Button
          color="brand"
          variant="primary"
          disabled={!saveActions.canSave}
          onClick={(event) => {
            keepFocusInDialog(event);
            void saveActions.save();
          }}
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
      {/* Not in the Files tab: the user may have switched tabs meanwhile */}
      {uploads.conflict && (
        <ModalFileConflict onResolve={uploads.resolveConflict} />
      )}
      {project && confirm === 'delete' && (
        <ModalRemoveProject
          project={project}
          onClose={() => setConfirm(null)}
          onRemoved={onClose}
        />
      )}
      {project && confirm === 'leave' && (
        <ModalLeaveProject
          project={project}
          onClose={() => setConfirm(null)}
          onLeft={onClose}
        />
      )}
    </>
  );
};
