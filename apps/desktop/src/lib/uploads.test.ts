import { describe, expect, it } from 'vitest';
import { splitAttachment } from './uploads';

describe('attachments in sent messages', () => {
  it('splits the attached file off the text', () => {
    expect(
      splitAttachment('Summarise this\n\nAttached file: /Users/me/.privia/uploads/upl_1/Q3.pdf'),
    ).toEqual({ text: 'Summarise this', path: '/Users/me/.privia/uploads/upl_1/Q3.pdf' });
  });

  it('leaves other messages alone', () => {
    expect(splitAttachment('Attached file: is not at the end\nso this stays')).toEqual({
      text: 'Attached file: is not at the end\nso this stays',
      path: null,
    });
  });
});
