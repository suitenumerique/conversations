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

describe('ModalCreateProject', () => {
  it('creates the project from its name, then opens its settings', async () => {
    fetchMock.post(`${API_BASE}projects/`, {
      status: 201,
      body: {
        id: 'new-id',
        title: 'Budget',
        icon: 'folder',
        color: 'color_6',
        llm_instructions: '',
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
        conversations: [],
      },
    });
    fetchMock.get(`${API_BASE}projects/new-id/attachments/`, {
      status: 200,
      body: [],
    });
    render(<ModalCreateProject onClose={vi.fn()} />, { wrapper: Wrapper });

    const create = screen.getByRole('button', { name: 'Create project' });
    expect(create).toBeDisabled();
    await userEvent.type(
      screen.getByRole('textbox', { name: 'Project name' }),
      '  Budget ',
    );
    await userEvent.click(create);

    expect(
      await screen.findByRole('dialog', { name: 'Project settings' }),
    ).toBeInTheDocument();
    expect(
      JSON.parse(
        fetchMock.lastOptions(`${API_BASE}projects/`)
          ?.body as unknown as string,
      ) as object,
    ).toEqual({ title: 'Budget', icon: 'folder', color: 'color_6' });
    expect(mockNavigate).toHaveBeenCalledWith('/chat');
    expect(screen.getByRole('textbox', { name: 'Project name' })).toHaveValue(
      'Budget',
    );
  });

  it('stays on the name step and reports a failed creation', async () => {
    fetchMock.post(`${API_BASE}projects/`, {
      status: 400,
      body: { title: ['Too long'] },
    });
    render(<ModalCreateProject onClose={vi.fn()} />, { wrapper: Wrapper });

    await userEvent.type(
      screen.getByRole('textbox', { name: 'Project name' }),
      'Budget',
    );
    await userEvent.click(
      screen.getByRole('button', { name: 'Create project' }),
    );

    await waitFor(() =>
      expect(mockShowToast).toHaveBeenCalledWith(
        'error',
        expect.any(String),
        undefined,
        4000,
      ),
    );
    expect(
      screen.queryByRole('dialog', { name: 'Project settings' }),
    ).not.toBeInTheDocument();
    expect(mockNavigate).not.toHaveBeenCalled();
  });
});
