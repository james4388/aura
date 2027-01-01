// Aura's eyes and fingertips inside a page. Runs in its own JavaScript world, so the page's code can't see or change it.
(() => {
  if (globalThis.__aura) return;
  const ids = new WeakMap(), els = new Map();
  const heard = new WeakSet();                    // what the page's own code listens to for clicks: nothing in the page itself says so
  let next = 1, changes = 0, lastChange = performance.now();
  const watch = (root) => new MutationObserver((m) => { changes += m.length; lastChange = performance.now(); })
    .observe(root, { childList: true, subtree: true, attributes: true, characterData: true });
  if (document.documentElement) watch(document);

  const squash = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const clip = (s, n = 120) => { s = squash(s); return s.length > n ? s.slice(0, n - 1) + '…' : s; };
  const idOf = (el) => { let i = ids.get(el); if (!i) { i = 'e' + next++; ids.set(el, i); els.set(i, new WeakRef(el)); } return i; };
  const tag = (el) => el.tagName ? el.tagName.toLowerCase() : '';
  const styleOf = (el) => (el.ownerDocument.defaultView || window).getComputedStyle(el);

  const visible = (el) => {
    if (styleOf(el).display === 'contents') return true;      // it has no box of its own: what is in it says for itself
    if (el.checkVisibility && !el.checkVisibility({ opacityProperty: true, visibilityProperty: true })) {
      // custom checkboxes and file pickers hide the real input behind a drawn one
      if (!(tag(el) === 'input' && /^(checkbox|radio|file)$/.test(el.type) && el.closest('label'))) return false;
    }
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 || [...el.children].some((c) => c.getBoundingClientRect().width > 0);
  };

  const INPUT = { checkbox: 'checkbox', radio: 'radio', range: 'slider', button: 'button', submit: 'button', reset: 'button', image: 'button', file: 'file', number: 'textbox', search: 'textbox' };
  const ROLES = new Set(['button', 'link', 'checkbox', 'radio', 'switch', 'tab', 'menuitem', 'menuitemcheckbox', 'menuitemradio', 'option', 'combobox', 'textbox', 'searchbox', 'slider', 'spinbutton', 'treeitem', 'gridcell']);
  const roleOf = (el) => {
    const given = (el.getAttribute('role') || '').split(' ')[0], t = tag(el);
    if (given && ROLES.has(given)) return given === 'searchbox' ? 'textbox' : given;
    if (t === 'a' && el.hasAttribute('href')) return 'link';
    if (t === 'button' || t === 'summary') return 'button';
    if (t === 'select') return 'combobox';
    if (t === 'textarea') return 'textbox';
    if (t === 'input') return el.type === 'hidden' ? '' : INPUT[el.type] || 'textbox';
    if (t === 'label' && el.control && !visible(el.control)) return el.control.type === 'radio' ? 'radio' : el.control.type === 'checkbox' ? 'checkbox' : '';
    if (el.isContentEditable && !(el.parentElement && el.parentElement.isContentEditable)) return 'textbox';
    if (el.hasAttribute('onclick') || el.tabIndex >= 0 && el.hasAttribute('tabindex')) return 'button';
    if (el.getAttribute('draggable') === 'true' || /^(move|grab)$/.test(styleOf(el).cursor) && el.parentElement && !/^(move|grab)$/.test(styleOf(el.parentElement).cursor)) return 'button';
    if (heard.has(el) && !/^(label|canvas|ul|ol|table|tbody|form)$/.test(t) && squash(el.textContent).length < 120 && ![...el.querySelectorAll('*')].some((x) => heard.has(x) || /^(a|button|input|select|textarea)$/.test(tag(x)))) return 'button';
    if (styleOf(el).cursor === 'pointer' && el.parentElement && styleOf(el.parentElement).cursor !== 'pointer' && t !== 'label' && squash(el.textContent).length < 200) return 'button';
    return '';
  };

  const textOf = (el) => {
    let out = '';
    const go = (n) => {
      if (n.nodeType === 3) { out += n.data; return; }
      if (n.nodeType !== 1 || /^(script|style|noscript|template)$/.test(tag(n))) return;
      if (n !== el && !visible(n)) return;
      if (tag(n) === 'img') out += ' ' + (n.alt || '') + ' ';
      if (n.getAttribute('aria-label') && n !== el) { out += ' ' + n.getAttribute('aria-label') + ' '; return; }
      if (n.tagName === 'svg') { const t = n.querySelector('title'); if (t) out += ' ' + t.textContent + ' '; return; }
      const kids = n.shadowRoot ? n.shadowRoot.childNodes : tag(n) === 'slot' && n.assignedNodes().length ? n.assignedNodes() : n.childNodes;
      for (const k of kids) go(k);
      if (/^(div|p|li|tr|td|th|br|h[1-6])$/.test(tag(n))) out += ' ';
    };
    go(el);
    return squash(out);
  };

  const nameOf = (el) => {
    const doc = el.getRootNode(), by = el.getAttribute('aria-labelledby');
    if (by) { const s = squash(by.split(/\s+/).map((i) => { const x = doc.getElementById && doc.getElementById(i); return x ? x.textContent : ''; }).join(' ')); if (s) return clip(s); }
    if (el.getAttribute('aria-label')) return clip(el.getAttribute('aria-label'));
    if (editorOf(el)) return 'Code';
    const t = tag(el);
    if (t === 'input' && /^(button|submit|reset)$/.test(el.type)) return clip(el.value || (el.type === 'submit' ? 'Submit' : el.type === 'reset' ? 'Reset' : ''));
    if (/^(input|select|textarea)$/.test(t)) {
      const l = el.labels && el.labels[0];
      if (l) { const c = l.cloneNode(true); c.querySelectorAll('select,textarea,input,script,style').forEach((x) => x.remove()); const s = squash(c.textContent); if (s) return clip(s); }
      if (el.placeholder || el.title || el.alt) return clip(el.placeholder || el.title || el.alt);
      // a label that is only near it: the text just before, in the same row
      const isName = (s) => s.length <= 60 && !/[.!]$/.test(s);      // a whole sentence is what the page says, not what the box is called
      let p = el; for (let k = 0; k < 3 && p; k++) { const s = p.previousElementSibling; if (s && squash(s.textContent) && isName(squash(s.innerText)) && !s.querySelector('input,select,textarea')) return clip(s.textContent, 80); p = p.parentElement; if (p && /^(form|body|table)$/.test(tag(p))) break; }
      return clip(el.name || '');
    }
    return clip(textOf(el) || el.title || (el.querySelector && (el.querySelector('img[alt]') || {}).alt) || '');
  };

  // what something with no name looks like: a coloured shape, or what its maker called the icon
  const HUES = [[15, 'red'], [45, 'orange'], [68, 'yellow'], [165, 'green'], [195, 'cyan'], [255, 'blue'], [290, 'purple'], [312, 'magenta'], [335, 'pink'], [361, 'red']];
  const colour = (c) => {
    const m = /rgba?\(([\d.]+), ?([\d.]+), ?([\d.]+)(?:, ?([\d.]+))?/.exec(c || ''); if (!m || m[4] === '0') return '';
    const [r, g, b] = [m[1] / 255, m[2] / 255, m[3] / 255], hi = Math.max(r, g, b), lo = Math.min(r, g, b), l = (hi + lo) / 2, d = hi - lo;
    if (l > 0.96) return 'white'; if (l < 0.07) return 'black'; if (d < 0.08) return 'grey';
    const h = 60 * (hi === r ? ((g - b) / d + 6) % 6 : hi === g ? (b - r) / d + 2 : (r - g) / d + 4), name = HUES.find(([to]) => h < to)[1];
    return name === 'orange' && l < 0.35 ? 'brown' : name === 'red' && l > 0.75 ? 'pink' : name;
  };
  const looksOf = (el) => {
    const t = tag(el), st = styleOf(el);
    if (el.ownerSVGElement) {
      const n = t === 'polygon' || t === 'polyline' ? (el.getAttribute('points') || '').trim().split(/[\s,]+/).length >> 1 : 0, r = el.getBoundingClientRect();
      const shape = { circle: 'circle', ellipse: 'ellipse', line: 'line', rect: 'rectangle', path: 'shape', text: 'text' }[t] || (n === 3 ? 'triangle' : n === 4 ? 'four-sided shape' : n ? `shape with ${n} corners` : t);
      return squash(`${colour(st.fill) || colour(st.stroke)} ${shape}, ${Math.round(r.width)} wide`);
    }
    const one = [el, ...el.querySelectorAll('*')].slice(0, 6), words = one.flatMap((x) => [x.id, x.getAttribute('class'), x.getAttribute('data-icon'), x.getAttribute('name'), x.getAttribute('data-testid'), (x.getAttribute('href') || x.getAttribute('xlink:href') || '').split('#')[1], ((x.getAttribute('src') || '').split(/[?#]/)[0].split('/').pop() || '').replace(/\.\w+$/, '')]);
    const said = [...new Set(words.filter(Boolean).join(' ').split(/[^A-Za-z]+/).flatMap((w) => w.split(/(?<=[a-z])(?=[A-Z])/)).map((w) => w.toLowerCase()).filter((w) => w.length > 2 && !/^(btn|button|icon|icons|svg|img|css|the|ico|fas?|material|round(ed)?|small|large|primary|secondary|default|flex|item|wrap(per)?|container|inner|outer|ember|react|ng|jsx?|src|assets?|static|images?)$/.test(w) && /[aeiouy]/.test(w)))].slice(0, 4).join(' ');
    const c = colour(st.backgroundColor);
    const pic = /^(i|img|image)$/.test(t) || el.querySelector('i,svg,img') || st.backgroundImage !== 'none';
    return said && (pic || !c) ? `icon: ${said}` + (c && !/^(white|grey|black)$/.test(c) ? `, ${c}` : '') : c ? `${c} box` + (said ? `, ${said}` : '') : '';
  };

  const secret = (el) => tag(el) === 'input' && (el.type === 'password' || /one-time-code|cc-(number|csc|exp)|current-password|new-password/.test(el.autocomplete || '') || /^(cvv|cvc|card.?number|otp|passcode)$/i.test(el.name || ''));
  const stateOf = (el, role) => {
    const s = [], t = tag(el), c = t === 'label' ? el.control : el;
    if (c.disabled || c.getAttribute('aria-disabled') === 'true') s.push('disabled');
    if (/^(checkbox|radio|switch|menuitemcheckbox|menuitemradio)$/.test(role)) s.push((c.checked ?? c.getAttribute('aria-checked') === 'true') ? 'on' : 'off');
    if (c.getAttribute('aria-expanded')) s.push(c.getAttribute('aria-expanded') === 'true' ? 'open' : 'closed');
    if (c.getAttribute('aria-selected') === 'true' || c.getAttribute('aria-current') && c.getAttribute('aria-current') !== 'false') s.push('selected');
    if (c.required) s.push('required');
    if (c.readOnly) s.push('read-only');
    if (c.getAttribute('aria-invalid') === 'true' || c.willValidate && c.value && !c.validity.valid) s.push('invalid: ' + clip(c.validationMessage || 'not accepted', 60));
    if (secret(c)) s.push('secret: the person fills this in');
    if (c.ownerDocument.activeElement === c) s.push('focused');
    return s;
  };
  const valueOf = (el, role) => {
    if (secret(el)) return el.value ? '(filled in)' : '';
    if (tag(el) === 'select') return [...el.selectedOptions].map((o) => squash(o.textContent)).join(', ');
    if (tag(el) === 'input' && el.type === 'file') return [...el.files].map((f) => f.name).join(', ');
    if (/^(input|textarea)$/.test(tag(el)) && role !== 'button' && role !== 'checkbox' && role !== 'radio') return el.value;
    if (el.isContentEditable) return textOf(el);
    return el.getAttribute('aria-valuetext') || el.getAttribute('aria-valuenow') || '';
  };
  const lineOf = (el, role) => {
    const v = valueOf(el, role), s = stateOf(el, role);
    let line = `[${idOf(el)}] ${role} "${nameOf(el)}"`;
    if (v) line += ` = "${clip(v, 200)}"`;
    if (!nameOf(el) && !/^(textbox|combobox|file|slider)$/.test(role)) { const l = looksOf(el); if (l) line += ` {${l}}`; }
    if (tag(el) === 'select') { const o = [...el.options].map((x) => squash(x.textContent)); line += ` choices: ${o.slice(0, 25).join(' / ')}${o.length > 25 ? ` / … ${o.length - 25} more` : ''}`; }
    return s.length ? line + ` (${s.join(', ')})` : line;
  };

  const kidsOf = (el) => el.shadowRoot ? [...el.shadowRoot.childNodes] : tag(el) === 'slot' && el.assignedNodes().length ? [...el.assignedNodes()] : [...el.childNodes];
  const openDialog = () => {
    const all = [...document.querySelectorAll('dialog[open],[role=dialog],[role=alertdialog],[aria-modal=true]')].filter(visible)
      .filter((d) => d.matches('dialog[open]:modal,[aria-modal=true],[role=alertdialog]') || styleOf(d).position === 'fixed');
    return all[all.length - 1] || null;
  };

  // A code editor draws only the lines on the screen, and its real box is hidden under them. Aura asks the editor itself for its text; what is drawn is the second best.
  const EDITORS = '.monaco-editor,.cm-editor,.CodeMirror,.ace_editor';
  const boxOf = (ed) => [...ed.querySelectorAll('.inputarea,.native-edit-context,.cm-content,.CodeMirror textarea,.ace_text-input,textarea,[role=textbox]')].find((x) => !x.closest('.find-widget,.cm-panel')) || null;
  const editorOf = (el) => { const ed = el.closest && el.closest(EDITORS); return ed && boxOf(ed) === el ? ed : null; };
  const drawn = (ed) => {
    const rows = [...ed.querySelectorAll('.view-line,.cm-line,.CodeMirror-line,.ace_line')].filter((r) => r.getBoundingClientRect().height > 0);
    return rows.map((r) => [r.getBoundingClientRect().top, (r.textContent || '').replace(/[\u00a0\u200b]/g, (c) => c === '\u200b' ? '' : ' ')]).sort((a, b) => a[0] - b[0]).map((x) => x[1]).join('\n');
  };

  const walk = (root, near) => {
    const lines = []; let buf = '';
    const flush = (pre = '') => { const s = squash(buf); if (s === '-') return; buf = ''; if (s && !/^[|\s]+$/.test(s)) lines.push(pre + clip(s, 600)); };
    const go = (n) => {
      if (n.nodeType === 3) { buf += n.data; return; }
      if (n.nodeType !== 1) return;
      const t = tag(n);
      if (/^(script|style|noscript|template|head|link|meta)$/.test(t) || n.getAttribute('aria-hidden') === 'true' && !n.querySelector('input,button,a')) return;
      if (t === 'option' || !visible(n)) return;
      if (near && t !== 'body' && t !== 'html') { const r = n.getBoundingClientRect(); if (r.height > 0 && (r.bottom < -near || r.top > innerHeight + near)) return; }
      const box = n.matches(EDITORS) && boxOf(n);
      if (box) { flush(); lines.push(`[${idOf(box)}] textbox "${nameOf(box)}" (code editor)`); return; }
      const role = roleOf(n);
      if (role) {
        flush(); lines.push(lineOf(n, role));
        // a card that is one big link can hold more buttons
        if (/^(link|button|gridcell|option|treeitem|tab)$/.test(role)) for (const x of n.querySelectorAll('a[href],button,input,select,textarea')) if (x !== n && visible(x) && roleOf(x)) lines.push('  ' + lineOf(x, roleOf(x)));
        return;
      }
      if (t === 'iframe') {
        flush(); let d = null; try { d = n.contentDocument; } catch (e) { /* another site's frame */ }
        if (d && d.body) { watchFrame(d); go(d.body); } else lines.push(`(a frame from ${clip(n.src || 'another site', 80)})`);
        flush(); return;
      }
      if (t === 'img' || n.getAttribute('role') === 'img') { const a = n.alt || n.getAttribute('aria-label'); if (a) buf += ` [picture: ${clip(a, 80)}] `; return; }
      if (t === 'canvas') { flush(); lines.push('(a drawing: use browser_picture to see it)'); return; }
      if (t === 'svg') { const r = n.getBoundingClientRect(); if (r.width >= 90 && r.height >= 90) { flush(); lines.push('(a drawing: use browser_picture to see it)'); } }
      if (t === 'br') { flush(); return; }
      const h = /^h([1-6])$/.exec(t), block = h || !/^(inline|contents|none)/.test(styleOf(n).display) && !/^(td|th)$/.test(t);
      if (block) flush();
      if (/^(td|th)$/.test(t) && buf.trim()) buf += ' | ';
      if (t === 'li') buf += '- ';
      for (const k of kidsOf(n)) go(k);
      if (h) flush('#'.repeat(+h[1]) + ' '); else if (block) flush();
    };
    go(root); flush();
    return lines;
  };
  const watched = new WeakSet();
  const watchFrame = (d) => { if (!watched.has(d)) { watched.add(d); watch(d); } };

  const get = (id) => { const r = els.get(id), el = r && r.deref(); return el && el.isConnected ? el : null; };
  const offset = (el) => { let x = 0, y = 0, w = el.ownerDocument.defaultView; while (w && w !== window && w.frameElement) { const r = w.frameElement.getBoundingClientRect(); x += r.left + w.frameElement.clientLeft; y += r.top + w.frameElement.clientTop; w = w.parent; } return [x, y]; };
  const deepHit = (doc, x, y) => { let e = doc.elementFromPoint(x, y); while (e && e.shadowRoot) { const n = e.shadowRoot.elementFromPoint(x, y); if (!n || n === e) break; e = n; } return e; };
  const contains = (a, b) => { for (let n = b; n; n = n.parentNode || n.host) if (n === a) return true; return false; };
  // what the page says it is: its title, its headings, and which step this is
  const heads = () => {
    const seen = [...document.querySelectorAll('h1,h2,h3,[role=heading],[aria-current]:not([aria-current=false]),.x5n,.breadcrumb')].filter(visible).slice(0, 12).map((e) => clip(e.innerText, 80));
    const step = ((document.body || {}).innerText || '').match(/\bstep \d+ (of|\/) \d+\b/i);
    return [document.title, ...seen, step ? step[0] : ''].filter(Boolean).join('. ');
  };
  const around = (el) => {
    const box = el && (el.closest('dialog,[role=dialog],[role=alertdialog],form,section,article') || el.closest('table,ul,main')) || document.body;
    const d = openDialog(), modal = !!(d && el && contains(d, el));
    return { around: clip((modal ? d : box).innerText, 2500), modal, page: heads() };
  };

  globalThis.__aura = {
    state: () => ({ ready: document.readyState, changes, quiet: performance.now() - lastChange, url: location.href }),
    // whether the site is asking for proof of a person, and that isn't given yet
    check: () => {
      const text = ((document.body || {}).innerText || '').trim();
      if (text.length < 900 && (/^(just a moment|attention required|einen moment|un momento|un instant)/i.test(document.title) || document.querySelector('#challenge-form,#challenge-running,#challenge-stage,script[src*="/cdn-cgi/challenge-platform/"]') && document.querySelector('[name=cf-turnstile-response]'))) return 'page';
      const shown = (e) => { let p = e; for (let k = 0; k < 4 && p; k++, p = p.parentElement) { const r = p.getBoundingClientRect(); if (r.width > 150 && r.height > 50) return styleOf(p).position !== 'fixed'; } return false; };
      return [...document.querySelectorAll('[name=cf-turnstile-response],[name=h-captcha-response],[name=g-recaptcha-response]')].some((e) => !e.value && (e.closest('.cf-turnstile,.h-captcha,.g-recaptcha') ? shown(e.closest('.cf-turnstile,.h-captcha,.g-recaptcha')) && e.closest('[data-size=invisible]') === null : shown(e.parentElement || e))) ? 'box' : '';
    },
    view: (max, from) => {
      next = Math.max(next, from || 1);           // refs go on counting from page to page, so an old one can never mean something else
      const d = openDialog();
      if (d) return { title: document.title, url: location.href, lines: ['A dialog is open over the page:', ...walk(d, 0)], cut: false, next, born: performance.timeOrigin };
      let lines = document.body ? walk(document.body, 0) : [], cut = false;
      if (lines.join('\n').length > max) { cut = true; lines = walk(document.body, innerHeight * 0.75); }
      const el = document.scrollingElement || document.documentElement;
      return { title: document.title, url: location.href, lines, cut, next, born: performance.timeOrigin, at: Math.round(100 * (el.scrollTop + innerHeight) / Math.max(el.scrollHeight, 1)) };
    },
    text: () => squash(document.title) + '\n' + ((document.querySelector('main,article,[role=main]') || document.body || {}).innerText || ''),
    hears: (...els) => {
      for (const it of els) try {
        const r = it.ownerDocument.createRange(); r.selectNode(it);       // what comes in can be the page's own handle on it, and this world has another one for the same thing
        const e = r.startContainer.childNodes[r.startOffset];
        if (e.nodeType === 1 && !/^(html|body)$/.test(tag(e))) heard.add(e);
      } catch (e) { /* it isn't in the page any more */ }
    },
    has: (s) => (document.body ? document.body.innerText : '').toLowerCase().includes(s.toLowerCase()),
    about: (id) => {
      const el = get(id); if (!el) return null;
      const role = roleOf(el) || 'text', form = el.form || el.closest('form');
      const send = form && form.querySelector('button:not([type=button]):not([type=reset]),input[type=submit],input[type=image]');
      return { role, name: nameOf(el), looks: nameOf(el) ? '' : looksOf(el), secret: secret(el), href: el.href || '', type: el.type || '', submit: send ? nameOf(send) : '', code: !!editorOf(el), ...around(el) };
    },
    // what a paste does, without touching the person's clipboard
    paste: (id, text) => {
      const el = get(id); if (!el) return false; el.focus();
      const d = new DataTransfer(); d.setData('text/plain', text);
      return !el.dispatchEvent(new ClipboardEvent('paste', { clipboardData: d, bubbles: true, cancelable: true }));
    },
    drawn: (id) => { const el = get(id), ed = el && editorOf(el); return ed ? drawn(ed) : ''; },
    under: (x, y) => {
      let el = deepHit(document, x, y); while (el && tag(el) === 'iframe' && el.contentDocument) { const r = el.getBoundingClientRect(); x -= r.left; y -= r.top; el = deepHit(el.contentDocument, x, y); }
      let n = el; while (n && n.nodeType === 1 && !roleOf(n)) n = n.parentElement || (n.getRootNode() || {}).host;
      return n && n.nodeType === 1 && n !== document.body ? globalThis.__aura.about(idOf(n)) : { role: '', name: '', secret: false, ...around(el) };
    },
    pick: (id, words) => {
      const el = id ? get(id) : document.body; if (!el) return 'gone'; if (id) el.scrollIntoView({ block: 'center', behavior: 'instant' });
      if (el.setSelectionRange && el.value != null) { const at = el.value.indexOf(words); if (at < 0) return 'no'; el.focus(); el.setSelectionRange(at, at + words.length); return ''; }
      const w = el.ownerDocument.createTreeWalker(el, NodeFilter.SHOW_TEXT), nodes = []; let all_ = ''; while (w.nextNode()) { nodes.push([w.currentNode, all_.length]); all_ += w.currentNode.data; }
      const at = all_.indexOf(words); if (at < 0) return 'no';
      const spot = (n) => { const [node, from] = nodes.filter(([, f]) => f <= n).pop(); return [node, n - from]; };
      const r = el.ownerDocument.createRange(), last = spot(at + words.length - 1); r.setStart(...spot(at)); r.setEnd(last[0], last[1] + 1);
      const s = el.ownerDocument.getSelection(); s.removeAllRanges(); s.addRange(r); for (const e of ['mouseup', 'selectionchange']) (e === 'mouseup' ? r.startContainer.parentElement || el : el.ownerDocument).dispatchEvent(new Event(e, { bubbles: true })); return '';
    },
    focused: () => { let e = document.activeElement; while (e && e.shadowRoot && e.shadowRoot.activeElement) e = e.shadowRoot.activeElement; if (!e || e === document.body) { const d = openDialog(); return { id: '', ...around(d || null), modal: !!d }; } return { id: idOf(e) }; },
    // how to find this control on another day
    target: (id) => {
      const el = get(id); if (!el) return null;
      const role = roleOf(el), name = nameOf(el), same = all().filter((x) => roleOf(x) === role && nameOf(x) === name);
      const row = el.closest('tr,li,[role=row],[role=listitem],article,.card'), t = { role, name, host: location.host };
      if (same.length > 1) { t.nth = same.indexOf(el); if (row) t.near = clip(textOf(row), 160); }
      return t;
    },
    find: (t) => {
      const same = all().filter((x) => roleOf(x) === t.role && nameOf(x) === t.name);
      if (!same.length) return { n: 0 };
      if (same.length === 1) return { n: 1, id: idOf(same[0]) };
      if (t.near) { const m = same.filter((x) => { const r = x.closest('tr,li,[role=row],[role=listitem],article,.card'); return r && clip(textOf(r), 160) === t.near; }); if (m.length === 1) return { n: 1, id: idOf(m[0]) }; return { n: same.length }; }
      return t.nth != null && t.nth < same.length ? { n: 1, id: idOf(same[t.nth]) } : { n: same.length };
    },
    // where to click: scrolled into view, and checked that nothing covers it
    spot: (id) => {
      const el = get(id); if (!el) return { gone: true };
      const c = tag(el) === 'label' ? el.control || el : el, ed = editorOf(el);
      if (ed) {                                    // its box is a dot somewhere under the text: a click on the text is what brings the keyboard there
        ed.scrollIntoView({ block: 'nearest', behavior: 'instant' });
        const r = (ed.querySelector('.view-lines,.cm-content,.CodeMirror-lines,.ace_content') || ed).getBoundingClientRect(), e = ed.getBoundingClientRect(), [ox, oy] = offset(ed);
        const x = (Math.max(r.left, e.left) + Math.min(r.right, e.right)) / 2, y = Math.max(r.top, e.top, 0) + 12, hit = deepHit(ed.ownerDocument, x, y);
        return hit && contains(ed, hit) ? { x: x + ox, y: y + oy } : { why: hit ? `it is covered by ${tag(hit)} "${clip(textOf(hit), 60)}"` : 'it is outside the visible page' };
      }
      if (c.disabled || c.getAttribute('aria-disabled') === 'true') return { why: 'it is disabled' };
      el.scrollIntoView({ block: 'center', inline: 'center', behavior: 'instant' });
      const shown = tag(el) === 'input' && el.closest('label') && !(el.checkVisibility && el.checkVisibility({ opacityProperty: true, visibilityProperty: true })) ? el.closest('label') : el;
      const [ox, oy] = offset(shown), rects = [...shown.getClientRects()].filter((r) => r.width > 1 && r.height > 1), doc = shown.ownerDocument;
      if (!rects.length) return { why: 'it has no size on the page' };
      let cover = null;
      for (const r of rects) for (const [fx, fy] of [[.5, .5], [.2, .5], [.8, .5], [.5, .2], [.5, .8]]) {
        const x = r.left + r.width * fx, y = r.top + r.height * fy, hit = deepHit(doc, x, y);
        if (hit && (contains(shown, hit) || contains(hit, shown) && !roleOf(hit) || hit.closest && hit.closest('label') && hit.closest('label').control === shown)) return { x: x + ox, y: y + oy };
        cover = cover || hit;
      }
      return { why: cover ? `it is covered by ${tag(cover)} "${clip(textOf(cover), 60)}"` : 'it is outside the visible page' };
    },
    focus: (id) => { const el = get(id); if (!el) return false; el.focus(); if (el.select && !/^(date|time|color|range)/.test(el.type)) el.select(); else if (el.isContentEditable) { const r = document.createRange(); r.selectNodeContents(el); const s = getSelection(); s.removeAllRanges(); s.addRange(r); } return true; },
    end: (id) => { const el = get(id); if (el && el.setSelectionRange && el.value != null) { try { el.setSelectionRange(el.value.length, el.value.length); } catch (e) { /* not a text field */ } } },
    value: (id) => { const el = get(id); return el ? valueOf(el, roleOf(el)) : null; },
    // date pickers and sliders don't take typed text the same everywhere
    set: (id, v) => {
      const el = get(id); if (!el) return ['it is gone', ''];
      const proto = tag(el) === 'select' ? HTMLSelectElement : tag(el) === 'textarea' ? HTMLTextAreaElement : HTMLInputElement;
      if (tag(el) === 'select') {
        const w = squash(v).toLowerCase(), o = [...el.options], m = o.find((x) => squash(x.textContent).toLowerCase() === w) || o.find((x) => x.value.toLowerCase() === w) || (o.filter((x) => squash(x.textContent).toLowerCase().includes(w)).length === 1 ? o.find((x) => squash(x.textContent).toLowerCase().includes(w)) : null);
        if (!m) return ['no such choice', '']; v = m.value;
      }
      Object.getOwnPropertyDescriptor(proto.prototype, 'value').set.call(el, v);
      el.dispatchEvent(new Event('input', { bubbles: true })); el.dispatchEvent(new Event('change', { bubbles: true }));
      return [el.value === v ? '' : `it reads "${clip(el.value, 60)}" now`, valueOf(el, roleOf(el)) ?? ''];
    },
    rect: (id) => { const el = get(id); if (!el) return null; el.scrollIntoView({ block: 'center', behavior: 'instant' }); const r = el.getBoundingClientRect(), [x, y] = offset(el); return { x: r.left + x, y: r.top + y, width: r.width, height: r.height }; },
    where: (id) => { const el = get(id); if (!el) return [0, -1]; const r = el.getBoundingClientRect(), [x, y] = offset(el); return [r.left + x + r.width / 2, r.top + y + r.height / 2]; },
    element: (id) => get(id),
    scroll: (id, dy) => {
      let el = id ? get(id) : null; if (id && !el) return 'gone';
      const can = (e) => e.scrollHeight > e.clientHeight + 4 && /(auto|scroll|overlay)/.test(styleOf(e).overflowY);
      while (el && !can(el)) el = el.parentElement;
      if (!el) { const m = document.scrollingElement; el = m.scrollHeight > m.clientHeight + 4 ? m : [...document.querySelectorAll('*')].filter(can).sort((a, b) => b.clientHeight * b.clientWidth - a.clientHeight * a.clientWidth)[0] || m; }
      const was = el.scrollTop; el.scrollBy({ top: dy * (el === document.scrollingElement ? innerHeight : el.clientHeight) * 0.85, behavior: 'instant' });
      return el.scrollTop === was ? 'end' : '';
    },
  };
  function all() {
    const out = [];
    const go = (root) => { for (const el of root.querySelectorAll('*')) { if (el.shadowRoot) go(el.shadowRoot); if (tag(el) === 'iframe') { try { if (el.contentDocument) go(el.contentDocument); } catch (e) { /* another site's frame */ } } if (roleOf(el) && visible(el)) out.push(el); } };
    go(document); return out;
  }
})();
