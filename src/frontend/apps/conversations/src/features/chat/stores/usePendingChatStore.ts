import { create } from 'zustand';

interface PendingChatState {
  input: string;
  files: FileList | null;
  projectId: string | null;
  hasProjectInstructions: boolean;
  // False when the message is only handed back to the composer, for the user
  // to send (or not) themselves.
  autoSubmit: boolean;
  setPendingChat: (input: string, files: FileList | null) => void;
  restorePendingChat: (input: string, files: FileList | null) => void;
  setProjectId: (id: string | null) => void;
  setHasProjectInstructions: (value: boolean) => void;
  clearPendingInput: () => void;
  clearPendingChat: () => void;
}

export const usePendingChatStore = create<PendingChatState>((set) => ({
  input: '',
  files: null,
  projectId: null,
  hasProjectInstructions: false,
  autoSubmit: true,
  setPendingChat: (input, files) => set({ input, files, autoSubmit: true }),
  restorePendingChat: (input, files) =>
    set({ input, files, autoSubmit: false }),
  setProjectId: (id) => set({ projectId: id }),
  setHasProjectInstructions: (value) => set({ hasProjectInstructions: value }),
  clearPendingInput: () =>
    set({
      input: '',
      files: null,
      hasProjectInstructions: false,
      autoSubmit: true,
    }),
  clearPendingChat: () =>
    set({
      input: '',
      files: null,
      projectId: null,
      hasProjectInstructions: false,
      autoSubmit: true,
    }),
}));
