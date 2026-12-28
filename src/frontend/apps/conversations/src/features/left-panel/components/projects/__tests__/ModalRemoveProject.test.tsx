import { CunninghamProvider } from '@gouvfr-lasuite/ui-components';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import fetchMock from 'fetch-mock';
import type { Mock } from 'vitest';

import { useToast } from '@/components';
import { usePendingChatStore } from '@/features/chat/stores/usePendingChatStore';

import { ModalRemoveProject } from '../ModalRemoveProject';

vi.mock('@/components', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components')>()),
  useToast: vi.fn(),
}));

const { mockNavigate, routerState } = vi.hoisted(() => ({
  mockNavigate: vi.fn(),
  routerState: { pathname: '/' },
}));

vi.mock('react-router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('react-router')>()),
  useNavigate: () => mockNavigate,
  useLocation: () => ({ pathname: routerState.pathname }),
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, options?: Record<string, string>) => {
      if (options) {
        return Object.entries(options).reduce(
          (acc, [k, v]) => acc.replace(`{{${k}}}`, v),
          key,
        );
      }
      return key;
    },
  }),
}));
vi.mock('i18next', () => ({
  t: (key: string, options?: Record<string, string>) => {
    if (options) {
      return Object.entries(options).reduce(
        (acc, [k, v]) => acc.replace(`{{${k}}}`, v),
        key,
      );
    }
    return key;
  },
}));

const API_BASE = 'http://test.jest/api/v1.0/';

const renderWithProviders = (component: React.ReactNode) => {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <CunninghamProvider>{component}</CunninghamProvider>
    </QueryClientProvider>,
  );
};

describe('ModalRemoveProject', () => {
  const mockOnClose = vi.fn();
  const mockShowToast = vi.fn();
  const project = { id: 'proj-123', title: 'My Project' };

  beforeEach(() => {
    vi.clearAllMocks();
    fetchMock.restore();
    routerState.pathname = '/';
    (useToast as Mock).mockReturnValue({
      showToast: mockShowToast,
    });
  });

  it('sends DELETE request on confirm button click', async () => {
    const user = userEvent.setup();
    fetchMock.delete(`${API_BASE}projects/proj-123/`, 204);

    renderWithProviders(
      <ModalRemoveProject onClose={mockOnClose} project={project} />,
    );

    await user.click(screen.getByRole('button', { name: 'Confirm deletion' }));

    await waitFor(() => expect(fetchMock.called()).toBe(true));

    const [url, options] = fetchMock.lastCall()!;
    expect(url).toContain('projects/proj-123/');
    expect(options!.method).toBe('DELETE');
  });

  it('shows success toast and navigates home on success when not on home', async () => {
    const user = userEvent.setup();
    routerState.pathname = '/chat/some-id';
    fetchMock.delete(`${API_BASE}projects/proj-123/`, 204);

    renderWithProviders(
      <ModalRemoveProject onClose={mockOnClose} project={project} />,
    );

    await user.click(screen.getByRole('button', { name: 'Confirm deletion' }));

    await waitFor(() => {
      expect(mockShowToast).toHaveBeenCalledWith(
        'success',
        'The project has been deleted.',
        undefined,
        4000,
      );
    });
    expect(mockNavigate).toHaveBeenCalledWith('/');
    expect(mockOnClose).not.toHaveBeenCalled();
  });

  it('shows success toast and closes modal when already on home', async () => {
    //   verify that when the user is already on /, the component
    // doesn't redundantly navigate - it just closes modal and shows the toast

    const user = userEvent.setup();
    routerState.pathname = '/';
    fetchMock.delete(`${API_BASE}projects/proj-123/`, 204);

    renderWithProviders(
      <ModalRemoveProject onClose={mockOnClose} project={project} />,
    );

    await user.click(screen.getByRole('button', { name: 'Confirm deletion' }));

    await waitFor(() => {
      expect(mockShowToast).toHaveBeenCalledWith(
        'success',
        'The project has been deleted.',
        undefined,
        4000,
      );
    });
    expect(mockOnClose).toHaveBeenCalled();
    expect(mockNavigate).not.toHaveBeenCalled();
  });

  it('drops the deleted project from the chat about to start', async () => {
    const user = userEvent.setup();
    usePendingChatStore.getState().setProjectId('proj-123');
    fetchMock.delete(`${API_BASE}projects/proj-123/`, 204);

    renderWithProviders(
      <ModalRemoveProject onClose={mockOnClose} project={project} />,
    );

    await user.click(screen.getByRole('button', { name: 'Confirm deletion' }));

    await waitFor(() => expect(mockOnClose).toHaveBeenCalled());
    expect(usePendingChatStore.getState().projectId).toBeNull();
  });

  it('keeps another project in the chat about to start', async () => {
    const user = userEvent.setup();
    usePendingChatStore.getState().setProjectId('other-project');
    fetchMock.delete(`${API_BASE}projects/proj-123/`, 204);

    renderWithProviders(
      <ModalRemoveProject onClose={mockOnClose} project={project} />,
    );

    await user.click(screen.getByRole('button', { name: 'Confirm deletion' }));

    await waitFor(() => expect(mockOnClose).toHaveBeenCalled());
    expect(usePendingChatStore.getState().projectId).toBe('other-project');
  });

  it.each([
    ['drops the deleted project', 'other-project', 'proj-123', null],
    ['keeps another project', 'proj-123', 'other-project', 'other-project'],
  ])(
    '%s when it was picked during the deletion',
    async (_, before, during, after) => {
      const user = userEvent.setup();
      usePendingChatStore.getState().setProjectId(before);
      let respond: (status: number) => void = () => {};
      fetchMock.delete(
        `${API_BASE}projects/proj-123/`,
        new Promise<number>((resolve) => {
          respond = resolve;
        }),
      );
      const { unmount } = renderWithProviders(
        <ModalRemoveProject onClose={mockOnClose} project={project} />,
      );

      await user.click(
        screen.getByRole('button', { name: 'Confirm deletion' }),
      );
      // The dialog can be dismissed before the answer
      unmount();
      usePendingChatStore.getState().setProjectId(during);
      respond(204);

      await waitFor(() => expect(mockShowToast).toHaveBeenCalled());
      expect(usePendingChatStore.getState().projectId).toBe(after);
    },
  );
});
