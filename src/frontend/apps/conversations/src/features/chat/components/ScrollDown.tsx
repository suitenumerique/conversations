import { Button } from '@gouvfr-lasuite/cunningham-react';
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

    // Shown while the end of the last message is below the fold: the empty
    // room kept under an answer does not count.
    const update = () => {
      const lastContent = container.querySelector(
        '[data-message-id]:last-child .chatMessage',
      )?.lastElementChild;
      setIsVisible(
        !!lastContent &&
          lastContent.getBoundingClientRect().bottom >
            container.getBoundingClientRect().bottom + BOTTOM_THRESHOLD_PX,
      );
    };

    container.addEventListener('scroll', update, { passive: true });
    // Fires once on observe, then whenever a streamed answer grows.
    const resizeObserver = new ResizeObserver(update);
    if (container.firstElementChild) {
      resizeObserver.observe(container.firstElementChild);
    }

    return () => {
      container.removeEventListener('scroll', update);
      resizeObserver.disconnect();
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
        icon={<Icon $theme="inherit" iconName="arrow_downward" />}
      />
    </Box>
  );
};
