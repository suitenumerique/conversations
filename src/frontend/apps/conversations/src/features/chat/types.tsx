import { UIMessage } from 'ai';

export type ChatMessage = UIMessage;

export interface ChatConversationProject {
  id: string;
  title: string;
  icon: string;
}

export interface ChatConversation {
  id: string;
  messages: ChatMessage[];
  created_at: string;
  updated_at: string;
  title?: string;
  project?: ChatConversationProject | null;
  // True when the pinned model can't read images and the conversation has any
  // image (project or history). Backend-computed on read; drives the soft
  // "image processing unavailable" banner.
  images_skipped?: boolean;
  // True while a turn is being generated server-side. A conversation left
  // mid-answer keeps streaming without us: this is what tells the checkpoint
  // the backend stored apart from an answer that really was interrupted.
  is_streaming?: boolean;
  // Whether the pinned model can search the web. Null until the first message
  // pins one: the model selected in the composer applies until then.
  supports_web_search?: boolean | null;
}
// An item of the conversation list (`chats/`). It carries no message history:
// read it from the retrieve endpoint. Title search results nest the project
// as {id, title, icon}; the default list returns the bare project id.
export interface ChatConversationListItem {
  id: string;
  created_at: string;
  updated_at: string;
  title?: string;
  project?: ChatConversationProject | string | null;
}

export interface ChatProjectConversation {
  id: string;
  title?: string;
}

export type ProjectRole = 'member' | 'admin' | 'owner';

/** What the current user may do on a project, computed by the backend from their role. */
export interface ChatProjectAbilities {
  retrieve: boolean;
  chat: boolean;
  update: boolean;
  partial_update: boolean;
  destroy: boolean;
  attachments_list: boolean;
  attachments_manage: boolean;
  accesses_view: boolean;
  accesses_manage: boolean;
  leave: boolean;
}

export interface ChatProject {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  icon: string;
  color: string;
  llm_instructions: string;
  conversations: ChatProjectConversation[];
  user_role?: ProjectRole | null;
  accesses_count?: number;
  abilities?: ChatProjectAbilities;
}
