import { Button } from '@gouvfr-lasuite/ui-components';
import { ArrowDown } from '@gouvfr-lasuite/ui-components/icons';
import React, { useEffect, useState } from 'react';

import { Box, Icon } from '@/components';

const BOTTOM_THRESHOLD_PX = 25;

interface ScrollDownProps {
  onClick: () => void;
  containerRef: React.RefObject<HTMLDivElement | null>;
}

export const ScrollDown: React.FC<ScrollDownProps> = ({
  onClick,
  containerRef,
}) => {
  const [isVisible, setIsVisible] = useState(false);

  useEffect(() => {
    const container = containerRef.current;
    if (!container) {
      return;
    }

    let frame = 0;

    // Shown while the end of the last message is below the fold: the empty
    // room kept under an answer does not count.
    const update = () => {
      frame = 0;
      const messages = container.querySelectorAll(
        '[data-message-id] .chatMessage',
      );
      const lastContent = messages.item(messages.length - 1)?.lastElementChild;
      setIsVisible(
        !!lastContent &&
          lastContent.getBoundingClientRect().bottom >
            container.getBoundingClientRect().bottom + BOTTOM_THRESHOLD_PX,
      );
    };

    // A streamed answer first grows inside the room kept for it, which
    // resizes nothing: watch the content itself, checked once per frame.
    const scheduleUpdate = () => {
      if (!frame) {
        frame = requestAnimationFrame(update);
      }
    };
    const mutationObserver = new MutationObserver(scheduleUpdate);
    mutationObserver.observe(container, {
      childList: true,
      subtree: true,
      characterData: true,
    });
    container.addEventListener('scroll', scheduleUpdate, { passive: true });
    scheduleUpdate();

    return () => {
      cancelAnimationFrame(frame);
      mutationObserver.disconnect();
      container.removeEventListener('scroll', scheduleUpdate);
    };
  }, [containerRef]);

  return (
    <Box
      $css={`
        position: absolute;
        bottom: 8px;
        left: 50%;
        transform: translateX(-50%);
        z-index: 1000;
        background-color: var(--c--contextuals--background--surface--primary);
        opacity: ${isVisible ? '1' : '0'};
        transition: opacity 0.3s ease;
        pointer-events: ${isVisible ? 'auto' : 'none'};
      `}
    >
      <Button
        aria-label="See more"
        color="brand"
        variant="bordered"
        onClick={onClick}
        icon={<Icon $theme="inherit" icon={ArrowDown} />}
      />
    </Box>
  );
};
