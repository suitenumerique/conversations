import { Button, Loader } from '@gouvfr-lasuite/cunningham-react';
import { useRef } from 'react';
import { useTranslation } from 'react-i18next';

import FileDocIcon from '@/assets/icons/uikit-custom/file-doc.svg?react';
import FileGenericIcon from '@/assets/icons/uikit-custom/file-filled.svg?react';
import FileImageIcon from '@/assets/icons/uikit-custom/file-image.svg?react';
import FilePdfIcon from '@/assets/icons/uikit-custom/file-pdf.svg?react';
import { Box, Icon, Text } from '@/components';
import { useConfig } from '@/core';
import { ProjectAttachment } from '@/features/attachments/api/useProjectAttachments';
import { withMarkdownExtensions } from '@/features/attachments/utils/fileTypes';

import { ModalFileConflict } from './ModalFileConflict';
import { useProjectFileUploads } from './useProjectFileUploads';

const getFileIcon = (contentTypeOrName: string) => {
  const ct = contentTypeOrName.toLowerCase();
  if (ct === 'application/pdf' || ct.endsWith('.pdf')) return FilePdfIcon;
  if (ct.startsWith('image/') || /\.(png|jpe?g|gif|svg|webp)$/i.test(ct))
    return FileImageIcon;
  if (
    ct.includes('word') ||
    ct.includes('document') ||
    ct.includes('text/') ||
    ct.includes('spreadsheet') ||
    ct.includes('presentation') ||
    /\.(docx?|xlsx?|pptx?|odt|ods|odp|txt|csv|md)$/i.test(ct)
  )
    return FileDocIcon;
  return FileGenericIcon;
};

const formatSize = (bytes: number | null) => {
  if (bytes === null) return '';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
};

type FileStatus = 'busy' | 'failed' | 'ready';

const statusOf = (attachment: ProjectAttachment): FileStatus => {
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
  iconKey: string;
  size: number | null;
  status: FileStatus;
  onDelete?: () => void;
}

const FileRow = ({ name, iconKey, size, status, onDelete }: FileRowProps) => {
  const { t } = useTranslation();
  const FileIcon = getFileIcon(iconKey);
  return (
    <Box
      $direction="row"
      $align="center"
      $gap="8px"
      $padding={{ vertical: 'xs', horizontal: 'sm' }}
      $css={rowCss}
      data-testid="project-file-row"
    >
      <FileIcon width={24} height={24} />
      <Text
        $size="sm"
        $css="overflow: hidden; text-overflow: ellipsis; white-space: nowrap; flex: 1;"
      >
        {name}
      </Text>
      <Text $size="sm" $theme="neutral" $variation="secondary">
        {formatSize(size)}
      </Text>
      {status === 'busy' && (
        <Loader size="small" aria-label={t('Processing file')} />
      )}
      {status === 'failed' && (
        <Icon
          iconName="cancel"
          $theme="error"
          $size="20px"
          aria-label={t('Indexing failed')}
        />
      )}
      {status === 'ready' && (
        <Icon
          iconName="check_circle"
          $theme="brand"
          $size="20px"
          aria-label={t('Ready')}
        />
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
          <Icon iconName="close" $size="18px" />
        </Button>
      )}
    </Box>
  );
};

interface ProjectFilesTabProps {
  attachments: ProjectAttachment[];
  canManage: boolean;
  uploads: ReturnType<typeof useProjectFileUploads>;
}

export const ProjectFilesTab = ({
  attachments,
  canManage,
  uploads,
}: ProjectFilesTabProps) => {
  const { t } = useTranslation();
  const { data: conf } = useConfig();
  const fileInputRef = useRef<HTMLInputElement>(null);
  const { uploading, addFiles, conflict, resolveConflict, deleteAttachment } =
    uploads;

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
                {t('No files yet.')}
              </Text>
            </Box>
          )}
          {attachments.map((attachment) => (
            <FileRow
              key={attachment.id}
              name={attachment.file_name}
              iconKey={attachment.content_type}
              size={attachment.size}
              status={statusOf(attachment)}
              onDelete={
                canManage
                  ? () => void deleteAttachment(attachment.id)
                  : undefined
              }
            />
          ))}
          {uploading
            // Hide a finished upload already back in the list for a frame
            .filter(
              (file) => !attachments.some((a) => a.file_name === file.name),
            )
            .map((file) => (
              <FileRow
                key={`uploading-${file.name}`}
                name={file.name}
                iconKey={file.name}
                size={file.size}
                status="busy"
              />
            ))}
        </Box>
        {canManage && (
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
              icon={<Icon iconName="computer" $size="18px" />}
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

      {conflict && <ModalFileConflict onResolve={resolveConflict} />}
    </Box>
  );
};
