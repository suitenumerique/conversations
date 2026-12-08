import { useScrollStore } from '../stores/useScrollStore';

export const useChatScroll = () => {
  const isAtTop = useScrollStore((state) => state.isAtTop);
  return { isAtTop };
};
