import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import type { Mock } from 'vitest';

import { useFeatureEnabled } from '@/core';
import { ChatProject, ChatProjectAbilities } from '@/features/chat/types';
import { AppWrapper } from '@/tests/utils';

import { ProjectItemActions } from '../ProjectItemActions';

vi.mock('@/core', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/core')>()),
  useFeatureEnabled: vi.fn(),
}));

const ABILITIES: ChatProjectAbilities = {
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

const project = (abilities: Partial<ChatProjectAbilities>): ChatProject => ({
  id: 'proj-1',
  title: 'Budget',
  icon: 'folder',
  color: 'color_6',
  llm_instructions: '',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  conversations: [],
  abilities: { ...ABILITIES, ...abilities },
});

const openMenu = async (p: ChatProject) => {
  render(
    <MemoryRouter>
      <AppWrapper>
        <ProjectItemActions project={p} />
      </AppWrapper>
    </MemoryRouter>,
  );
  await userEvent.click(
    screen.getByTestId('project-item-actions-button-proj-1'),
  );
};

beforeEach(() => {
  vi.clearAllMocks();
  (useFeatureEnabled as Mock).mockReturnValue(true);
});

describe('ProjectItemActions', () => {
  it('offers to share to those who see the accesses', async () => {
    await openMenu(project({ accesses_view: true, destroy: true }));

    expect(screen.getByRole('menuitem', { name: 'Share' })).toBeInTheDocument();
    expect(
      screen.getByRole('menuitem', { name: 'Delete project' }),
    ).toBeInTheDocument();
  });

  it('only shows the settings to a member', async () => {
    await openMenu(project({}));

    expect(
      screen.getByRole('menuitem', { name: 'Project settings' }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('menuitem', { name: 'Share' }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('menuitem', { name: 'Delete project' }),
    ).not.toBeInTheDocument();
  });

  it('hides sharing without the flag', async () => {
    (useFeatureEnabled as Mock).mockReturnValue(false);
    await openMenu(project({ accesses_view: true }));

    expect(useFeatureEnabled).toHaveBeenCalledWith('project-sharing');
    expect(
      screen.queryByRole('menuitem', { name: 'Share' }),
    ).not.toBeInTheDocument();
  });
});
