import { IconSvgProps } from '@gouvfr-lasuite/ui-components/icons';
import clsx from 'clsx';
import { ComponentType } from 'react';

import { Text, TextType } from '@/components';

// An icon of '@gouvfr-lasuite/ui-components/icons'.
export type IconComponent = ComponentType<IconSvgProps>;

type IconProps = TextType & {
  icon: IconComponent;
};
export const Icon = ({
  icon: Svg,
  $theme = 'neutral',
  $size = '24px',
  ...textProps
}: IconProps) => {
  return (
    <Text
      {...textProps}
      aria-hidden="true"
      $theme={$theme}
      $size={$size}
      className={clsx('--docs--icon-bg', textProps.className)}
    >
      {/* Sized by the font size, as the icon font was. */}
      <Svg width="1em" height="1em" />
    </Text>
  );
};
