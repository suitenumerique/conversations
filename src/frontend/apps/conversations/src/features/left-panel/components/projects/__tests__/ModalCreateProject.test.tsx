import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import fetchMock from 'fetch-mock';
import { PropsWithChildren } from 'react';
import { MemoryRouter } from 'react-router';
import type { Mock } from 'vitest';

import { useToast } from '@/components';
import { AppWrapper } from '@/tests/utils';

import { ModalCreateProject } from '../ModalCreateProject';

const { mockNavigate } = vi.hoisted(() => ({ mockNavigate: vi.fn() }));

vi.mock('react-router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('react-router')>()),
  useNavigate: () => mockNavigate,
}));

vi.mock('@/components', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components')>()),
  useToast: vi.fn(),
}));

vi.mock('@/core', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/core')>()),
  useConfig: () => ({ data: {} }),
  useFeatureEnabled: () => true,
}));

const API_BASE = 'http://test.jest/api/v1.0/';

const Wrapper = ({ children }: PropsWithChildren) => (
  <MemoryRouter>
    <AppWrapper>{children}</AppWrapper>
  </MemoryRouter>
);

const mockShowToast = vi.fn();

beforeEach(() => {
  vi.clearAllMocks();
  fetchMock.restore();
  (useToast as Mock).mockReturnValue({ showToast: mockShowToast });
});

const CREATED = {
  id: 'new-id',
  title: 'Budget',
  icon: 'folder',
  color: 'color_6',
  llm_instructions: 'Be brief',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  conversations: [],
};

const openTab = async (name: string) => {
  await userEvent.click(screen.getByRole('tab', { name }));
};

const createBody = () =>
  JSON.parse(
    fetchMock.lastOptions(`${API_BASE}projects/`)?.body as unknown as string,
  ) as object;

describe('ModalCreateProject', () => {
  it('opens the settings of a project not saved yet', async () => {
    const onClose = vi.fn();
    render(<ModalCreateProject onClose={onClose} />, { wrapper: Wrapper });

    expect(
      screen.getByRole('dialog', { name: 'Project settings' }),
    ).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Project name' })).toHaveValue(
      '',
    );
    expect(screen.getByRole('textbox', { name: 'Project name' })).toHaveFocus();
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled();
    expect(
      screen.queryByRole('button', { name: 'Delete' }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Leave' }),
    ).not.toBeInTheDocument();

    await openTab('Files');
    expect(
      screen.getByText('Save the project to add files.'),
    ).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Import from computer' }),
    ).toBeDisabled();

    await userEvent.keyboard('{Escape}');
    expect(onClose).toHaveBeenCalled();
    expect(fetchMock.calls()).toHaveLength(0);
  });

  it('creates the project with both drafts on the first save', async () => {
    fetchMock.post(`${API_BASE}projects/`, { status: 201, body: CREATED });
    fetchMock.get(`${API_BASE}projects/new-id/`, {
      status: 200,
      body: CREATED,
    });
    fetchMock.get(`${API_BASE}projects/new-id/attachments/`, {
      status: 200,
      body: [],
    });
    render(<ModalCreateProject onClose={vi.fn()} />, { wrapper: Wrapper });

    await openTab('Instructions');
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled();
    await userEvent.type(
      screen.getByRole('textbox', { name: 'Instructions' }),
      ' Be brief ',
    );
    await openTab('General');
    await userEvent.type(
      screen.getByRole('textbox', { name: 'Project name' }),
      '  Budget ',
    );
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    await waitFor(() => expect(mockNavigate).toHaveBeenCalledWith('/chat'));
    expect(createBody()).toEqual({
      title: 'Budget',
      icon: 'folder',
      color: 'color_6',
      llm_instructions: 'Be brief',
    });
    expect(mockShowToast).toHaveBeenCalledWith(
      'success',
      'The project has been created.',
      undefined,
      4000,
    );
    // The settings stay open on the saved project
    expect(screen.getByRole('textbox', { name: 'Project name' })).toHaveValue(
      'Budget',
    );
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled();
    await openTab('Files');
    expect(
      await screen.findByRole('button', { name: 'Import from computer' }),
    ).toBeEnabled();
  });

  it('creates the project from the Instructions tab once it has a name', async () => {
    fetchMock.post(`${API_BASE}projects/`, { status: 201, body: CREATED });
    fetchMock.get(`${API_BASE}projects/new-id/`, {
      status: 200,
      body: CREATED,
    });
    fetchMock.get(`${API_BASE}projects/new-id/attachments/`, {
      status: 200,
      body: [],
    });
    render(<ModalCreateProject onClose={vi.fn()} />, { wrapper: Wrapper });

    await userEvent.type(
      screen.getByRole('textbox', { name: 'Project name' }),
      'Budget',
    );
    await openTab('Instructions');
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    await waitFor(() => expect(mockNavigate).toHaveBeenCalledWith('/chat'));
    expect(createBody()).toEqual({
      title: 'Budget',
      icon: 'folder',
      color: 'color_6',
      llm_instructions: '',
    });
  });

  it('creates the project with Enter, then deletes it under its new name', async () => {
    let title = 'Test';
    fetchMock.post(`${API_BASE}projects/`, {
      status: 201,
      body: { ...CREATED, title },
    });
    fetchMock.get(`${API_BASE}projects/new-id/`, () => ({
      status: 200,
      body: { ...CREATED, title },
    }));
    fetchMock.patch(`${API_BASE}projects/new-id/`, () => {
      title = 'Budget';
      return { status: 200, body: {} };
    });
    fetchMock.get(`${API_BASE}projects/new-id/attachments/`, []);
    render(<ModalCreateProject onClose={vi.fn()} />, { wrapper: Wrapper });

    const name = screen.getByRole('textbox', { name: 'Project name' });
    await userEvent.type(name, 'Test{Enter}');
    await waitFor(() => expect(mockNavigate).toHaveBeenCalledWith('/chat'));

    await userEvent.clear(name);
    await userEvent.type(name, 'Budget{Enter}');
    await waitFor(() =>
      expect(mockShowToast).toHaveBeenCalledWith(
        'success',
        'The project has been updated.',
        undefined,
        4000,
      ),
    );
    await userEvent.click(screen.getByRole('button', { name: 'Delete' }));

    expect(await screen.findByText('Delete Budget')).toBeInTheDocument();
  });

  it('keeps the drafts and reports a failed creation', async () => {
    fetchMock.post(`${API_BASE}projects/`, {
      status: 400,
      body: { title: ['Too long'] },
    });
    render(<ModalCreateProject onClose={vi.fn()} />, { wrapper: Wrapper });

    await userEvent.type(
      screen.getByRole('textbox', { name: 'Project name' }),
      'Budget',
    );
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    await waitFor(() =>
      expect(mockShowToast).toHaveBeenCalledWith(
        'error',
        expect.any(String),
        undefined,
        4000,
      ),
    );
    expect(mockNavigate).not.toHaveBeenCalled();
    expect(screen.getByRole('textbox', { name: 'Project name' })).toHaveValue(
      'Budget',
    );
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeEnabled();
    await openTab('Files');
    expect(
      screen.getByText('Save the project to add files.'),
    ).toBeInTheDocument();
  });
});
