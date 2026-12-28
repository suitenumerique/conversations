import { CunninghamProvider } from '@gouvfr-lasuite/ui-components';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { usePendingChatStore } from '@/features/chat/stores/usePendingChatStore';
import { ChatProject } from '@/features/chat/types';

import { LeftPanelProjectItem } from '../LeftPanelProjectItem';

const { mockNavigate } = vi.hoisted(() => ({ mockNavigate: vi.fn() }));

vi.mock('react-router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('react-router')>()),
  useNavigate: () => mockNavigate,
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string) => key,
  }),
}));
vi.mock('i18next', () => ({
  t: (key: string) => key,
}));

// Stub child components that pull in heavy dependencies
vi.mock('@/features/left-panel/components/projects/ProjectItemActions', () => ({
  ProjectItemActions: () => null,
}));
vi.mock('@/features/left-panel/components/ConversationItemActions', () => ({
  ConversationItemActions: () => null,
}));

const renderWithProviders = (component: React.ReactNode) =>
  render(<CunninghamProvider>{component}</CunninghamProvider>);

const makeProject = (overrides?: Partial<ChatProject>): ChatProject => ({
  id: 'proj-1',
  title: 'Design System',
  icon: 'folder',
  color: 'color_6',
  llm_instructions: '',
  created_at: '2025-01-01T00:00:00Z',
  updated_at: '2025-01-01T00:00:00Z',
  conversations: [
    { id: 'conv-1', title: 'Colors discussion' },
    { id: 'conv-2', title: 'Typography' },
  ],
  ...overrides,
});

describe('LeftPanelProjectItem', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    usePendingChatStore.setState({
      projectId: null,
      input: '',
      files: null,
      hasProjectInstructions: false,
    });
  });

  it('renders project title and starts collapsed', () => {
    renderWithProviders(<LeftPanelProjectItem project={makeProject()} />);

    expect(screen.getByText('Design System')).toBeInTheDocument();
    expect(screen.queryByText('Colors discussion')).not.toBeInTheDocument();
    expect(
      screen.getByRole('button', {
        name: 'Toggle conversations for Design System',
      }),
    ).toHaveAttribute('aria-expanded', 'false');
  });

  it('expands on arrow click and shows conversations', async () => {
    const user = userEvent.setup();
    renderWithProviders(<LeftPanelProjectItem project={makeProject()} />);

    await user.click(
      screen.getByRole('button', {
        name: 'Toggle conversations for Design System',
      }),
    );

    expect(screen.getByText('Colors discussion')).toBeInTheDocument();
    expect(screen.getByText('Typography')).toBeInTheDocument();
    expect(
      screen.getByRole('button', {
        name: 'Toggle conversations for Design System',
      }),
    ).toHaveAttribute('aria-expanded', 'true');
  });

  it('auto-expands when currentConversationId matches a project conversation', () => {
    renderWithProviders(
      <LeftPanelProjectItem
        project={makeProject()}
        currentConversationId="conv-1"
      />,
    );

    expect(screen.getByText('Colors discussion')).toBeInTheDocument();
    expect(
      screen.getByRole('button', {
        name: 'Toggle conversations for Design System',
      }),
    ).toHaveAttribute('aria-expanded', 'true');
  });

  it('says that a project is shared in the name of its button', () => {
    renderWithProviders(
      <LeftPanelProjectItem project={makeProject({ accesses_count: 3 })} />,
    );

    expect(
      screen.getByRole('button', {
        name: /^Start new conversation in Design System\. Shared with/,
      }),
    ).toBeInTheDocument();
  });

  it('clicking project title starts a new conversation', async () => {
    const user = userEvent.setup();
    renderWithProviders(<LeftPanelProjectItem project={makeProject()} />);

    await user.click(
      screen.getByRole('button', {
        name: 'Start new conversation in Design System',
      }),
    );

    expect(usePendingChatStore.getState().projectId).toBe('proj-1');
    expect(mockNavigate).toHaveBeenCalledWith('/chat');
    expect(screen.queryByText('Colors discussion')).not.toBeInTheDocument();
  });
});
