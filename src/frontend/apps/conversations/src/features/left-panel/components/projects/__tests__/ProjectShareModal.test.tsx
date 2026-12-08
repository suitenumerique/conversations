import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import fetchMock from 'fetch-mock';
import type { Mock } from 'vitest';

import { useToast } from '@/components';
import {
  ProjectAccess,
  ProjectInvitation,
} from '@/features/chat/api/useProjectSharing';
import { ChatProject, ChatProjectAbilities } from '@/features/chat/types';
import { AppWrapper } from '@/tests/utils';

import { ProjectShareModal } from '../ProjectShareModal';

vi.mock('@/components', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components')>()),
  useToast: vi.fn(),
}));

// The ui-kit share modal sizes its lists with a ResizeObserver, absent from jsdom
vi.stubGlobal(
  'ResizeObserver',
  class {
    observe() {}
    unobserve() {}
    disconnect() {}
  },
);

const API_BASE = 'http://test.jest/api/v1.0/';
const ACCESSES_URL = `${API_BASE}projects/proj-1/accesses/`;
const INVITATIONS_URL = `${API_BASE}projects/proj-1/invitations/`;

const ADMIN_ABILITIES: ChatProjectAbilities = {
  retrieve: true,
  chat: true,
  update: true,
  partial_update: true,
  destroy: false,
  attachments_list: true,
  attachments_manage: true,
  accesses_view: true,
  accesses_manage: true,
  leave: true,
};

const PROJECT: ChatProject = {
  id: 'proj-1',
  title: 'Budget',
  icon: 'folder',
  color: 'color_6',
  llm_instructions: '',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  conversations: [],
  user_role: 'admin',
  accesses_count: 2,
  abilities: ADMIN_ABILITIES,
};

const OWNER_ACCESS: ProjectAccess = {
  id: 'acc-owner',
  role: 'owner',
  user: { id: 'u-owner', full_name: 'Olga Owner', email: 'olga@example.com' },
  abilities: {
    destroy: false,
    update: false,
    partial_update: false,
    set_role_to: [],
  },
};

const MEMBER_ACCESS: ProjectAccess = {
  id: 'acc-member',
  role: 'member',
  user: { id: 'u-member', full_name: 'Max Member', email: 'max@example.com' },
  abilities: {
    destroy: true,
    update: true,
    partial_update: true,
    set_role_to: ['admin'],
  },
};

const INVITATION: ProjectInvitation = {
  id: 'inv-1',
  email: 'new@example.org',
  role: 'member',
  created_at: '2026-01-01T00:00:00Z',
  is_expired: false,
  abilities: {
    destroy: true,
    update: true,
    partial_update: true,
    set_role_to: ['admin'],
  },
};

const page = <T,>(results: T[]) => ({
  count: results.length,
  next: null,
  previous: null,
  results,
});

const mockShowToast = vi.fn();

const renderModal = (project: ChatProject = PROJECT) => {
  fetchMock.get(`${ACCESSES_URL}?page_size=100`, {
    status: 200,
    body: page([OWNER_ACCESS, MEMBER_ACCESS]),
  });
  fetchMock.get(`${INVITATIONS_URL}?page_size=100`, {
    status: 200,
    body: page([INVITATION]),
  });
  render(<ProjectShareModal project={project} onClose={vi.fn()} />, {
    wrapper: AppWrapper,
  });
};

const openRoleMenu = async (name: string) => {
  await userEvent.click(
    within(screen.getByTestId('members-list')).getByRole('button', { name }),
  );
};

beforeEach(() => {
  vi.clearAllMocks();
  fetchMock.restore();
  (useToast as Mock).mockReturnValue({ showToast: mockShowToast });
});

describe('ProjectShareModal', () => {
  it('lists the accesses and the pending invitations', async () => {
    renderModal();

    expect(await screen.findByText('Max Member')).toBeInTheDocument();
    expect(screen.getByText('Olga Owner')).toBeInTheDocument();
    expect(screen.getByText('new@example.org')).toBeInTheDocument();
  });

  it("does not let an admin change an owner's role", async () => {
    renderModal();
    await screen.findByText('Olga Owner');

    await openRoleMenu('Owner');

    expect(
      screen.getByText('Only owners can change the role of an owner.'),
    ).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: /Member/ })).toHaveAttribute(
      'aria-disabled',
      'true',
    );
  });

  it('changes a role the backend allows', async () => {
    fetchMock.patch(`${ACCESSES_URL}acc-member/`, {
      status: 200,
      body: { ...MEMBER_ACCESS, role: 'admin' },
    });
    renderModal();
    await screen.findByText('Max Member');

    await openRoleMenu('Member');
    await userEvent.click(
      screen.getByRole('menuitem', { name: /Administrator/ }),
    );

    await waitFor(() =>
      expect(fetchMock.called(`${ACCESSES_URL}acc-member/`)).toBe(true),
    );
    expect(
      JSON.parse(
        fetchMock.lastOptions(`${ACCESSES_URL}acc-member/`)
          ?.body as unknown as string,
      ) as object,
    ).toEqual({ role: 'admin' });
  });

  it('adds a found user as an access', async () => {
    fetchMock.get(`begin:${API_BASE}users/`, {
      status: 200,
      body: [{ id: 'u-new', full_name: 'Nina New', email: 'nina@example.com' }],
    });
    fetchMock.post(ACCESSES_URL, { status: 201, body: {} });
    renderModal();
    await screen.findByText('Max Member');

    await userEvent.type(screen.getByRole('combobox'), 'Nina');
    await userEvent.click(
      await screen.findByRole('option', { name: /Nina New/ }),
    );
    await userEvent.click(screen.getByRole('button', { name: 'Share' }));

    await waitFor(() => expect(fetchMock.called(ACCESSES_URL)).toBe(true));
    expect(
      JSON.parse(
        fetchMock.lastOptions(ACCESSES_URL)?.body as unknown as string,
      ) as object,
    ).toEqual({ user: 'u-new', role: 'member' });
    expect(fetchMock.lastUrl(`begin:${API_BASE}users/`)).toBe(
      `${API_BASE}users/?q=Nina&project_id=proj-1`,
    );
  });

  it('invites an email without an account', async () => {
    fetchMock.get(`begin:${API_BASE}users/`, { status: 200, body: [] });
    fetchMock.post(INVITATIONS_URL, { status: 201, body: {} });
    renderModal();
    await screen.findByText('Max Member');

    await userEvent.type(screen.getByRole('combobox'), 'someone@example.org');
    await userEvent.click(
      await screen.findByRole('option', { name: /someone@example.org/ }),
    );
    await userEvent.click(screen.getByRole('button', { name: 'Share' }));

    await waitFor(() => expect(fetchMock.called(INVITATIONS_URL)).toBe(true));
    expect(
      JSON.parse(
        fetchMock.lastOptions(INVITATIONS_URL)?.body as unknown as string,
      ) as object,
    ).toEqual({ email: 'someone@example.org', role: 'member' });
  });

  it('reports a refused change', async () => {
    fetchMock.delete(`${ACCESSES_URL}acc-member/`, {
      status: 403,
      body: { detail: 'You cannot remove this access.' },
    });
    renderModal();
    await screen.findByText('Max Member');

    await openRoleMenu('Member');
    await userEvent.click(
      screen.getByRole('menuitem', { name: /Remove access/ }),
    );

    await waitFor(() =>
      expect(mockShowToast).toHaveBeenCalledWith(
        'error',
        'You cannot remove this access.',
        undefined,
        4000,
      ),
    );
  });
});
