import { rehypeFadeInWords } from '../rehypeFadeInWords';

type HastNode = Parameters<ReturnType<typeof rehypeFadeInWords>>[0];

const text = (value: string): HastNode => ({ type: 'text', value });
const element = (tagName: string, children: HastNode[]): HastNode => ({
  type: 'element',
  tagName,
  properties: {},
  children,
});
const word = (value: string): HastNode => ({
  type: 'element',
  tagName: 'span',
  properties: { className: ['streaming-word'] },
  children: [text(value)],
});

describe('rehypeFadeInWords', () => {
  it('puts each word in a span and keeps the spaces as text', () => {
    const tree = element('root', [
      element('p', [
        text('Three main '),
        element('strong', [text('issues')]),
        text(' here.'),
      ]),
    ]);

    rehypeFadeInWords()(tree);

    expect(tree).toEqual(
      element('root', [
        element('p', [
          word('Three'),
          text(' '),
          word('main'),
          text(' '),
          element('strong', [word('issues')]),
          text(' '),
          word('here.'),
        ]),
      ]),
    );
  });

  it('fades inline code in as a whole and leaves code blocks alone', () => {
    const block = element('pre', [element('code', [text('def f(): pass')])]);
    const tree = element('root', [
      block,
      element('p', [element('code', [text('x + y')])]),
    ]);

    rehypeFadeInWords()(tree);

    expect(tree).toEqual(
      element('root', [
        block,
        element('p', [
          {
            ...element('code', [text('x + y')]),
            properties: { className: ['streaming-word'] },
          },
        ]),
      ]),
    );
  });
});
