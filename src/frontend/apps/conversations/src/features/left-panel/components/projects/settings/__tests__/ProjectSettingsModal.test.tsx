import { CunninghamProvider } from '@gouvfr-lasuite/ui-components';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import fetchMock from 'fetch-mock';
import { PropsWithChildren } from 'react';
import { MemoryRouter } from 'react-router';
import type { Mock } from 'vitest';

import { useToast } from '@/components';
import { uploadProjectFiles } from '@/features/attachments/api/uploadProjectFiles';
import { ProjectAttachment } from '@/features/attachments/api/useProjectAttachments';
import { projectQueryKey } from '@/features/chat/api/useProject';
import { usePendingChatStore } from '@/features/chat/stores/usePendingChatStore';
import { ChatProject, ChatProjectAbilities } from '@/features/chat/types';
import { AppWrapper } from '@/tests/utils';

import { ProjectSettingsModal } from '../ProjectSettingsModal';
import { hashFile } from '../useProjectFileUploads';

vi.mock('@/components', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components')>()),
  useToast: vi.fn(),
}));

const { config } = vi.hoisted(() => ({
  config: { project_files_max_count: 10 },
}));

vi.mock('@/core', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/core')>()),
  useConfig: () => ({
    data: {
      chat_upload_accept: '.txt,.pdf,text/plain,application/pdf',
      project_files_max_count: config.project_files_max_count,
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
  replaces: null,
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
  // What the API returns, when the sidebar project is out of date
  current: ChatProject = project,
) => {
  fetchMock.get(`${API_BASE}projects/${project.id}/`, {
    status: 200,
    body: current,
  });
  fetchMock.get(`${API_BASE}projects/${project.id}/attachments/`, {
    status: 200,
    body: attachments,
  });
  const onClose = vi.fn();
  const { unmount } = render(
    <ProjectSettingsModal project={project} onClose={onClose} />,
    { wrapper: Wrapper },
  );
  return { onClose, unmount };
};

const wasPatched = () =>
  fetchMock.called(`${API_BASE}projects/proj-1/`, 'PATCH');

const patchBody = () =>
  JSON.parse(
    fetchMock.lastOptions(`${API_BASE}projects/proj-1/`, 'PATCH')
      ?.body as unknown as string,
  ) as object;

const openTab = async (name: string) => {
  await userEvent.click(screen.getByRole('tab', { name }));
};

beforeEach(() => {
  vi.clearAllMocks();
  config.project_files_max_count = 10;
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

    await waitFor(() => expect(wasPatched()).toBe(true));
    expect(patchBody()).toEqual({ title: 'Budget 2027' });
    await waitFor(() =>
      expect(
        screen.getByRole('button', { name: 'Save changes' }),
      ).toBeDisabled(),
    );
  });

  it('shows what others changed since the sidebar was loaded', async () => {
    renderModal(PROJECT, [], {
      ...PROJECT,
      title: 'Budget by Bruno',
      llm_instructions: 'Be thorough',
    });

    const name = screen.getByRole('textbox', { name: 'Project name' });
    await waitFor(() => expect(name).toHaveValue('Budget by Bruno'));
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled();
    await openTab('Instructions');
    expect(screen.getByRole('textbox', { name: 'Instructions' })).toHaveValue(
      'Be thorough',
    );
  });

  it('keeps an edit made before the current project is loaded', async () => {
    let respond: (value: object) => void = () => {};
    fetchMock.get(
      `${API_BASE}projects/proj-1/`,
      new Promise((resolve) => {
        respond = resolve;
      }),
    );
    fetchMock.get(`${API_BASE}projects/proj-1/attachments/`, []);
    render(<ProjectSettingsModal project={PROJECT} onClose={vi.fn()} />, {
      wrapper: Wrapper,
    });

    const name = screen.getByRole('textbox', { name: 'Project name' });
    await userEvent.type(name, ' 2027');
    respond({
      status: 200,
      body: { ...PROJECT, title: 'Other', llm_instructions: 'Be thorough' },
    });

    await openTab('Instructions');
    await waitFor(() =>
      expect(screen.getByRole('textbox', { name: 'Instructions' })).toHaveValue(
        'Be thorough',
      ),
    );
    await openTab('General');
    expect(screen.getByRole('textbox', { name: 'Project name' })).toHaveValue(
      'Budget 2027',
    );
  });

  it('keeps a save made before the current project is loaded', async () => {
    let respondFirst: (value: object) => void = () => {};
    const first = new Promise<object>((resolve) => {
      respondFirst = resolve;
    });
    const detailUrl = `${API_BASE}projects/proj-1/`;
    let loads = 0;
    fetchMock.get(detailUrl, () => {
      loads += 1;
      return loads === 1
        ? first
        : { status: 200, body: { ...PROJECT, title: 'Budget 2027' } };
    });
    fetchMock.patch(detailUrl, { status: 200, body: {} });
    fetchMock.get(`${detailUrl}attachments/`, []);
    render(<ProjectSettingsModal project={PROJECT} onClose={vi.fn()} />, {
      wrapper: Wrapper,
    });

    const name = screen.getByRole('textbox', { name: 'Project name' });
    await userEvent.type(name, ' 2027{Enter}');
    await waitFor(() => expect(mockShowToast).toHaveBeenCalled());
    // The answer from before the save arrives last
    await act(async () => {
      respondFirst({ status: 200, body: PROJECT });
      await new Promise((resolve) => setTimeout(resolve, 50));
    });

    expect(name).toHaveValue('Budget 2027');
    expect(loads).toBe(2);
  });

  it('keeps a name typed again while its replacement is being saved', async () => {
    const detailUrl = `${API_BASE}projects/proj-1/`;
    let title = 'Budget';
    fetchMock.get(detailUrl, () => ({
      status: 200,
      body: { ...PROJECT, title },
    }));
    let respond: (value: object) => void = () => {};
    fetchMock.patch(
      detailUrl,
      new Promise<object>((resolve) => {
        respond = resolve;
      }),
    );
    fetchMock.get(`${detailUrl}attachments/`, []);
    const queryClient = new QueryClient();
    render(
      <MemoryRouter>
        <QueryClientProvider client={queryClient}>
          <CunninghamProvider>
            <ProjectSettingsModal project={PROJECT} onClose={vi.fn()} />
          </CunninghamProvider>
        </QueryClientProvider>
      </MemoryRouter>,
    );
    const isLoaded = () =>
      queryClient.getQueryData(projectQueryKey('proj-1')) !== undefined;
    await waitFor(() => expect(isLoaded()).toBe(true));

    const name = screen.getByRole('textbox', { name: 'Project name' });
    await userEvent.type(name, ' 2027{Enter}');
    await waitFor(() => expect(wasPatched()).toBe(true));
    await userEvent.clear(name);
    await userEvent.type(name, 'Budget');
    // The page gets the focus back: the project is loaded again, already updated
    title = 'Budget 2027';
    await act(async () => {
      await queryClient.refetchQueries({ queryKey: projectQueryKey('proj-1') });
      await new Promise((resolve) => setTimeout(resolve, 50));
    });
    expect(name).toHaveValue('Budget');
    await act(async () => {
      respond({ status: 200, body: {} });
      await new Promise((resolve) => setTimeout(resolve, 50));
    });

    expect(name).toHaveValue('Budget');
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeEnabled();
  });

  it('loads the project again when a save fails before it was loaded', async () => {
    const detailUrl = `${API_BASE}projects/proj-1/`;
    let loads = 0;
    fetchMock.get(detailUrl, () => {
      loads += 1;
      return loads === 1
        ? new Promise<object>(() => {})
        : { status: 200, body: { ...PROJECT, llm_instructions: 'By Bruno' } };
    });
    fetchMock.patch(detailUrl, 500);
    fetchMock.get(`${detailUrl}attachments/`, []);
    render(<ProjectSettingsModal project={PROJECT} onClose={vi.fn()} />, {
      wrapper: Wrapper,
    });

    await userEvent.type(
      screen.getByRole('textbox', { name: 'Project name' }),
      ' 2027{Enter}',
    );

    await waitFor(() => expect(loads).toBe(2));
    await openTab('Instructions');
    await waitFor(() =>
      expect(screen.getByRole('textbox', { name: 'Instructions' })).toHaveValue(
        'By Bruno',
      ),
    );
  });

  it.each([
    ['Delete', PROJECT],
    [
      'Leave',
      {
        ...PROJECT,
        abilities: { ...OWNER_ABILITIES, destroy: false, leave: true },
      },
    ],
  ])('blocks %s while a file is uploading', async (action, project) => {
    let finish: () => void = () => {};
    (uploadProjectFiles as Mock).mockReturnValue(
      new Promise<void>((resolve) => {
        finish = resolve;
      }),
    );
    renderModal(project);
    await openTab('Files');
    await userEvent.upload(
      await screen.findByTestId('project-files-input'),
      new File(['plan'], 'plan.txt', { type: 'text/plain' }),
    );
    await waitFor(() => expect(uploadProjectFiles).toHaveBeenCalled());

    await openTab('General');
    expect(screen.getByRole('button', { name: action })).toBeDisabled();

    finish();
    await waitFor(() =>
      expect(screen.getByRole('button', { name: action })).toBeEnabled(),
    );
  });

  it('saves the General tab with Enter, once it can be saved', async () => {
    fetchMock.patch(`${API_BASE}projects/proj-1/`, { status: 200, body: {} });
    renderModal(PROJECT);

    const name = screen.getByRole('textbox', { name: 'Project name' });
    await userEvent.type(name, '{Enter}');
    expect(wasPatched()).toBe(false);

    await userEvent.type(name, ' 2027{Enter}');
    await waitFor(() => expect(wasPatched()).toBe(true));
    expect(patchBody()).toEqual({ title: 'Budget 2027' });
  });

  it('cancel restores the saved values', async () => {
    renderModal(PROJECT);

    const name = screen.getByRole('textbox', { name: 'Project name' });
    await userEvent.clear(name);
    await userEvent.type(name, 'Draft');
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }));

    expect(name).toHaveValue('Budget');
  });

  it('keeps the focus in the dialog when Save or Cancel disables itself', async () => {
    // A browser drops the focus of a button that becomes disabled on the
    // page body, out of the dialog, which then no longer closes on Escape
    fetchMock.patch(`${API_BASE}projects/proj-1/`, { status: 200, body: {} });
    renderModal(PROJECT);
    const dialog = screen.getByRole('dialog', { name: 'Project settings' });
    const name = screen.getByRole('textbox', { name: 'Project name' });

    await userEvent.type(name, ' 2027');
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }));
    expect(dialog).toHaveFocus();

    await userEvent.type(name, ' draft');
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(dialog).toHaveFocus();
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
      name: 'Instructions',
    });
    await userEvent.clear(instructions);
    await userEvent.type(instructions, 'Answer in French');
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    await waitFor(() => expect(wasPatched()).toBe(true));
    expect(patchBody()).toEqual({ llm_instructions: 'Answer in French' });
  });

  it('keeps what is typed while the save is on its way', async () => {
    let respond: (value: object) => void = () => {};
    fetchMock.patch(
      `${API_BASE}projects/proj-1/`,
      new Promise((resolve) => {
        respond = resolve;
      }),
    );
    renderModal(PROJECT);
    await openTab('Instructions');

    const instructions = screen.getByRole('textbox', {
      name: 'Instructions',
    });
    await userEvent.clear(instructions);
    await userEvent.type(instructions, 'Answer in French');
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(wasPatched()).toBe(true));
    await userEvent.type(instructions, ', briefly');
    respond({ status: 200, body: {} });

    await waitFor(() =>
      expect(mockShowToast).toHaveBeenCalledWith(
        'success',
        'The project has been updated.',
        undefined,
        4000,
      ),
    );
    expect(instructions).toHaveValue('Answer in French, briefly');
    // The newer text is not saved yet
    expect(
      screen.getByRole('button', { name: 'Save changes' }),
    ).not.toBeDisabled();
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
    // Not disabled: long instructions must stay scrollable
    const instructions = screen.getByRole('textbox', {
      name: 'Instructions',
    });
    expect(instructions).toHaveAttribute('readonly');
    expect(instructions).toBeEnabled();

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
    const dialog = screen.getByRole('dialog', { name: 'Leave Budget' });
    await userEvent.click(
      within(dialog).getByRole('button', { name: 'Leave' }),
    );

    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(fetchMock.called(`${API_BASE}projects/proj-1/leave/`)).toBe(true);
  });

  it('leaving forgets a new chat started in the project', async () => {
    fetchMock.post(`${API_BASE}projects/proj-1/leave/`, { status: 204 });
    usePendingChatStore.getState().setProjectId('proj-1');
    const { onClose } = renderModal(MEMBER_PROJECT);

    await userEvent.click(screen.getByRole('button', { name: 'Leave' }));
    await userEvent.click(
      within(screen.getByRole('dialog', { name: 'Leave Budget' })).getByRole(
        'button',
        { name: 'Leave' },
      ),
    );

    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(usePendingChatStore.getState().projectId).toBeNull();
  });

  it('leaving forgets a new chat started in the project meanwhile', async () => {
    let respond: (status: number) => void = () => {};
    fetchMock.post(
      `${API_BASE}projects/proj-1/leave/`,
      new Promise<number>((resolve) => {
        respond = resolve;
      }),
    );
    usePendingChatStore.getState().setProjectId(null);
    const { unmount } = renderModal(MEMBER_PROJECT);
    await userEvent.click(screen.getByRole('button', { name: 'Leave' }));
    const dialog = await screen.findByRole('dialog', { name: /Leave/ });
    await userEvent.click(
      within(dialog).getByRole('button', { name: 'Leave' }),
    );

    // The settings can be closed before the answer
    unmount();
    usePendingChatStore.getState().setProjectId('proj-1');
    respond(204);

    await waitFor(() => expect(mockShowToast).toHaveBeenCalled());
    expect(usePendingChatStore.getState().projectId).toBeNull();
  });

  it('reports a file that could not be deleted', async () => {
    fetchMock.delete(`${API_BASE}projects/proj-1/attachments/att-1/`, {
      status: 403,
      body: { detail: 'Forbidden' },
    });
    renderModal(PROJECT, [attachment({})]);
    await openTab('Files');
    await screen.findByText('notes.txt');

    await userEvent.click(
      screen.getByRole('button', { name: 'Remove attachment' }),
    );

    await waitFor(() =>
      expect(mockShowToast).toHaveBeenCalledWith(
        'error',
        'Failed to delete file',
        undefined,
        4000,
      ),
    );
  });

  it('shows a file the malware analysis rejected as rejected, not ready', async () => {
    renderModal(PROJECT, [
      attachment({
        id: 'att-1',
        file_name: 'virus.txt',
        upload_state: 'suspicious',
        index_state: 'not_indexed',
      }),
      attachment({
        id: 'att-2',
        file_name: 'huge.txt',
        upload_state: 'file_too_large_to_analyze',
        index_state: 'not_indexed',
      }),
    ]);
    await openTab('Files');
    await screen.findByText('virus.txt');

    expect(screen.getAllByLabelText('File rejected')).toHaveLength(2);
    expect(screen.queryByLabelText('Ready')).not.toBeInTheDocument();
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
        undefined,
      ),
    );
    expect(
      screen.queryByRole('dialog', { name: /^File already exists/ }),
    ).not.toBeInTheDocument();
  });

  it('detects a duplicate by content, whatever its name, and replaces it', async () => {
    const content = 'same bytes';
    const existing = attachment({
      id: 'att-old',
      file_name: 'old-name.txt',
      content_hash: await hashFile(new File([content], 'any.txt')),
    });
    renderModal(PROJECT, [existing]);
    await openTab('Files');
    await screen.findByText('old-name.txt');

    const file = new File([content], 'new-name.txt', { type: 'text/plain' });
    await userEvent.upload(screen.getByTestId('project-files-input'), file);

    const dialog = await screen.findByRole('dialog', {
      name: /^File already exists/,
    });
    expect(uploadProjectFiles).not.toHaveBeenCalled();
    await userEvent.click(
      within(dialog).getByRole('button', { name: 'Import' }),
    );

    // The backend deletes the old file once the new one is usable
    await waitFor(() =>
      expect(uploadProjectFiles).toHaveBeenCalledWith(
        'proj-1',
        [file],
        undefined,
        'att-old',
      ),
    );
    expect(fetchMock.called(/attachments\/att-old\//)).toBe(false);
  });

  it('replaces a file at the files cap: the replaced one does not count', async () => {
    config.project_files_max_count = 1;
    renderModal(PROJECT, [attachment({ id: 'att-1', file_name: 'notes.txt' })]);
    await openTab('Files');
    await screen.findByText('notes.txt');

    const file = new File(['new notes'], 'notes.txt', { type: 'text/plain' });
    await userEvent.upload(screen.getByTestId('project-files-input'), file);
    const dialog = await screen.findByRole('dialog', {
      name: /^File already exists/,
    });
    await userEvent.click(
      within(dialog).getByRole('button', { name: 'Import' }),
    );

    await waitFor(() =>
      expect(uploadProjectFiles).toHaveBeenCalledWith(
        'proj-1',
        [file],
        undefined,
        'att-1',
      ),
    );
  });

  it('replaces two files at once at the files cap', async () => {
    config.project_files_max_count = 2;
    (uploadProjectFiles as Mock).mockReturnValue(new Promise(() => {}));
    renderModal(PROJECT, [
      attachment({ id: 'att-1', file_name: 'notes.txt' }),
      attachment({ id: 'att-2', file_name: 'plan.txt' }),
    ]);
    await openTab('Files');
    await screen.findByText('notes.txt');

    await userEvent.upload(screen.getByTestId('project-files-input'), [
      new File(['new notes'], 'notes.txt', { type: 'text/plain' }),
      new File(['new plan'], 'plan.txt', { type: 'text/plain' }),
    ]);
    for (const count of [1, 2]) {
      const dialog = await screen.findByRole('dialog', {
        name: /^File already exists/,
      });
      await userEvent.click(
        within(dialog).getByRole('button', { name: 'Import' }),
      );
      await waitFor(() =>
        expect(uploadProjectFiles).toHaveBeenCalledTimes(count),
      );
    }
  });

  it('does not count a file whose replacement is being indexed', async () => {
    config.project_files_max_count = 2;
    renderModal(PROJECT, [
      attachment({ id: 'att-1', file_name: 'notes.txt' }),
      attachment({
        id: 'att-2',
        file_name: 'new.txt',
        index_state: 'indexing',
        replaces: 'att-1',
      }),
    ]);
    await openTab('Files');
    await screen.findByText('notes.txt');

    await userEvent.upload(
      screen.getByTestId('project-files-input'),
      new File(['plan'], 'plan.txt', { type: 'text/plain' }),
    );

    await waitFor(() => expect(uploadProjectFiles).toHaveBeenCalled());
  });

  it('refreshes the list after a failed upload', async () => {
    (uploadProjectFiles as Mock).mockRejectedValue(new Error('network'));
    renderModal(PROJECT, [attachment({})]);
    await openTab('Files');
    await screen.findByText('notes.txt');
    const listUrl = `${API_BASE}projects/proj-1/attachments/`;
    expect(fetchMock.calls(listUrl)).toHaveLength(1);

    await userEvent.upload(
      screen.getByTestId('project-files-input'),
      new File(['plan'], 'plan.txt', { type: 'text/plain' }),
    );

    await waitFor(() => expect(fetchMock.calls(listUrl)).toHaveLength(2));
    expect(mockShowToast).toHaveBeenCalledWith(
      'error',
      'Failed to upload file',
      undefined,
      4000,
    );
  });

  it('says that a file is being indexed', async () => {
    renderModal(PROJECT, [
      attachment({ id: 'att-1', index_state: 'indexing' }),
      attachment({ id: 'att-2', file_name: 'plan.txt' }),
    ]);
    await openTab('Files');
    await screen.findByText('notes.txt');

    const [busy, ready] = screen.getAllByTestId('project-file-row');
    expect(busy).toHaveTextContent(/notes.txt\s*– Indexing/);
    expect(ready).not.toHaveTextContent('Indexing');
  });

  it('shows a same-name replacement as processing while it uploads', async () => {
    (uploadProjectFiles as Mock).mockReturnValue(new Promise(() => {}));
    renderModal(PROJECT, [attachment({ file_name: 'notes.txt' })]);
    await openTab('Files');
    await screen.findByText('notes.txt');

    await userEvent.upload(
      screen.getByTestId('project-files-input'),
      new File(['new notes'], 'notes.txt', { type: 'text/plain' }),
    );
    const dialog = await screen.findByRole('dialog', {
      name: /^File already exists/,
    });
    await userEvent.click(
      within(dialog).getByRole('button', { name: 'Import' }),
    );

    expect(await screen.findByLabelText('Processing file')).toBeInTheDocument();
    expect(screen.getAllByTestId('project-file-row')).toHaveLength(2);
  });

  it('asks about a duplicate found after leaving the Files tab, and stays open until then', async () => {
    let finishReading: (content: ArrayBuffer) => void = () => {};
    const file = new File(['new notes'], 'notes.txt', { type: 'text/plain' });
    file.arrayBuffer = () =>
      new Promise((resolve) => {
        finishReading = resolve;
      });
    const { onClose } = renderModal(PROJECT, [
      attachment({ file_name: 'notes.txt' }),
    ]);
    await openTab('Files');
    await screen.findByText('notes.txt');

    await userEvent.upload(screen.getByTestId('project-files-input'), file);
    await openTab('General');
    await userEvent.keyboard('{Escape}');
    expect(onClose).not.toHaveBeenCalled();

    finishReading(new ArrayBuffer(0));
    const dialog = await screen.findByRole('dialog', {
      name: /^File already exists/,
    });
    await userEvent.click(
      within(dialog).getByRole('button', { name: 'Cancel' }),
    );

    // Nothing left to process: the settings close again
    await waitFor(() =>
      expect(
        screen.queryByRole('dialog', { name: /^File already exists/ }),
      ).not.toBeInTheDocument(),
    );
    screen.getByRole('dialog', { name: 'Project settings' }).focus();
    await userEvent.keyboard('{Escape}');
    await waitFor(() => expect(onClose).toHaveBeenCalled());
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
      name: /^File already exists/,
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

  it('asks about a second selection only once the first conflict is answered', async () => {
    renderModal(PROJECT, [
      attachment({ id: 'att-1', file_name: 'notes.txt' }),
      attachment({ id: 'att-2', file_name: 'plan.txt' }),
    ]);
    await openTab('Files');
    await screen.findByText('notes.txt');
    const input = screen.getByTestId('project-files-input');

    await userEvent.upload(
      input,
      new File(['other notes'], 'notes.txt', { type: 'text/plain' }),
    );
    await screen.findByRole('dialog', { name: /^File already exists/ });
    await userEvent.upload(
      input,
      new File(['other plan'], 'plan.txt', { type: 'text/plain' }),
    );

    const keepBoth = async () => {
      const dialog = await screen.findByRole('dialog', {
        name: /^File already exists/,
      });
      await userEvent.click(
        within(dialog).getByRole('radio', { name: /Keep both/ }),
      );
      await userEvent.click(
        within(dialog).getByRole('button', { name: 'Import' }),
      );
    };
    await keepBoth();
    await waitFor(() => expect(uploadProjectFiles).toHaveBeenCalledTimes(1));
    await keepBoth();

    await waitFor(() => expect(uploadProjectFiles).toHaveBeenCalledTimes(2));
    const calls = (uploadProjectFiles as Mock).mock.calls as [string, File[]][];
    const names = calls.map(([, [file]]) => file.name);
    expect(names).toEqual(['notes 2.txt', 'plan 2.txt']);
  });
});
