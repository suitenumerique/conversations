import {
  Button,
  FileIcon,
  Loader,
  formatBytes,
} from '@gouvfr-lasuite/ui-components';
import {
  CircleCheckFilled,
  Computer,
  ErrorFilled,
  XMark,
} from '@gouvfr-lasuite/ui-components/icons';
import { useRef } from 'react';
import { useTranslation } from 'react-i18next';

import { Box, Icon, Text, useToast } from '@/components';
import { useConfig } from '@/core';
import { ProjectAttachment } from '@/features/attachments/api/useProjectAttachments';
import { withMarkdownExtensions } from '@/features/attachments/utils/fileTypes';

import { isListed, useProjectFileUploads } from './useProjectFileUploads';

type FileStatus = 'busy' | 'failed' | 'rejected' | 'ready';

const statusOf = (attachment: ProjectAttachment): FileStatus => {
  // Refused by the malware analysis: never indexed, so never usable
  if (
    attachment.upload_state === 'suspicious' ||
    attachment.upload_state === 'file_too_large_to_analyze'
  )
    return 'rejected';
  if (attachment.index_state === 'failed') return 'failed';
  if (
    attachment.index_state === 'indexing' ||
    attachment.upload_state === 'pending' ||
    attachment.upload_state === 'analyzing'
  )
    return 'busy';
  return 'ready';
};

const rowCss = `
  border-bottom: 1px solid var(--c--contextuals--border--semantic--neutral--tertiary);
  &:last-child { border-bottom: none; }
`;

interface FileRowProps {
  name: string;
  contentType: string;
  size: number | null;
  status: FileStatus;
  onDelete?: () => void;
}

const FileRow = ({
  name,
  contentType,
  size,
  status,
  onDelete,
}: FileRowProps) => {
  const { t } = useTranslation();
  return (
    <Box
      $direction="row"
      $align="center"
      $gap="8px"
      $padding={{ vertical: 'xs', horizontal: 'sm' }}
      $css={rowCss}
      data-testid="project-file-row"
    >
      <FileIcon file={{ title: name, mimetype: contentType }} size={24} />
      <Text
        $size="sm"
        $display="block"
        $css="overflow: hidden; text-overflow: ellipsis; white-space: nowrap;"
        {...(status === 'busy' && {
          $theme: 'neutral',
          $variation: 'secondary',
        })}
      >
        {name}
      </Text>
      {/* Apart from the name, which may be cut */}
      <Text
        $size="sm"
        $theme="neutral"
        $variation="secondary"
        $css="white-space: nowrap; flex: 1 0 auto;"
      >
        {status === 'busy' && `– ${t('Indexing')}`}
      </Text>
      {status !== 'busy' && size !== null && (
        <Text $size="sm" $theme="neutral" $variation="secondary">
          {formatBytes(size, 1)}
        </Text>
      )}
      {status === 'busy' && (
        <Box $css="flex-shrink: 0;">
          <Loader size="small" aria-label={t('Processing file')} />
        </Box>
      )}
      {status === 'failed' && (
        <Text $theme="error" $display="inline-flex">
          <ErrorFilled size={20} aria-label={t('Indexing failed')} />
        </Text>
      )}
      {status === 'rejected' && (
        <Text $theme="error" $display="inline-flex">
          <ErrorFilled size={20} aria-label={t('File rejected')} />
        </Text>
      )}
      {status === 'ready' && (
        <Text $theme="brand" $display="inline-flex">
          <CircleCheckFilled size={20} aria-label={t('Ready')} />
        </Text>
      )}
      {onDelete && (
        <Button
          color="neutral"
          variant="tertiary"
          size="small"
          className="c__button--without-padding"
          aria-label={t('Remove attachment')}
          type="button"
          onClick={onDelete}
        >
          <Icon icon={XMark} $size="18px" />
        </Button>
      )}
    </Box>
  );
};

interface ProjectFilesTabProps {
  attachments: ProjectAttachment[];
  canManage: boolean;
  /** A project not saved yet: its import button shows, disabled. */
  isNew?: boolean;
  uploads: ReturnType<typeof useProjectFileUploads>;
}

export const ProjectFilesTab = ({
  attachments,
  canManage,
  isNew = false,
  uploads,
}: ProjectFilesTabProps) => {
  const { t } = useTranslation();
  const { showToast } = useToast();
  const { data: conf } = useConfig();
  const fileInputRef = useRef<HTMLInputElement>(null);
  const { uploading, addFiles, deleteAttachment } = uploads;

  const removeFile = (id: string) => {
    deleteAttachment(id).catch(() =>
      showToast('error', t('Failed to delete file'), undefined, 4000),
    );
  };

  const isEmpty = attachments.length === 0 && uploading.length === 0;

  return (
    <Box
      $direction="column"
      onDragOver={(e) => {
        if (!canManage) return;
        e.preventDefault();
        e.stopPropagation();
      }}
      onDrop={(e) => {
        if (!canManage) return;
        e.preventDefault();
        e.stopPropagation();
        const dropped = e.dataTransfer?.files;
        if (dropped && dropped.length > 0) {
          void addFiles(Array.from(dropped));
        }
      }}
    >
      <Box
        $direction="column"
        $css={`
          border: 1px solid var(--c--contextuals--border--semantic--neutral--tertiary);
          border-radius: 4px;
          min-height: 200px;
          max-height: 320px;
        `}
      >
        <Box $direction="column" $css="flex: 1; overflow-y: auto;">
          {isEmpty && (
            <Box $align="center" $justify="center" $padding="base">
              <Text $size="sm" $theme="neutral" $variation="secondary">
                {isNew
                  ? t('Save the project to add files.')
                  : t('No files yet.')}
              </Text>
            </Box>
          )}
          {attachments.map((attachment) => (
            <FileRow
              key={attachment.id}
              name={attachment.file_name}
              contentType={attachment.content_type}
              size={attachment.size}
              status={statusOf(attachment)}
              onDelete={canManage ? () => removeFile(attachment.id) : undefined}
            />
          ))}
          {uploading
            // Hide a finished upload already back in the list for a frame, not
            // one that still replaces a file of the same name
            .filter((upload) => !isListed(upload, attachments))
            .map(({ file }) => (
              <FileRow
                key={`uploading-${file.name}`}
                name={file.name}
                contentType={file.type}
                size={file.size}
                status="busy"
              />
            ))}
        </Box>
        {(canManage || isNew) && (
          <Box
            $direction="row"
            $padding={{ vertical: 'xs', horizontal: 'sm' }}
            $css={`
              border-top: 1px solid var(--c--contextuals--border--semantic--neutral--tertiary);
            `}
          >
            <Button
              color="neutral"
              variant="tertiary"
              size="small"
              type="button"
              icon={<Computer size={18} />}
              disabled={isNew}
              onClick={() => fileInputRef.current?.click()}
            >
              {t('Import from computer')}
            </Button>
            <input
              ref={fileInputRef}
              type="file"
              multiple
              data-testid="project-files-input"
              accept={withMarkdownExtensions(conf?.chat_upload_accept)}
              onChange={(e) => {
                const picked = e.target.files;
                if (picked && picked.length > 0) {
                  void addFiles(Array.from(picked));
                }
                e.target.value = '';
              }}
              style={{ display: 'none' }}
            />
          </Box>
        )}
      </Box>
    </Box>
  );
};
