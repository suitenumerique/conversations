import { useNavigate } from 'react-router';

import { usePendingChatStore } from '@/features/chat/stores/usePendingChatStore';
import { ChatProject } from '@/features/chat/types';

import { ProjectSettingsModal } from './settings/ProjectSettingsModal';

interface ModalCreateProjectProps {
  onClose: () => void;
}

/**
 * Create a project from its settings: the first "Save changes" creates it.
 *
 * Closing before that creates nothing. Once created, the settings stay open
 * on the new project.
 */
export const ModalCreateProject = ({ onClose }: ModalCreateProjectProps) => {
  const navigate = useNavigate();
  const setProjectId = usePendingChatStore((s) => s.setProjectId);

  const handleCreated = (project: ChatProject) => {
    // Start a new conversation in the project, under its settings
    setProjectId(project.id);
    void navigate('/chat');
  };

  return <ProjectSettingsModal onClose={onClose} onCreated={handleCreated} />;
};
