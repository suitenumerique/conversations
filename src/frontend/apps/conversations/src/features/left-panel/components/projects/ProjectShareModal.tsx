import { ShareModal, ShareModalCopyLinkFooter } from '@gouvfr-lasuite/ui-kit';
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { APIError, isRateLimitError, rateLimitMessage } from '@/api';
import { Box, Text, useToast } from '@/components';
import {
  ProjectAccess,
  ProjectInvitation,
  ShareUser,
  useProjectAccesses,
  useProjectInvitations,
  useProjectSharingAction,
  useShareUsers,
} from '@/features/chat/api/useProjectSharing';
import { ChatProject, ProjectRole } from '@/features/chat/types';

import { getProjectAbilities } from './projectAbilities';

const ROLES: ProjectRole[] = ['member', 'admin', 'owner'];

// Roles a caller may give, as the backend's MANAGEABLE_PROJECT_ROLES
const GRANTABLE_ROLES: Record<ProjectRole, ProjectRole[]> = {
  owner: ['member', 'admin', 'owner'],
  admin: ['member', 'admin'],
  member: [],
};

export const projectUrl = (projectId: string) =>
  `${window.location.origin}/projects/${projectId}`;

interface ProjectShareModalProps {
  project: ChatProject;
  onClose: () => void;
}

/**
 * Who has access to a project, for its admins and owners.
 *
 * Known users get an access at once; an email without an account gets an
 * invitation. Only the project's members are listed: there is no link reach.
 */
export const ProjectShareModal = ({
  project,
  onClose,
}: ProjectShareModalProps) => {
  const { t } = useTranslation();
  const { showToast } = useToast();
  const abilities = getProjectAbilities(project);
  const canView = abilities.accesses_view;
  const canUpdate = abilities.accesses_manage;

  const [query, setQuery] = useState('');
  const { data: accesses = [], isLoading: isLoadingAccesses } =
    useProjectAccesses(project.id, canView);
  const { data: invitations = [] } = useProjectInvitations(project.id, canView);
  const { data: users, isFetching: isSearching } = useShareUsers(
    project.id,
    query,
  );
  const { mutateAsync: act } = useProjectSharingAction(project.id);

  const roleLabels: Record<ProjectRole, { label: string; subText: string }> =
    useMemo(
      () => ({
        member: {
          label: t('Member'),
          subText: t('Chats with the project, reads its instructions'),
        },
        admin: {
          label: t('Administrator'),
          subText: t('Edits the project, its files and who has access'),
        },
        owner: {
          label: t('Owner'),
          subText: t('Can also delete the project'),
        },
      }),
      [t],
    );

  const roleOptions = (allowed: ProjectRole[], current?: ProjectRole) =>
    ROLES.map((role) => ({
      value: role,
      ...roleLabels[role],
      isDisabled: role !== current && !allowed.includes(role),
    }));

  const invitationRoles = roleOptions(
    GRANTABLE_ROLES[project.user_role ?? 'owner'],
  ).filter((option) => !option.isDisabled);

  const run = async (action: Parameters<typeof act>[0]) => {
    try {
      await act(action);
      return true;
    } catch (error) {
      const err = error as APIError;
      showToast(
        'error',
        isRateLimitError(error)
          ? rateLimitMessage(error, t)
          : err.cause?.[0] || t('An error occurred, please try again.'),
        undefined,
        4000,
      );
      return false;
    }
  };

  const onInviteUser = async (selected: ShareUser[], role: string) => {
    // The modal offers a typed email without an account as { id: email }
    await Promise.all(
      selected.map((user) =>
        user.id === user.email
          ? run({
              kind: 'invite',
              email: user.email,
              role: role as ProjectRole,
            })
          : run({
              kind: 'add-access',
              userId: user.id,
              role: role as ProjectRole,
            }),
      ),
    );
  };

  const accessesData = accesses.map((access) => ({
    ...access,
    can_delete: access.abilities.destroy,
  }));

  // Pending invitations have no user yet: show their email as the name
  const invitationsData = invitations.map((invitation) => ({
    ...invitation,
    user: { id: invitation.id, full_name: '', email: invitation.email },
  }));

  const ownerCount = accesses.filter((a) => a.role === 'owner').length;

  return (
    <ShareModal<ShareUser, ProjectInvitation, ProjectAccess>
      isOpen
      onClose={onClose}
      modalTitle={t('Share {{title}}', { title: project.title })}
      loading={isLoadingAccesses || isSearching}
      canView={canView}
      canUpdate={canUpdate}
      accesses={accessesData}
      invitations={invitationsData}
      invitationRoles={invitationRoles}
      getAccessRoles={(access) =>
        roleOptions(access.abilities.set_role_to, access.role)
      }
      accessRoleTopMessage={(access) => {
        if (access.abilities.set_role_to.length > 0) {
          return undefined;
        }
        if (access.role === 'owner' && project.user_role !== 'owner') {
          return t('Only owners can change the role of an owner.');
        }
        if (access.role === 'owner' && ownerCount === 1) {
          return t('A project needs at least one owner.');
        }
        return undefined;
      }}
      onUpdateAccess={(access, role) => {
        if (role !== access.role) {
          void run({
            kind: 'update-access',
            accessId: access.id,
            role: role as ProjectRole,
          });
        }
      }}
      onDeleteAccess={(access) =>
        void run({ kind: 'delete-access', accessId: access.id })
      }
      onUpdateInvitation={(invitation, role) => {
        if (role !== invitation.role) {
          void run({
            kind: 'update-invitation',
            invitationId: invitation.id,
            role: role as ProjectRole,
          });
        }
      }}
      onDeleteInvitation={(invitation) =>
        void run({ kind: 'delete-invitation', invitationId: invitation.id })
      }
      searchUsersResult={query === '' ? undefined : users}
      onSearchUsers={setQuery}
      onInviteUser={(selected, role) => void onInviteUser(selected, role)}
      hasNextMembers={false}
      hasNextInvitations={false}
      outsideSearchContent={
        <ShareModalCopyLinkFooter
          onCopyLink={() => {
            void navigator.clipboard
              .writeText(projectUrl(project.id))
              .then(() =>
                showToast('success', t('Link copied.'), undefined, 3000),
              );
          }}
          onOk={onClose}
        />
      }
    >
      <Box $padding={{ horizontal: 'base', vertical: 'xs' }}>
        <Text $size="sm" $variation="secondary">
          {t(
            'Everyone uses the project instructions and files, but each person’s conversations stay private.',
          )}
        </Text>
      </Box>
    </ShareModal>
  );
};
