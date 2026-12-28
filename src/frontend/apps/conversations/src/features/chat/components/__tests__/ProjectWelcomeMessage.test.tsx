import { CunninghamProvider } from '@gouvfr-lasuite/ui-components';
import {
  InfiniteData,
  QueryClient,
  QueryClientProvider,
} from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import fetchMock from 'fetch-mock';

import {
  KEY_LIST_PROJECT,
  ProjectsResponse,
} from '@/features/chat/api/useProjects';
import { usePendingChatStore } from '@/features/chat/stores/usePendingChatStore';
import { ChatProject } from '@/features/chat/types';

import { ProjectWelcomeMessage } from '../ProjectWelcomeMessage';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string) => key,
  }),
}));
vi.mock('i18next', () => ({
  t: (key: string) => key,
}));

const makeProject = (overrides?: Partial<ChatProject>): ChatProject => ({
  id: 'proj-1',
  title: 'Design System',
  icon: 'folder',
  color: 'color_6',
  llm_instructions: '',
  created_at: '2025-01-01T00:00:00Z',
  updated_at: '2025-01-01T00:00:00Z',
  conversations: [],
  ...overrides,
});

const renderWithCache = (
  projectId: string | null,
  cachedProjects: ChatProject[],
) => {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });

  if (cachedProjects.length > 0) {
    const cacheData: InfiniteData<ProjectsResponse> = {
      pages: [
        {
          count: cachedProjects.length,
          results: cachedProjects,
          next: null,
          previous: null,
        },
      ],
      pageParams: [1],
    };
    queryClient.setQueryData([KEY_LIST_PROJECT, { page: 1 }], cacheData);
  }

  usePendingChatStore.setState({ projectId });

  return render(
    <QueryClientProvider client={queryClient}>
      <CunninghamProvider>
        <ProjectWelcomeMessage fallback={<span>Welcome fallback</span>} />
      </CunninghamProvider>
    </QueryClientProvider>,
  );
};

describe('ProjectWelcomeMessage', () => {
  beforeEach(() => {
    fetchMock.restore();
    fetchMock.catch(404);
    usePendingChatStore.setState({
      projectId: null,
      input: '',
      files: null,
      hasProjectInstructions: false,
    });
  });

  it('renders project title when projectId matches a cached project', () => {
    renderWithCache('proj-1', [makeProject()]);

    expect(screen.getByText('Design System')).toBeInTheDocument();
    expect(screen.queryByText('Welcome fallback')).not.toBeInTheDocument();
  });

  it('renders fallback when no project found in cache', () => {
    renderWithCache('proj-unknown', [makeProject()]);

    expect(screen.getByText('Welcome fallback')).toBeInTheDocument();
    expect(screen.queryByText('Design System')).not.toBeInTheDocument();
  });

  it('loads a project missing from the first page of the list', async () => {
    fetchMock.get('http://test.jest/api/v1.0/projects/proj-21/', {
      status: 200,
      body: makeProject({ id: 'proj-21', title: 'Shared by link' }),
    });
    renderWithCache('proj-21', [makeProject()]);

    expect(await screen.findByText('Shared by link')).toBeInTheDocument();
  });

  it('renders fallback when projectId is null', () => {
    renderWithCache(null, [makeProject()]);

    expect(screen.getByText('Welcome fallback')).toBeInTheDocument();
  });
});
