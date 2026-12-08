import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { useToast } from '@/components';
import { useUpdateProject } from '@/features/chat/api/useUpdateProject';
import { ChatProject } from '@/features/chat/types';

export interface GeneralDraft {
  title: string;
  icon: string;
  color: string;
}

const generalOf = (project: ChatProject): GeneralDraft => ({
  title: project.title,
  icon: project.icon || 'folder',
  color: project.color || 'color_6',
});

/**
 * Drafts of the project settings tabs that are saved explicitly.
 *
 * Each tab keeps its own draft until "Save changes" sends it; switching tabs
 * keeps the drafts and closing the modal drops them. Files are not here: they
 * are uploaded and deleted at once. Autosave would only change this hook.
 */
export const useProjectSettingsSave = (project: ChatProject) => {
  const { t } = useTranslation();
  const { showToast } = useToast();
  const { mutateAsync: updateProject, isPending: isSaving } =
    useUpdateProject();

  const [savedGeneral, setSavedGeneral] = useState(() => generalOf(project));
  const [general, setGeneral] = useState(savedGeneral);
  const [savedInstructions, setSavedInstructions] = useState(
    project.llm_instructions || '',
  );
  const [instructions, setInstructions] = useState(savedInstructions);

  const isGeneralDirty =
    general.title !== savedGeneral.title ||
    general.icon !== savedGeneral.icon ||
    general.color !== savedGeneral.color;
  const isInstructionsDirty = instructions !== savedInstructions;

  const save = async (fields: Partial<ChatProject>): Promise<boolean> => {
    try {
      await updateProject({ projectId: project.id, ...fields });
      showToast('success', t('The project has been updated.'), undefined, 4000);
      return true;
    } catch (error) {
      const err = error as { cause?: string[]; message?: string };
      showToast(
        'error',
        err.cause?.[0] ||
          err.message ||
          t('An error occurred while updating the project'),
        undefined,
        4000,
      );
      return false;
    }
  };

  const saveGeneral = async () => {
    const next = { ...general, title: general.title.trim() };
    if (await save(next)) {
      setSavedGeneral(next);
      setGeneral(next);
    }
  };

  const saveInstructions = async () => {
    const next = instructions.trim();
    if (await save({ llm_instructions: next })) {
      setSavedInstructions(next);
      setInstructions(next);
    }
  };

  return {
    general,
    setGeneral,
    isGeneralDirty,
    canSaveGeneral: isGeneralDirty && !!general.title.trim() && !isSaving,
    saveGeneral,
    resetGeneral: () => setGeneral(savedGeneral),
    instructions,
    setInstructions,
    isInstructionsDirty,
    canSaveInstructions: isInstructionsDirty && !isSaving,
    saveInstructions,
    resetInstructions: () => setInstructions(savedInstructions),
  };
};
