import { useQueryClient } from '@tanstack/react-query';
import { useCallback, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { useToast } from '@/components';
import { useConfig } from '@/core';
import { uploadProjectFiles } from '@/features/attachments/api/uploadProjectFiles';
import { useDeleteProjectAttachment } from '@/features/attachments/api/useDeleteProjectAttachment';
import {
  KEY_PROJECT_ATTACHMENTS,
  ProjectAttachment,
} from '@/features/attachments/api/useProjectAttachments';
import { isFileAccepted } from '@/features/attachments/utils/fileTypes';

export type ConflictChoice = 'replace' | 'keep' | 'cancel';

export interface FileConflict {
  file: File;
  existing: ProjectAttachment;
}

export interface Upload {
  file: File;
  /** Id of the project file it replaces. */
  replaces?: string;
}

const isImage = (contentType?: string) =>
  typeof contentType === 'string' && contentType.startsWith('image/');

/**
 * Whether an upload is already in the list of files: a file of its name that
 * is not the one it replaces.
 */
export const isListed = (
  { file, replaces }: Upload,
  attachments: ProjectAttachment[],
): boolean =>
  attachments.some((a) => a.file_name === file.name && a.id !== replaces);

/** Whether a file is on its way to replace another, as the backend caps see it. */
const isPendingReplacement = (a: ProjectAttachment): boolean =>
  a.replaces !== null &&
  ['pending', 'analyzing', 'ready'].includes(a.upload_state) &&
  a.index_state !== 'failed';

/** SHA-256 of a file, as the backend stores it in `content_hash`; '' when unavailable. */
export const hashFile = async (file: File): Promise<string> => {
  try {
    const digest = await crypto.subtle.digest(
      'SHA-256',
      await file.arrayBuffer(),
    );
    return Array.from(new Uint8Array(digest))
      .map((byte) => byte.toString(16).padStart(2, '0'))
      .join('');
  } catch {
    return '';
  }
};

/**
 * "report.pdf" -> "report 2.pdf", "report 3.pdf"... the first name not taken.
 */
export const deduplicateFileName = (
  name: string,
  takenNames: string[],
): string => {
  const dotIdx = name.lastIndexOf('.');
  const base = dotIdx > 0 ? name.slice(0, dotIdx) : name;
  const ext = dotIdx > 0 ? name.slice(dotIdx) : '';
  let counter = 2;
  let candidate = `${base} ${counter}${ext}`;
  while (takenNames.includes(candidate)) {
    counter++;
    candidate = `${base} ${counter}${ext}`;
  }
  return candidate;
};

/**
 * Upload files to a project at once, one batch at a time: a batch selected
 * while another runs waits for it.
 *
 * A file with the name or the content (hash) of an existing file opens a
 * conflict: the caller shows it and answers with `resolveConflict`. Replace
 * uploads the new file, and the backend deletes the existing one once the new
 * one is usable, so a failed replacement keeps it. Keep both renames the new
 * one if its name is taken, cancel drops the rest of the batch. Unsupported types and files
 * past the per-project caps are refused with a toast.
 */
export const useProjectFileUploads = (
  projectId: string,
  attachments: ProjectAttachment[],
) => {
  const { t } = useTranslation();
  const { showToast } = useToast();
  const queryClient = useQueryClient();
  const { data: conf } = useConfig();
  const { mutateAsync: deleteAttachment } =
    useDeleteProjectAttachment(projectId);

  // Files being uploaded; the ref is read by the batch loop across renders
  const [uploading, setUploading] = useState<Upload[]>([]);
  const uploadingRef = useRef<Upload[]>([]);
  // Batches waiting or running, reading a file or asking about a conflict
  const [pendingBatches, setPendingBatches] = useState(0);
  const attachmentsRef = useRef(attachments);
  attachmentsRef.current = attachments;

  const [conflict, setConflict] = useState<FileConflict | null>(null);
  const conflictResolverRef = useRef<((choice: ConflictChoice) => void) | null>(
    null,
  );
  // The batch running: the next one starts once it is done, so only one
  // conflict is ever waiting for an answer.
  const batchesRef = useRef<Promise<void>>(Promise.resolve());

  const setUploads = (uploads: Upload[]) => {
    uploadingRef.current = uploads;
    setUploading(uploads);
  };

  const upload = useCallback(
    async (file: File, replaces?: string) => {
      setUploads([...uploadingRef.current, { file, replaces }]);
      try {
        await uploadProjectFiles(
          projectId,
          [file],
          conf?.FILE_UPLOAD_MODE,
          replaces,
        );
      } catch {
        showToast('error', t('Failed to upload file'), undefined, 4000);
      }
      try {
        // After a failure too: the list may have shown the file meanwhile
        await queryClient.invalidateQueries({
          queryKey: [KEY_PROJECT_ATTACHMENTS, projectId],
        });
      } finally {
        setUploads(uploadingRef.current.filter((u) => u.file !== file));
      }
    },
    [projectId, conf?.FILE_UPLOAD_MODE, queryClient, showToast, t],
  );

  // A file replaced by one of the same kind does not count, here (`replaced`)
  // or by an upload still on its way: the backend deletes it
  const hasRoomFor = (file: File, replaced?: ProjectAttachment): boolean => {
    const image = isImage(file.type);
    const max = image
      ? conf?.project_images_max_count
      : conf?.project_files_max_count;
    if (max === undefined) {
      return true;
    }
    const listed = attachmentsRef.current.filter(
      (a) => isImage(a.content_type) === image,
    );
    const uploads = uploadingRef.current.filter(
      (u) => isImage(u.file.type) === image,
    );
    const replacedIds = new Set([
      replaced?.id,
      ...uploads.map((u) => u.replaces),
      ...listed.filter(isPendingReplacement).map((a) => a.replaces),
    ]);
    const count =
      listed.filter((a) => !replacedIds.has(a.id)).length +
      uploads.filter((u) => !isListed(u, listed)).length;
    if (count < max) {
      return true;
    }
    showToast(
      'error',
      image
        ? t(
            'This project is at the maximum number of images. Remove one before uploading another.',
          )
        : t(
            'This project is at the maximum number of files. Remove one before uploading another.',
          ),
      undefined,
      4000,
    );
    return false;
  };

  const askConflict = (file: File, existing: ProjectAttachment) =>
    new Promise<ConflictChoice>((resolve) => {
      conflictResolverRef.current = resolve;
      setConflict({ file, existing });
    });

  const resolveConflict = (choice: ConflictChoice) => {
    conflictResolverRef.current?.(choice);
    conflictResolverRef.current = null;
    setConflict(null);
  };

  const takenNames = () => [
    ...attachmentsRef.current.map((a) => a.file_name),
    ...uploadingRef.current.map((u) => u.file.name),
  ];

  const processFiles = async (files: File[]) => {
    for (const file of files) {
      if (!isFileAccepted(file, conf?.chat_upload_accept)) {
        showToast('error', t('File type not supported'), undefined, 4000);
        continue;
      }
      if (uploadingRef.current.some((u) => u.file.name === file.name)) {
        showToast(
          'warning',
          t('"{{name}}" is still uploading - retry once it completes.', {
            name: file.name,
          }),
          undefined,
          4000,
        );
        continue;
      }

      const hash = await hashFile(file);
      const existing =
        attachmentsRef.current.find((a) => a.file_name === file.name) ??
        (hash
          ? attachmentsRef.current.find((a) => a.content_hash === hash)
          : undefined);

      if (!existing) {
        if (hasRoomFor(file)) {
          void upload(file);
        }
        continue;
      }

      const choice = await askConflict(file, existing);
      if (choice === 'cancel') {
        return;
      }
      if (choice === 'replace') {
        if (hasRoomFor(file, existing)) {
          void upload(file, existing.id);
        }
        continue;
      }
      // Keep both: a new file, so it counts toward the caps
      const renamed = takenNames().includes(file.name)
        ? new File([file], deduplicateFileName(file.name, takenNames()), {
            type: file.type,
          })
        : file;
      if (hasRoomFor(renamed)) {
        void upload(renamed);
      }
    }
  };

  const addFiles = (files: File[]) => {
    setPendingBatches((count) => count + 1);
    const batch = batchesRef.current
      .then(() => processFiles(files))
      .finally(() => setPendingBatches((count) => count - 1));
    batchesRef.current = batch.catch(() => undefined);
    return batch;
  };

  return {
    uploading,
    isUploading: uploading.length > 0 || pendingBatches > 0,
    addFiles,
    conflict,
    resolveConflict,
    deleteAttachment,
  };
};
