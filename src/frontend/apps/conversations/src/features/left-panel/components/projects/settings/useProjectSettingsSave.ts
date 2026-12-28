import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { isRateLimitError, rateLimitMessage } from '@/api';
import { useToast } from '@/components';
import { useCreateProject } from '@/features/chat/api/useCreateProject';
import { useProject } from '@/features/chat/api/useProject';
import { useUpdateProject } from '@/features/chat/api/useUpdateProject';
import { ChatProject } from '@/features/chat/types';

export interface GeneralDraft {
  title: string;
  icon: string;
  color: string;
}

const generalOf = (project: ChatProject | null): GeneralDraft => ({
  title: project?.title ?? '',
  icon: project?.icon || 'folder',
  color: project?.color || 'color_6',
});

/**
 * A state update that puts the saved (trimmed) or loaded value in the draft,
 * unless the draft was edited meanwhile: that edit stays.
 */
const keepNewer =
  <T>(submitted: T, saved: T) =>
  (current: T): T =>
    current === submitted ? saved : current;

/**
 * Drafts of the project settings tabs that are saved explicitly.
 *
 * Each tab keeps its own draft until "Save changes" sends it; switching tabs
 * keeps the drafts and closing the modal drops them. Files are not here: they
 * are uploaded and deleted at once. Autosave would only change this hook.
 *
 * The project given may be out of date (the sidebar is not refreshed when
 * someone else edits it), so it is loaded again: fields not edited here follow,
 * and only the edited ones are sent.
 *
 * Without a project, the first "Save changes" of either tab creates it with
 * both drafts; `project` is then the created one.
 */
export const useProjectSettingsSave = (
  initialProject: ChatProject | null,
  onCreated?: (project: ChatProject) => void,
) => {
  const { t } = useTranslation();
  const { showToast } = useToast();
  const { mutateAsync: updateProject, isPending: isUpdating } =
    useUpdateProject();
  const { mutateAsync: createProject, isPending: isCreating } =
    useCreateProject();
  const isSaving = isUpdating || isCreating;

  const [created, setCreated] = useState<ChatProject | null>(null);
  const knownProject = initialProject ?? created;
  const { data: loadedProject } = useProject(knownProject?.id);
  const project = loadedProject ?? knownProject;

  const [savedGeneral, setSavedGeneral] = useState(() => generalOf(project));
  const [general, setGeneral] = useState(savedGeneral);
  const [savedInstructions, setSavedInstructions] = useState(
    project?.llm_instructions || '',
  );
  const [instructions, setInstructions] = useState(savedInstructions);

  const [syncedProject, setSyncedProject] = useState<ChatProject>();
  // Not during a save: a draft typed back to the old value would look unedited
  if (loadedProject && loadedProject !== syncedProject && !isSaving) {
    setSyncedProject(loadedProject);
    const loadedGeneral = generalOf(loadedProject);
    const loadedInstructions = loadedProject.llm_instructions || '';
    setSavedGeneral(loadedGeneral);
    setGeneral({
      title: keepNewer(savedGeneral.title, loadedGeneral.title)(general.title),
      icon: keepNewer(savedGeneral.icon, loadedGeneral.icon)(general.icon),
      color: keepNewer(savedGeneral.color, loadedGeneral.color)(general.color),
    });
    setSavedInstructions(loadedInstructions);
    setInstructions(keepNewer(savedInstructions, loadedInstructions));
  }

  const isGeneralDirty =
    general.title !== savedGeneral.title ||
    general.icon !== savedGeneral.icon ||
    general.color !== savedGeneral.color;
  const isInstructionsDirty = instructions !== savedInstructions;

  const create = async () => {
    const submittedGeneral = general;
    const submittedInstructions = instructions;
    const nextGeneral = { ...general, title: general.title.trim() };
    const nextInstructions = instructions.trim();
    try {
      const createdProject = await createProject({
        ...nextGeneral,
        llm_instructions: nextInstructions,
      });
      setCreated(createdProject);
      setSavedGeneral(nextGeneral);
      setGeneral(keepNewer(submittedGeneral, nextGeneral));
      setSavedInstructions(nextInstructions);
      setInstructions(keepNewer(submittedInstructions, nextInstructions));
      showToast('success', t('The project has been created.'), undefined, 4000);
      onCreated?.(createdProject);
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

  const save = async (
    projectId: string,
    fields: Partial<ChatProject>,
  ): Promise<boolean> => {
    try {
      await updateProject({ projectId, ...fields });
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
    if (!project) return create();
    const title = general.title.trim();
    const changed: Partial<GeneralDraft> = {
      ...(general.title !== savedGeneral.title && { title }),
      ...(general.icon !== savedGeneral.icon && { icon: general.icon }),
      ...(general.color !== savedGeneral.color && { color: general.color }),
    };
    if (await save(project.id, changed)) {
      setSavedGeneral((current) => ({ ...current, ...changed }));
      setGeneral((current) => ({
        ...current,
        title: keepNewer(general.title, title)(current.title),
      }));
    }
  };

  const saveInstructions = async () => {
    if (!project) return create();
    const submitted = instructions;
    const next = instructions.trim();
    if (await save(project.id, { llm_instructions: next })) {
      setSavedInstructions(next);
      setInstructions(keepNewer(submitted, next));
    }
  };

  return {
    project,
    general,
    setGeneral,
    isGeneralDirty,
    canSaveGeneral: isGeneralDirty && !!general.title.trim() && !isSaving,
    saveGeneral,
    resetGeneral: () => setGeneral(savedGeneral),
    instructions,
    setInstructions,
    isInstructionsDirty,
    // A new project needs its name, which is on the General tab
    canSaveInstructions: project
      ? isInstructionsDirty && !isSaving
      : !!general.title.trim() && !isSaving,
    saveInstructions,
    resetInstructions: () => setInstructions(savedInstructions),
  };
};
