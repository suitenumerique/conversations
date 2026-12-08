import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import fetchMock from 'fetch-mock';
import { PropsWithChildren } from 'react';
import { MemoryRouter } from 'react-router';
import type { Mock } from 'vitest';

import { useToast } from '@/components';
import { uploadProjectFiles } from '@/features/attachments/api/uploadProjectFiles';
import { ProjectAttachment } from '@/features/attachments/api/useProjectAttachments';
import { ChatProject, ChatProjectAbilities } from '@/features/chat/types';
import { AppWrapper } from '@/tests/utils';

import { ProjectSettingsModal } from '../ProjectSettingsModal';
import { hashFile } from '../useProjectFileUploads';

vi.mock('@/components', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components')>()),
  useToast: vi.fn(),
}));

vi.mock('@/core', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/core')>()),
  useConfig: () => ({
    data: {
      chat_upload_accept: '.txt,.pdf,text/plain,application/pdf',
      project_files_max_count: 10,
      project_images_max_count: 3,
    },
  }),
  useFeatureEnabled: () => true,
}));

vi.mock('@/features/attachments/api/uploadProjectFiles', () => ({
  uploadProjectFiles: vi.fn(),
}));

const API_BASE = 'http://test.jest/api/v1.0/';

const MEMBER_ABILITIES: ChatProjectAbilities = {
  retrieve: true,
  chat: true,
  update: false,
  partial_update: false,
  destroy: false,
  attachments_list: true,
  attachments_manage: false,
  accesses_view: false,
  accesses_manage: false,
  leave: true,
};

const OWNER_ABILITIES: ChatProjectAbilities = {
  ...MEMBER_ABILITIES,
  update: true,
  partial_update: true,
  destroy: true,
  attachments_manage: true,
  accesses_view: true,
  accesses_manage: true,
  leave: false,
};

const PROJECT: ChatProject = {
  id: 'proj-1',
  title: 'Budget',
  icon: 'folder',
  color: 'color_6',
  llm_instructions: 'Be brief',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  conversations: [],
  user_role: 'owner',
  accesses_count: 1,
  abilities: OWNER_ABILITIES,
};

const MEMBER_PROJECT: ChatProject = {
  ...PROJECT,
  user_role: 'member',
  abilities: MEMBER_ABILITIES,
};

const attachment = (fields: Partial<ProjectAttachment>): ProjectAttachment => ({
  id: 'att-1',
  key: 'proj-1/attachments/att-1.txt',
  content_type: 'text/plain',
  file_name: 'notes.txt',
  size: 12,
  upload_state: 'ready',
  index_state: 'indexed',
  content_hash: '',
  url: null,
  ...fields,
});

const Wrapper = ({ children }: PropsWithChildren) => (
  <MemoryRouter>
    <AppWrapper>{children}</AppWrapper>
  </MemoryRouter>
);

const mockShowToast = vi.fn();

const renderModal = (
  project: ChatProject,
  attachments: ProjectAttachment[] = [],
) => {
  fetchMock.get(`${API_BASE}projects/${project.id}/attachments/`, {
    status: 200,
    body: attachments,
  });
  const onClose = vi.fn();
  render(<ProjectSettingsModal project={project} onClose={onClose} />, {
    wrapper: Wrapper,
  });
  return { onClose };
};

const openTab = async (name: string) => {
  await userEvent.click(screen.getByRole('tab', { name }));
};

beforeEach(() => {
  vi.clearAllMocks();
  fetchMock.restore();
  (useToast as Mock).mockReturnValue({ showToast: mockShowToast });
  (uploadProjectFiles as Mock).mockResolvedValue(undefined);
});

