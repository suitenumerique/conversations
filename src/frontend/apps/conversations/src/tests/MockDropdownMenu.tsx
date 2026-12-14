import type { ReactNode } from 'react';

// Renders the dropdown options inline so visibility/callbacks can be asserted
// without dealing with the real popover portal. Use it as the DropdownMenu
// of a `vi.mock('@gouvfr-lasuite/ui-components', ...)` factory.
export const MockDropdownMenu = ({
  options,
  children,
}: {
  options: Array<Record<string, unknown>>;
  children: ReactNode;
}) => {
  // Separators have no label: key them by the option they follow.
  let previousLabel = 'start';
  return (
    <div>
      {children}
      <ul>
        {options.map((option) => {
          if (option.type === 'separator') {
            return (
              <li key={`separator-after-${previousLabel}`}>
                <hr data-testid="separator" />
              </li>
            );
          }
          previousLabel = option.label as string;
          return (
            <li key={option.label as string}>
              <button
                type="button"
                role={
                  option.isChecked === undefined
                    ? undefined
                    : 'menuitemcheckbox'
                }
                disabled={Boolean(option.isDisabled)}
                aria-checked={
                  option.isChecked === undefined
                    ? undefined
                    : Boolean(option.isChecked)
                }
                onClick={() =>
                  (option.callback as (() => void) | undefined)?.()
                }
              >
                {option.label as string}
                {option.subText ? (
                  <span>{option.subText as string}</span>
                ) : null}
              </button>
            </li>
          );
        })}
      </ul>
    </div>
  );
};
