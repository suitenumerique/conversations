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

let mockMe: { id: string } | undefined;
vi.mock('@/features/auth/api', () => ({
  useAuthQuery: () => ({ data: mockMe }),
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

const OWNER_INVITATION: ProjectInvitation = {
  ...INVITATION,
  id: 'inv-owner',
  email: 'boss@example.org',
  role: 'owner',
  abilities: {
    destroy: false,
    update: false,
    partial_update: false,
    set_role_to: [],
  },
};

const ADMIN_SELF_ACCESS: ProjectAccess = {
  id: 'acc-me',
  role: 'admin',
  user: { id: 'u-me', full_name: 'Ada Admin', email: 'ada@example.com' },
  abilities: {
    destroy: true,
    update: true,
    partial_update: true,
    set_role_to: ['member'],
  },
};

const page = <T,>(results: T[]) => ({
  count: results.length,
  next: null,
  previous: null,
  results,
});

const mockShowToast = vi.fn();

const renderModal = (
  project: ChatProject = PROJECT,
  {
    accesses = [OWNER_ACCESS, MEMBER_ACCESS],
    invitations = [INVITATION],
  }: { accesses?: ProjectAccess[]; invitations?: ProjectInvitation[] } = {},
) => {
  fetchMock.get(`${ACCESSES_URL}?page_size=100&page=1`, {
    status: 200,
    body: page(accesses),
  });
  fetchMock.get(`${INVITATIONS_URL}?page_size=100&page=1`, {
    status: 200,
    body: page(invitations),
  });
  const onClose = vi.fn();
  render(<ProjectShareModal project={project} onClose={onClose} />, {
    wrapper: AppWrapper,
  });
  return { onClose };
};

const openRoleMenu = async (name: string) => {
  await userEvent.click(
    within(screen.getByTestId('members-list')).getByRole('button', { name }),
  );
};

const confirmRemoval = async () => {
  const dialog = await screen.findByRole('dialog', {
    name: 'Remove Max Member',
  });
  await userEvent.click(
    within(dialog).getByRole('button', { name: 'Remove access' }),
  );
};

beforeEach(() => {
  vi.clearAllMocks();
  fetchMock.restore();
  mockMe = undefined;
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
    await userEvent.click(screen.getByRole('menuitem', { name: /Admin/ }));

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

  it('removes an access only once confirmed', async () => {
    const url = `${ACCESSES_URL}acc-member/`;
    fetchMock.delete(url, 204);
    renderModal();
    await screen.findByText('Max Member');
    const askRemoval = async () => {
      await openRoleMenu('Member');
      await userEvent.click(
        screen.getByRole('menuitem', { name: /Remove access/ }),
      );
      return screen.findByRole('dialog', { name: 'Remove Max Member' });
    };

    const dialog = await askRemoval();
    expect(dialog).toHaveTextContent('Remove Max Member');
    expect(dialog).toHaveTextContent('will not bring those chats back');
    await userEvent.click(
      within(dialog).getByRole('button', { name: 'Cancel' }),
    );
    expect(fetchMock.called(url)).toBe(false);

    await askRemoval();
    await confirmRemoval();
    await waitFor(() => expect(fetchMock.called(url, 'DELETE')).toBe(true));
    await waitFor(() =>
      expect(
        screen.queryByRole('dialog', { name: 'Remove Max Member' }),
      ).not.toBeInTheDocument(),
    );
  });

  it('lists the people of every page', async () => {
    fetchMock.get(`${ACCESSES_URL}?page_size=100&page=2`, {
      status: 200,
      body: page([MEMBER_ACCESS]),
    });
    fetchMock.get(`${ACCESSES_URL}?page_size=100&page=1`, {
      status: 200,
      body: {
        ...page([OWNER_ACCESS]),
        next: `${ACCESSES_URL}?page=2&page_size=100`,
      },
    });
    fetchMock.get(`${INVITATIONS_URL}?page_size=100&page=1`, page([]));
    render(<ProjectShareModal project={PROJECT} onClose={vi.fn()} />, {
      wrapper: AppWrapper,
    });

    expect(await screen.findByText('Max Member')).toBeInTheDocument();
    expect(screen.getByText('Olga Owner')).toBeInTheDocument();
  });

  it.each([
    ['accesses', 500, 200],
    ['invitations', 200, 500],
  ])(
    'says that the %s could not be loaded',
    async (_, accessesStatus, invitationsStatus) => {
      fetchMock.get(`${ACCESSES_URL}?page_size=100&page=1`, {
        status: accessesStatus,
        body: page([OWNER_ACCESS]),
      });
      fetchMock.get(`${INVITATIONS_URL}?page_size=100&page=1`, {
        status: invitationsStatus,
        body: page([INVITATION]),
      });
      render(<ProjectShareModal project={PROJECT} onClose={vi.fn()} />, {
        wrapper: AppWrapper,
      });

      expect(await screen.findByRole('alert')).toHaveTextContent(
        'could not be loaded',
      );
    },
  );

  it('uses the texts of the design', async () => {
    renderModal();
    await screen.findByText('Max Member');

    expect(screen.getByText('Budget')).toBeInTheDocument();
    expect(screen.getByPlaceholderText('Search for...')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    await openRoleMenu('Member');
    expect(
      screen.getByText('Can start chats in the project'),
    ).toBeInTheDocument();
    expect(
      screen.getByText('Can edit the project and manage access'),
    ).toBeInTheDocument();
  });

  it('does not send the last owner to Leave, which they do not have', async () => {
    mockMe = { id: 'u-owner' };
    renderModal(
      {
        ...PROJECT,
        user_role: 'owner',
        abilities: { ...ADMIN_ABILITIES, destroy: true, leave: false },
      },
      { accesses: [OWNER_ACCESS, MEMBER_ACCESS] },
    );
    await screen.findByText('Olga Owner');

    await openRoleMenu('Owner');

    expect(
      screen.getByText('A project needs at least one owner.'),
    ).toBeInTheDocument();
    expect(screen.queryByText(/use Leave/)).not.toBeInTheDocument();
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
    await confirmRemoval();

    await waitFor(() =>
      expect(mockShowToast).toHaveBeenCalledWith(
        'error',
        'You cannot remove this access.',
        undefined,
        4000,
      ),
    );
  });

  it('shows an owner invitation to an admin without letting them change it', async () => {
    renderModal(PROJECT, { invitations: [OWNER_INVITATION] });
    const invitationsList = await screen.findByTestId('invitations-list');

    await userEvent.click(
      within(invitationsList).getByRole('button', { name: 'Owner' }),
    );
    expect(
      screen.getByText('Only owners can change or remove an owner invitation.'),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole('menuitem', { name: /Member/ }));
    await userEvent.click(
      within(invitationsList).getByRole('button', { name: 'Owner' }),
    );
    await userEvent.click(screen.getByRole('menuitem', { name: /Remove/ }));

    expect(mockShowToast).toHaveBeenCalledWith(
      'error',
      'Only owners can change or remove an owner invitation.',
      undefined,
      4000,
    );
    expect(fetchMock.called(`begin:${INVITATIONS_URL}inv-owner/`)).toBe(false);
  });

  it('marks an expired invitation', async () => {
    renderModal(PROJECT, {
      invitations: [{ ...INVITATION, is_expired: true }],
    });

    expect(
      await screen.findByText('new@example.org (expired)'),
    ).toBeInTheDocument();
    await userEvent.click(
      within(screen.getByTestId('invitations-list')).getByRole('button', {
        name: 'Member',
      }),
    );
    expect(
      screen.getByText(
        'This invitation has expired: invite this email again to renew it.',
      ),
    ).toBeInTheDocument();
  });

  it('searches users from 3 characters, as the backend', async () => {
    fetchMock.get(`begin:${API_BASE}users/`, { status: 200, body: [] });
    renderModal();
    await screen.findByText('Max Member');

    await userEvent.type(screen.getByRole('combobox'), 'Ad');
    await new Promise((resolve) => setTimeout(resolve, 400));
    expect(fetchMock.called(`begin:${API_BASE}users/`)).toBe(false);

    await userEvent.type(screen.getByRole('combobox'), 'a');
    await waitFor(() =>
      expect(fetchMock.lastUrl(`begin:${API_BASE}users/`)).toBe(
        `${API_BASE}users/?q=Ada&project_id=proj-1`,
      ),
    );
  });

  it('reports a failed search', async () => {
    fetchMock.get(`begin:${API_BASE}users/`, {
      status: 400,
      body: { q: ['Type at least 3 characters to search.'] },
    });
    renderModal();
    await screen.findByText('Max Member');

    await userEvent.type(screen.getByRole('combobox'), 'Nina');

    await waitFor(() =>
      expect(mockShowToast).toHaveBeenCalledWith(
        'error',
        'Type at least 3 characters to search.',
        undefined,
        4000,
      ),
    );
  });

  it('does not let the caller remove their own access, which Leave does', async () => {
    mockMe = { id: 'u-me' };
    renderModal(PROJECT, { accesses: [OWNER_ACCESS, ADMIN_SELF_ACCESS] });
    await screen.findByText('Ada Admin');

    await openRoleMenu('Admin');

    expect(
      screen.getByText('To leave the project, use Leave in its settings.'),
    ).toBeInTheDocument();
    expect(
      screen.getByRole('menuitem', { name: /Remove access/ }),
    ).toHaveAttribute('aria-disabled', 'true');
  });

  it('closes once the caller made themselves a member', async () => {
    mockMe = { id: 'u-me' };
    fetchMock.patch(`${ACCESSES_URL}acc-me/`, {
      status: 200,
      body: { ...ADMIN_SELF_ACCESS, role: 'member' },
    });
    const { onClose } = renderModal(PROJECT, {
      accesses: [OWNER_ACCESS, ADMIN_SELF_ACCESS],
    });
    await screen.findByText('Ada Admin');

    await openRoleMenu('Admin');
    await userEvent.click(screen.getByRole('menuitem', { name: /Member/ }));

    await waitFor(() => expect(onClose).toHaveBeenCalled());
  });
});