describe('ProjectSettingsModal', () => {
  it('saves the General tab only, and only once it changed', async () => {
    fetchMock.patch(`${API_BASE}projects/proj-1/`, { status: 200, body: {} });
    renderModal(PROJECT);

    const save = screen.getByRole('button', { name: 'Save changes' });
    expect(save).toBeDisabled();

    const name = screen.getByRole('textbox', { name: 'Project name' });
    await userEvent.clear(name);
    await userEvent.type(name, 'Budget 2027');
    await userEvent.click(save);

    await waitFor(() =>
      expect(fetchMock.called(`${API_BASE}projects/proj-1/`)).toBe(true),
    );
    expect(
      JSON.parse(fetchMock.lastOptions()?.body as unknown as string) as object,
    ).toEqual({ title: 'Budget 2027', icon: 'folder', color: 'color_6' });
    await waitFor(() =>
      expect(
        screen.getByRole('button', { name: 'Save changes' }),
      ).toBeDisabled(),
    );
  });

  it('cancel restores the saved values', async () => {
    renderModal(PROJECT);

    const name = screen.getByRole('textbox', { name: 'Project name' });
    await userEvent.clear(name);
    await userEvent.type(name, 'Draft');
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }));

    expect(name).toHaveValue('Budget');
  });

  it('keeps unsaved changes when switching tabs', async () => {
    renderModal(PROJECT);

    const name = screen.getByRole('textbox', { name: 'Project name' });
    await userEvent.clear(name);
    await userEvent.type(name, 'Draft');
    await openTab('Instructions');
    await openTab('General');

    expect(screen.getByRole('textbox', { name: 'Project name' })).toHaveValue(
      'Draft',
    );
  });

  it('saves the instructions alone', async () => {
    fetchMock.patch(`${API_BASE}projects/proj-1/`, { status: 200, body: {} });
    renderModal(PROJECT);
    await openTab('Instructions');

    const instructions = screen.getByRole('textbox', {
      name: 'Instructions (experimental)',
    });
    await userEvent.clear(instructions);
    await userEvent.type(instructions, 'Answer in French');
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    await waitFor(() =>
      expect(fetchMock.called(`${API_BASE}projects/proj-1/`)).toBe(true),
    );
    expect(
      JSON.parse(fetchMock.lastOptions()?.body as unknown as string) as object,
    ).toEqual({ llm_instructions: 'Answer in French' });
  });

  it('shows Delete to an owner who cannot leave', () => {
    renderModal(PROJECT);

    expect(screen.getByRole('button', { name: 'Delete' })).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Leave' }),
    ).not.toBeInTheDocument();
  });

  it('shows everything read-only to a member, who can leave', async () => {
    renderModal(MEMBER_PROJECT, [attachment({})]);

    expect(
      screen.getByRole('textbox', { name: 'Project name' }),
    ).toBeDisabled();
    expect(
      screen.queryByRole('button', { name: 'Save changes' }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Delete' }),
    ).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Leave' })).toBeInTheDocument();

    await openTab('Instructions');
    expect(
      screen.getByRole('textbox', { name: 'Instructions (experimental)' }),
    ).toBeDisabled();

    await openTab('Files');
    expect(await screen.findByText('notes.txt')).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Import from computer' }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Remove attachment' }),
    ).not.toBeInTheDocument();
  });

  it('leaving asks for confirmation, then calls the API and closes', async () => {
    fetchMock.post(`${API_BASE}projects/proj-1/leave/`, { status: 204 });
    const { onClose } = renderModal(MEMBER_PROJECT);

    await userEvent.click(screen.getByRole('button', { name: 'Leave' }));
    const dialog = screen.getByRole('dialog', { name: 'Leave project' });
    await userEvent.click(
      within(dialog).getByRole('button', { name: 'Leave' }),
    );

    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(fetchMock.called(`${API_BASE}projects/proj-1/leave/`)).toBe(true);
  });

  it('uploads a new file at once', async () => {
    renderModal(PROJECT, [attachment({})]);
    await openTab('Files');
    await screen.findByText('notes.txt');

    const file = new File(['fresh content'], 'report.txt', {
      type: 'text/plain',
    });
    await userEvent.upload(screen.getByTestId('project-files-input'), file);

    await waitFor(() =>
      expect(uploadProjectFiles).toHaveBeenCalledWith(
        'proj-1',
        [file],
        undefined,
      ),
    );
    expect(
      screen.queryByRole('dialog', { name: 'File already exists' }),
    ).not.toBeInTheDocument();
  });

  it('detects a duplicate by content, whatever its name, and replaces it', async () => {
    const content = 'same bytes';
    const existing = attachment({
      id: 'att-old',
      file_name: 'old-name.txt',
      content_hash: await hashFile(new File([content], 'any.txt')),
    });
    fetchMock.delete(`${API_BASE}projects/proj-1/attachments/att-old/`, {
      status: 204,
    });
    renderModal(PROJECT, [existing]);
    await openTab('Files');
    await screen.findByText('old-name.txt');

    const file = new File([content], 'new-name.txt', { type: 'text/plain' });
    await userEvent.upload(screen.getByTestId('project-files-input'), file);

    const dialog = await screen.findByRole('dialog', {
      name: 'File already exists',
    });
    expect(uploadProjectFiles).not.toHaveBeenCalled();
    await userEvent.click(
      within(dialog).getByRole('button', { name: 'Import' }),
    );

    await waitFor(() =>
      expect(uploadProjectFiles).toHaveBeenCalledWith(
        'proj-1',
        [file],
        undefined,
      ),
    );
    expect(
      fetchMock.called(`${API_BASE}projects/proj-1/attachments/att-old/`),
    ).toBe(true);
  });

  it('keeps both files under a new name when the name is taken', async () => {
    renderModal(PROJECT, [attachment({ file_name: 'notes.txt' })]);
    await openTab('Files');
    await screen.findByText('notes.txt');

    await userEvent.upload(
      screen.getByTestId('project-files-input'),
      new File(['other content'], 'notes.txt', { type: 'text/plain' }),
    );
    const dialog = await screen.findByRole('dialog', {
      name: 'File already exists',
    });
    await userEvent.click(
      within(dialog).getByRole('radio', { name: /Keep both/ }),
    );
    await userEvent.click(
      within(dialog).getByRole('button', { name: 'Import' }),
    );

    await waitFor(() => expect(uploadProjectFiles).toHaveBeenCalled());
    const [, [uploaded]] = (uploadProjectFiles as Mock).mock.calls[0] as [
      string,
      File[],
    ];
    expect(uploaded.name).toBe('notes 2.txt');
  });
});
