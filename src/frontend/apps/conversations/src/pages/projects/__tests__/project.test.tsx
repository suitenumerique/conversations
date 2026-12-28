import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import fetchMock from 'fetch-mock';
import { MemoryRouter, Route, Routes } from 'react-router';

import { CunninghamLocaleProvider } from '@/core/CunninghamLocaleProvider';
import { projectQueryKey } from '@/features/chat/api/useProject';
import { usePendingChatStore } from '@/features/chat/stores/usePendingChatStore';
import '@/i18n/initI18n';

import ProjectPage from '../project';

const API_BASE = 'http://test.jest/api/v1.0/';

const renderAt = (projectId: string, cachedProject?: object) => {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  if (cachedProject) {
    queryClient.setQueryData(projectQueryKey(projectId), cachedProject);
  }
  return render(
    <MemoryRouter initialEntries={[`/projects/${projectId}`]}>
      <QueryClientProvider client={queryClient}>
        <CunninghamLocaleProvider theme="default">
          <Routes>
            <Route path="/" element={<p>Home page</p>} />
            <Route path="/projects/:id" element={<ProjectPage />} />
            <Route path="/chat" element={<p>New conversation</p>} />
          </Routes>
        </CunninghamLocaleProvider>
      </QueryClientProvider>
    </MemoryRouter>,
  );
};

beforeEach(() => {
  fetchMock.restore();
  usePendingChatStore.getState().setProjectId(null);
});

describe('Project link page', () => {
  it('opens a new conversation in a project the user has access to', async () => {
    fetchMock.get(`${API_BASE}projects/proj-1/`, {
      status: 200,
      body: { id: 'proj-1', title: 'Budget', conversations: [] },
    });
    renderAt('proj-1');

    expect(await screen.findByText('New conversation')).toBeInTheDocument();
    expect(usePendingChatStore.getState().projectId).toBe('proj-1');
  });

  it('says the user has no access to another project', async () => {
    fetchMock.get(`${API_BASE}projects/proj-2/`, {
      status: 404,
      body: { detail: 'Not found.' },
    });
    renderAt('proj-2');

    expect(
      await screen.findByText(
        'You do not have access to this project. Ask one of its administrators to share it with you.',
      ),
    ).toBeInTheDocument();
    await waitFor(() =>
      expect(usePendingChatStore.getState().projectId).toBeNull(),
    );
  });

  it('checks the access again when the project was loaded before', async () => {
    fetchMock.get(`${API_BASE}projects/proj-1/`, {
      status: 404,
      body: { detail: 'Not found.' },
    });
    renderAt('proj-1', { id: 'proj-1', title: 'Budget', conversations: [] });

    expect(
      await screen.findByText(/You do not have access to this project/),
    ).toBeInTheDocument();
    expect(usePendingChatStore.getState().projectId).toBeNull();
  });

  it('going Home drops a project picked before', async () => {
    fetchMock.get(`${API_BASE}projects/proj-2/`, 404);
    usePendingChatStore.getState().setProjectId('proj-1');
    renderAt('proj-2');

    await userEvent.click(await screen.findByRole('button', { name: 'Home' }));

    expect(await screen.findByText('Home page')).toBeInTheDocument();
    expect(usePendingChatStore.getState().projectId).toBeNull();
  });
});
