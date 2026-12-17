// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { parseHtml, safeUrl, sanitizeHtml } from './sanitizeHtml';

const render = (html) => renderToStaticMarkup(createElement('div', null, parseHtml(html)));

describe('sanitizeHtml', () => {
  it('removes srcdoc iframes, which run script without a click', () => {
    const html = sanitizeHtml('<iframe srcdoc="<script>parent.alert(1)</script>"></iframe>Closed');
    expect(html).toBe('Closed');
  });

  it('removes javascript: links and event handlers', () => {
    expect(sanitizeHtml('<a href="javascript:alert(1)">details</a>')).toBe('<a>details</a>');
    expect(sanitizeHtml('<img src="x" onerror="alert(1)">')).toBe('<img src="x">');
  });

  it('removes forms', () => {
    const html = sanitizeHtml('<form action="https://evil.example"><input name="pw"><button>Go</button></form>');
    expect(html).not.toMatch(/<form|<input|<button/);
  });

  it('keeps the formatting feeds use', () => {
    const html = 'Hwy 1<br><br>Ends: <b>Exit 2</b> <a href="https://www.bcferries.com" target="_blank">BC Ferries</a>';
    expect(sanitizeHtml(html)).toBe(
      'Hwy 1<br><br>Ends: <b>Exit 2</b> ' +
      '<a href="https://www.bcferries.com" target="_blank" rel="noopener noreferrer">BC Ferries</a>');
  });

  it('adds noopener to existing rel values', () => {
    expect(sanitizeHtml('<a href="https://a.ca" target="_blank" rel="nofollow">a</a>'))
      .toBe('<a href="https://a.ca" target="_blank" rel="nofollow noopener noreferrer">a</a>');
  });

  it('treats missing values as empty', () => {
    expect(sanitizeHtml(null)).toBe('');
    expect(sanitizeHtml(undefined)).toBe('');
  });
});

describe('parseHtml', () => {
  it('renders feed HTML without script', () => {
    const markup = render('Camera <iframe srcdoc="<script>x</script>"></iframe><a href="javascript:alert(1)">credit</a>');
    expect(markup).toBe('<div>Camera <a>credit</a></div>');
  });
});

describe('safeUrl', () => {
  it('keeps web links', () => {
    expect(safeUrl('https://www2.gov.bc.ca/fire')).toBe('https://www2.gov.bc.ca/fire');
    expect(safeUrl('http://example.com')).toBe('http://example.com');
  });

  it('drops script and data URLs', () => {
    expect(safeUrl('javascript:alert(1)')).toBeUndefined();
    expect(safeUrl(' JavaScript:alert(1)')).toBeUndefined();
    expect(safeUrl('data:text/html,<script>alert(1)</script>')).toBeUndefined();
  });

  it('drops missing values', () => {
    expect(safeUrl(null)).toBeUndefined();
    expect(safeUrl('')).toBeUndefined();
  });
});
