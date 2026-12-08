import { ChatProject, ChatProjectAbilities } from '@/features/chat/types';

// What an owner may do: a project without abilities predates roles, and its
// only user is the owner who created it.
const OWNER_ABILITIES: ChatProjectAbilities = {
  retrieve: true,
  chat: true,
  update: true,
  partial_update: true,
  destroy: true,
  attachments_list: true,
  attachments_manage: true,
  accesses_view: true,
  accesses_manage: true,
  leave: false,
};

export const getProjectAbilities = (
  project: ChatProject,
): ChatProjectAbilities => project.abilities ?? OWNER_ABILITIES;
