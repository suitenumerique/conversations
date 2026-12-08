import { render, screen, waitFor } from '@testing-library/react';
import fetchMock from 'fetch-mock';
import { MemoryRouter, Route, Routes } from 'react-router';

import { usePendingChatStore } from '@/features/chat/stores/usePendingChatStore';
import { AppWrapper } from '@/tests/utils';

import ProjectPage from '../project';

const API_BASE = 'http://test.jest/api/v1.0/';

const renderAt = (projectId: string) =>
  render(
    <MemoryRouter initialEntries={[`/projects/${projectId}`]}>
      <AppWrapper>
        <Routes>
          <Route path="/projects/:id" element={<ProjectPage />} />
          <Route path="/chat" element={<p>New conversation</p>} />
        </Routes>
      </AppWrapper>
    </MemoryRouter>,
  );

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
});
