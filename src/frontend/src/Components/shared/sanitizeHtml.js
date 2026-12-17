// HTML and links from upstream feeds (events, ferries, cameras) are not
// trusted: strip anything that can run script before rendering it.
import DOMPurify from 'dompurify';
import parse from 'html-react-parser';

const purifier = DOMPurify(window);

// Links in feed HTML may open in a new tab; never give that tab a handle on ours
purifier.addHook('afterSanitizeAttributes', (node) => {
  if (node.tagName === 'A' && node.hasAttribute('target')) {
    const rel = new Set((node.getAttribute('rel') || '').split(/\s+/).filter(Boolean));
    rel.add('noopener');
    rel.add('noreferrer');
    node.setAttribute('rel', [...rel].join(' '));
  }
});

const CONFIG = {
  ADD_ATTR: ['target'],
  FORBID_TAGS: ['form', 'input', 'button', 'textarea', 'select', 'style'],
};

export const sanitizeHtml = (html) => {
  if (typeof html !== 'string' || !html) {
    return '';
  }
  return purifier.sanitize(html, CONFIG);
};

// Drop-in replacement for html-react-parser's parse() for untrusted HTML
export const parseHtml = (html) => parse(sanitizeHtml(html));

// Return the URL only if it opens a web page; drops javascript:, data:, etc.
export const safeUrl = (url) => {
  if (typeof url !== 'string' || !url.trim()) {
    return undefined;
  }
  try {
    const { protocol } = new URL(url.trim(), window.location.origin);
    return ['http:', 'https:'].includes(protocol) ? url : undefined;
  } catch {
    return undefined;
  }
};
