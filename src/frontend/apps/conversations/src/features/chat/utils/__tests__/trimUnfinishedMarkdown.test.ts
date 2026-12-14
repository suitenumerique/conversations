import { trimUnfinishedMarkdown } from '../trimUnfinishedMarkdown';

describe('trimUnfinishedMarkdown', () => {
  it.each([
    ['plain text', 'Some text'],
    ['a complete line', 'Some text\n'],
    ['inline markers, closed later by remend', 'Some **bold te'],
    ['a heading with text', '## Summ'],
    ['a list item with text', '- First'],
    ['a fence opening, already a code block', 'Code:\n```pyth'],
    ['a rule', 'Intro\n\n---'],
    ['code', '```python\ndef f():\n    return 1'],
    ['a lone # in code', '```python\nx = 1\n#'],
    ['a lone - in code', '```text\n-'],
    ['a ~~~ line in code fenced by ```', '```text\n~~~\n| literal'],
    ['a shorter fence in code', '````md\n```\n$$ x'],
    ['closed display math', '$$x^2$$ and'],
  ])('keeps %s', (_label, text) => {
    expect(trimUnfinishedMarkdown(text)).toBe(text);
  });

  it.each([
    ['a heading marker', 'Intro\n##', 'Intro\n'],
    ['a list marker', 'Intro\n- ', 'Intro\n'],
    ['an ordered list marker', 'Intro\n2.', 'Intro\n'],
    ['a heading marker after closed code', '```\nx\n```\n##', '```\nx\n```\n'],
  ])('cuts %s', (_label, text, expected) => {
    expect(trimUnfinishedMarkdown(text)).toBe(expected);
  });

  describe('tables', () => {
    it('cuts a header until its delimiter row is complete', () => {
      expect(trimUnfinishedMarkdown('Options:\n| A | B |')).toBe('Options:\n');
      expect(trimUnfinishedMarkdown('Options:\n| A | B |\n|---|--')).toBe(
        'Options:\n',
      );
      expect(trimUnfinishedMarkdown('| A | B |\n|---|---|')).toBe('');
    });

    it('keeps a table once its delimiter row is complete', () => {
      const table = '| A | B |\n|---|---|\n| 1 | 2';
      expect(trimUnfinishedMarkdown(table)).toBe(table);
      expect(trimUnfinishedMarkdown('| A | B |\n|:--|--:|\n')).toBe(
        '| A | B |\n|:--|--:|\n',
      );
    });

    it('leaves pipes inside code alone', () => {
      const code = '```bash\n| grep x';
      expect(trimUnfinishedMarkdown(code)).toBe(code);
    });

    it('cuts a long unfinished delimiter row', () => {
      expect(trimUnfinishedMarkdown(`| A |\n|${'-'.repeat(8000)}`)).toBe('');
    });
  });

  describe('math', () => {
    it.each([
      ['$$ block', 'So:\n$$\n\\frac{a}{', 'So:\n'],
      ['\\[ block', 'So: \\[ x = ', 'So: '],
      ['\\( inline', 'Where \\(x^', 'Where '],
    ])('cuts an unclosed %s', (_label, text, expected) => {
      expect(trimUnfinishedMarkdown(text)).toBe(expected);
    });

    it.each([
      ['a code block', '```python\nre.compile(r"\\[")'],
      ['inline code', 'Use `$$` literally; $$x$$ and more'],
      ['inline code still open', 'Type `\\('],
    ])('leaves math delimiters inside %s alone', (_label, text) => {
      expect(trimUnfinishedMarkdown(text)).toBe(text);
    });
  });
});
