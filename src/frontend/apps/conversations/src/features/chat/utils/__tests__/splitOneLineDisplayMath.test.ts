import { splitOneLineDisplayMath } from '../splitOneLineDisplayMath';

describe('splitOneLineDisplayMath', () => {
  it('writes a one-line formula over three lines', () => {
    expect(splitOneLineDisplayMath('* Centred:\n\\[ \\frac{a}{b} \\]')).toBe(
      '* Centred:\n\\[\n\\frac{a}{b}\n\\]',
    );
  });

  it('keeps the indentation', () => {
    expect(splitOneLineDisplayMath('* a\n  \\[ x \\]')).toBe(
      '* a\n  \\[\n  x\n  \\]',
    );
  });

  it.each([
    ['a formula already over three lines', '\\[\nx\n\\]'],
    ['an inline formula', 'So \\( x \\) and \\[ y \\] here'],
    ['two formulas on one line', '\\[ a \\] and \\[ b \\]'],
    ['code', '```python\n\\[ x \\]\n```'],
    ['indented code', 'Code:\n\n    \\[ x \\]'],
  ])('leaves %s alone', (_label, text) => {
    expect(splitOneLineDisplayMath(text)).toBe(text);
  });
});
