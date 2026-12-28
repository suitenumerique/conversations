import {
  ShareModal,
  ShareModalCopyLinkFooter,
} from '@gouvfr-lasuite/ui-components';
import { useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { APIError, isRateLimitError, rateLimitMessage } from '@/api';
import { Box, Text, useToast } from '@/components';
import { useAuthQuery } from '@/features/auth/api';
import {
  ProjectAccess,
  ProjectInvitation,
  SEARCH_MIN_LENGTH,
  ShareUser,
  useProjectAccesses,
  useProjectInvitations,
  useProjectSharingAction,
  useShareUsers,
} from '@/features/chat/api/useProjectSharing';
import { ChatProject, ProjectRole } from '@/features/chat/types';

import { ModalRemoveAccess } from './ModalRemoveAccess';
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
  const { data: me } = useAuthQuery();
  const abilities = getProjectAbilities(project);
  const canView = abilities.accesses_view;
  const canUpdate = abilities.accesses_manage;

  const [query, setQuery] = useState('');
  const [accessToRemove, setAccessToRemove] = useState<ProjectAccess | null>(
    null,
  );
  const {
    data: accesses = [],
    isLoading: isLoadingAccesses,
    isLoadingError: isAccessesError,
  } = useProjectAccesses(project.id, canView);
  const { data: invitations = [], isLoadingError: isInvitationsError } =
    useProjectInvitations(project.id, canView);
  const {
    data: users,
    isFetching: isSearching,
    error: searchError,
  } = useShareUsers(project.id, query);
  const isQueryTooShort = query.trim().length < SEARCH_MIN_LENGTH;
  const { mutateAsync: act, isPending: isActing } = useProjectSharingAction(
    project.id,
  );

  const errorMessage = (error: unknown) =>
    isRateLimitError(error)
      ? rateLimitMessage(error, t)
      : (error as APIError).cause?.[0] ||
        t('An error occurred, please try again.');

  useEffect(() => {
    if (searchError) {
      showToast('error', errorMessage(searchError), undefined, 4000);
    }
    // Only a new error is reported, not every render
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchError]);

  const roleLabels: Record<ProjectRole, { label: string; subText: string }> =
    useMemo(
      () => ({
        member: {
          label: t('Member'),
          subText: t('Can start chats in the project'),
        },
        admin: {
          label: t('Admin'),
          subText: t('Can edit the project and manage access'),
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

  // Every role is listed, so that an owner invitation shown to an admin keeps
  // its label: the roles the caller cannot give are disabled.
  const invitationRoles = roleOptions(
    GRANTABLE_ROLES[project.user_role ?? 'owner'],
  );

  const run = async (action: Parameters<typeof act>[0]) => {
    try {
      await act(action);
      return true;
    } catch (error) {
      showToast('error', errorMessage(error), undefined, 4000);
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

  const isMe = (access: ProjectAccess) => access.user.id === me?.id;

  // Leaving goes through Leave, which confirms and moves the caller's
  // conversations out of the project
  const accessesData = accesses.map((access) => ({
    ...access,
    can_delete: access.abilities.destroy && !isMe(access),
  }));

  // Pending invitations have no user yet: the row shows their email, marked
  // when the invitation can no longer be accepted
  const invitationsData = invitations.map((invitation) => ({
    ...invitation,
    email: invitation.is_expired
      ? t('{{email}} (expired)', { email: invitation.email })
      : invitation.email,
    user: { id: invitation.id, full_name: '', email: invitation.email },
  }));

  const ownerInvitationMessage = t(
    'Only owners can change or remove an owner invitation.',
  );

  const ownerCount = accesses.filter((a) => a.role === 'owner').length;

  return (
    <>
      <ShareModal<ShareUser, ProjectInvitation, ProjectAccess>
        isOpen
        onClose={onClose}
        modalTitle={project.title}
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
          if (isMe(access)) {
            // The last owner has no Leave
            return abilities.leave
              ? t('To leave the project, use Leave in its settings.')
              : t('A project needs at least one owner.');
          }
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
          if (role === access.role) {
            return;
          }
          void run({
            kind: 'update-access',
            accessId: access.id,
            role: role as ProjectRole,
          }).then((done) => {
            // A member cannot see who has access: the list is gone for the caller
            if (done && isMe(access) && role === 'member') {
              onClose();
            }
          });
        }}
        onDeleteAccess={setAccessToRemove}
        invitationRoleTopMessage={(invitation) => {
          if (invitation.is_expired) {
            return t(
              'This invitation has expired: invite this email again to renew it.',
            );
          }
          // The ui-kit types this message as a string: '' shows none
          return invitation.abilities.update ? '' : ownerInvitationMessage;
        }}
        onUpdateInvitation={(invitation, role) => {
          if (
            role !== invitation.role &&
            invitation.abilities.set_role_to.includes(role as ProjectRole)
          ) {
            void run({
              kind: 'update-invitation',
              invitationId: invitation.id,
              role: role as ProjectRole,
            });
          }
        }}
        onDeleteInvitation={(invitation) => {
          if (!invitation.abilities.destroy) {
            showToast('error', ownerInvitationMessage, undefined, 4000);
            return;
          }
          void run({ kind: 'delete-invitation', invitationId: invitation.id });
        }}
        searchUsersResult={
          query === '' ? undefined : isQueryTooShort ? [] : users
        }
        onSearchUsers={setQuery}
        searchPlaceholder={t('Search for...')}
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
        <Box $padding={{ horizontal: 'base', vertical: 'xs' }} $gap="xs">
          {(isAccessesError || isInvitationsError) && (
            <Text $size="sm" $theme="error" role="alert">
              {t(
                'The list of people with access could not be loaded, please try again.',
              )}
            </Text>
          )}
          <Text $size="sm" $variation="secondary">
            {t(
              'Everyone uses the project instructions and files, but each person’s conversations stay private.',
            )}
          </Text>
        </Box>
      </ShareModal>
      {accessToRemove && (
        <ModalRemoveAccess
          name={accessToRemove.user.full_name || accessToRemove.user.email}
          isRemoving={isActing}
          onClose={() => setAccessToRemove(null)}
          onConfirm={() =>
            void run({
              kind: 'delete-access',
              accessId: accessToRemove.id,
            }).then(() => setAccessToRemove(null))
          }
        />
      )}
    </>
  );
};
