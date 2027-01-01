// Aura in one group of tabs. The limit is held here, not in Aura: whatever Aura asks for, only a tab that is in the group
// at that moment can be reached, and only with the commands below. A tab gets into the group when Aura opened it, when a page
// in the group opened it, or when the person puts it there. When it leaves the group, Aura is let go of it at once.
'use strict';

const HOST = 'app.aura.chrome', NAME = 'Aura', COLOR = 'cyan';
// What Aura may ask of a page. Nothing here reads cookies, saved passwords, other tabs or the browser's own settings.
const MAY = new Set(['Page.enable', 'Page.navigate', 'Page.reload', 'Page.getFrameTree', 'Page.getLayoutMetrics', 'Page.captureScreenshot', 'Page.createIsolatedWorld', 'Page.getNavigationHistory',
  'Page.navigateToHistoryEntry', 'Page.handleJavaScriptDialog', 'Page.bringToFront', 'Page.stopLoading', 'Page.startScreencast', 'Inspector.enable', 'Runtime.enable', 'Runtime.disable', 'Runtime.evaluate', 
  'Runtime.callFunctionOn', 'Runtime.releaseObject', 'Runtime.releaseObjectGroup', 'Network.enable', 'Network.disable', 'DOM.enable', 'DOM.getDocument', 'DOM.resolveNode', 'DOM.describeNode', 'DOM.setFileInputFiles', 'DOM.scrollIntoViewIfNeeded',
  'DOM.getBoxModel', 'DOM.requestNode', 'DOMDebugger.getEventListeners', 'Emulation.setFocusEmulationEnabled', 'Input.dispatchMouseEvent', 'Input.dispatchKeyEvent', 'Input.insertText', 'Input.dispatchDragEvent',
  'Input.setInterceptDrags']);

let port = null;            // to Aura's helper program, which Chrome starts
let group = null;           // the group's number, for as long as it exists
let line = Promise.resolve();      // one thing at a time, where tabs come and go
const turn = f => line = line.then(f, f);
const mine = new Map();     // tab number -> {target, on, opener}; on: whether Aura holds it now

const say = m => { try { port?.postMessage(m); } catch { /* it went away; onDisconnect says so */ } };
const remember = g => { group = g; return chrome.storage.session.set({group: g}); };
const ready = chrome.storage.session.get('group').then(async s => {
  if (s.group && await chrome.tabGroups.get(s.group).catch(() => null)) group = s.group;
  else {                                              // Chrome or the extension started again: the group that is still there from before
    const old = (await chrome.tabGroups.query({title: NAME, color: COLOR}))[0];
    if (old) await remember(old.id);
  }
});

const born = new Set();      // tabs that began in the group
let worked = null;           // the tab Aura pressed or typed in last

async function inside(tab) {
  if (group === null) return false;
  const t = await chrome.tabs.get(tab).catch(() => null);
  return !!t && t.groupId === group;
}

async function put(tab, windowId) {
  if (group !== null && !await chrome.tabGroups.get(group).catch(() => null)) await remember(null);
  if (group === null) {
    await remember(await chrome.tabs.group({tabIds: tab, createProperties: {windowId}}));
    await chrome.tabGroups.update(group, {title: NAME, color: COLOR});
  } else await chrome.tabs.group({tabIds: tab, groupId: group});
}

async function targetOf(tab) {
  const t = (await chrome.debugger.getTargets()).find(x => x.tabId === tab && x.type === 'page');      // only its number is used
  if (!t) throw new Error('that tab is gone');
  return t.id;
}

const tabOf = target => { for (const [tab, x] of mine) if (x.target === target) return tab; throw new Error('that tab isn’t in the Aura group'); };
const session = s => {
  const tab = Number(s.slice(1)), x = mine.get(tab);
  if (!x?.on) throw new Error(x ? 'Chrome let go of that tab' : 'that tab isn’t in the Aura group any more');
  return tab;
};
const web = url => { if (!/^(https?:|about:blank$)/i.test(url || '')) throw new Error('Aura only opens web pages here'); return url; };
const info = (tab, x) => ({targetId: x.target, type: 'page', title: '', url: '', attached: x.on, given: !!x.given, ...(x.opener ? {openerId: x.opener} : {})});

async function lose(tab, why) {
  const x = mine.get(tab);
  if (!x) return;
  mine.delete(tab);
  if (x.on) await chrome.debugger.detach({tabId: tab}).catch(() => {});
  say({method: 'Target.targetDestroyed', params: {targetId: x.target, why}});
}

async function joined(tab, opener) {
  if (mine.has(tab)) return;
  const x = {target: await targetOf(tab), on: false};
  if (mine.has(tab) || !await inside(tab)) return;
  const from = opener && mine.get(opener) || (born.has(tab) ? mine.get(worked) : undefined);
  if (from) x.opener = from.target; else x.given = true;
  mine.set(tab, x);
  say({method: 'Target.targetCreated', params: {targetInfo: info(tab, x)}});
}

const BROWSER = {
  'Browser.getVersion': () => ({product: 'Chrome/' + (navigator.userAgent.match(/Chrome\/([\d.]+)/)?.[1] || ''), extension: chrome.runtime.getManifest().version}),
  'Target.setDiscoverTargets': async () => {
    for (const t of group === null ? [] : await chrome.tabs.query({groupId: group})) {
      if (mine.has(t.id)) say({method: 'Target.targetCreated', params: {targetInfo: info(t.id, mine.get(t.id))}}); else await joined(t.id);
    }
    return {};
  },
  'Target.getTargets': async () => {
    const all = Object.fromEntries((await chrome.debugger.getTargets()).map(t => [t.id, t]));
    return {targetInfos: [...mine].map(([tab, x]) => ({...info(tab, x), url: all[x.target]?.url || ''}))};
  },
  'Target.createTarget': p => turn(async () => {
    const at = group === null ? null : await chrome.tabGroups.get(group).catch(() => null);
    const tab = await chrome.tabs.create({url: 'about:blank', active: !p.background, ...(at ? {windowId: at.windowId} : {})});
    try {
      const x = {target: await targetOf(tab.id), on: false};
      mine.set(tab.id, x);
      for (let n = 0; ; n++) try { await put(tab.id, tab.windowId); break; } catch (e) { if (n > 9) throw e; await new Promise(r => setTimeout(r, 300)); }     // not while the person drags a tab
      return {targetId: x.target};
    } catch (e) { mine.delete(tab.id); await chrome.tabs.remove(tab.id).catch(() => {}); throw e; }      // or it would stay there, and the next try would open another
  }),
  'Target.attachToTarget': async p => {
    const tab = tabOf(p.targetId), x = mine.get(tab);
    if (!await inside(tab)) throw new Error('that tab isn’t in the Aura group');
    if (!x.on) { await chrome.debugger.attach({tabId: tab}, '1.3'); x.on = true; }
    return {sessionId: 't' + tab};
  },
  // For a tab Chrome keeps Aura's hands off for now: another page in that same tab, and the tab to the front.
  'Aura.open': async p => { const tab = tabOf(p.targetId), url = web(p.url); if (!await inside(tab)) throw new Error('that tab isn’t in the Aura group'); await chrome.tabs.update(tab, {url}); return {}; },
  'Aura.front': async p => { const tab = tabOf(p.targetId); if (!await inside(tab)) throw new Error('that tab isn’t in the Aura group'); await chrome.tabs.update(tab, {active: true}); return {}; },
  'Target.detachFromTarget': async p => {
    const tab = session(p.sessionId);
    mine.get(tab).on = false;
    await chrome.debugger.detach({tabId: tab}).catch(() => {});
    return {};
  },
  'Target.closeTarget': async p => { const tab = tabOf(p.targetId); if (!await inside(tab)) throw new Error('that tab isn’t in the Aura group'); await chrome.tabs.remove(tab); return {success: true}; },
};

async function obey(m) {
  await ready;
  if (!m.sessionId) {
    const f = BROWSER[m.method];
    if (!f) throw new Error(m.method + ' isn’t something Aura may do here');
    return await f(m.params || {});
  }
  const tab = session(m.sessionId);
  if (!MAY.has(m.method)) throw new Error(m.method + ' isn’t something Aura may do here');
  if (m.method === 'Page.navigate') web(m.params?.url);
  if (!await inside(tab)) { await lose(tab, 'it left the group'); throw new Error('that tab isn’t in the Aura group any more'); }
  if (m.method.startsWith('Input.')) worked = tab;
  return await chrome.debugger.sendCommand({tabId: tab}, m.method, m.params || {}) || {};
}

chrome.debugger.onEvent.addListener((src, method, params) => {
  const x = mine.get(src.tabId);
  if (!x?.on || src.sessionId) return;
  if (method === 'Inspector.targetCrashed') say({method: 'Target.targetCrashed', params: {targetId: x.target, status: 'crashed', errorCode: 0}});
  say({method, params, sessionId: 't' + src.tabId});
});
// The person pressed Cancel in Chrome's bar: that is their word, and the tab is theirs again. Or Chrome itself let go, as it does
// when another extension, a password manager for one, puts something of its own on the page. Then the tab is still Aura's, and Aura may ask for it again.
chrome.debugger.onDetach.addListener((src, why) => {
  const x = mine.get(src.tabId);
  if (!x?.on) return;
  x.on = false;
  if (why !== 'canceled_by_user') return say({method: 'Aura.lost', params: {targetId: x.target, why}});
  mine.delete(src.tabId);
  say({method: 'Target.targetDestroyed', params: {targetId: x.target, why}});
  chrome.tabs.ungroup(src.tabId).catch(() => {});
});

const look = (id, opener) => turn(async () => { await ready; if (await inside(id)) await joined(id, opener); else await lose(id, 'it left the group'); });
chrome.tabs.onCreated.addListener(t => {
  if (t.groupId === group && !/^chrome:/.test(t.pendingUrl || '')) born.add(t.id);      // a page in the group opened it; a new tab of the person's own starts empty
  look(t.id, t.openerTabId);
});
chrome.tabs.onUpdated.addListener((id, what, t) => { if (what.groupId !== undefined) look(id, t.openerTabId); });
chrome.tabs.onRemoved.addListener(id => { born.delete(id); lose(id, 'it was closed'); });
chrome.tabGroups.onRemoved.addListener(g => turn(async () => { await ready; if (g.id === group) { for (const id of [...mine.keys()]) if (!await inside(id)) await lose(id, 'the group was closed'); await remember(null); } }));

// The button: this tab in, or out again.
chrome.action.onClicked.addListener(t => turn(async () => {
  await ready;
  if (await inside(t.id)) await chrome.tabs.ungroup(t.id); else await put(t.id, t.windowId);
}));

function letGo() {
  for (const [tab, x] of mine) if (x.on) { x.on = false; chrome.debugger.detach({tabId: tab}).catch(() => {}); }
}

let tries = 0;
function connect() {
  if (port) return;
  const p = port = chrome.runtime.connectNative(HOST);
  p.onMessage.addListener(async m => {
    tries = 0;
    if (m.method === 'Aura.gone') return letGo();                // Aura closed: nothing holds a tab any more
    if (m.method === 'Aura.renew') return chrome.runtime.reload();
    let a;
    try { a = {id: m.id, result: await obey(m)}; } catch (e) {
      let said = e?.message || String(e);
      try { said = JSON.parse(said).message || said; } catch { /* plain words */ }
      a = {id: m.id, error: {message: said}};
    }
    if (p === port) say(m.sessionId ? {...a, sessionId: m.sessionId} : a);
  });
  p.onDisconnect.addListener(() => {
    void chrome.runtime.lastError;
    if (p === port) port = null;
    letGo();
    chrome.action.setBadgeText({text: '!'});
    if (tries++ < 5) setTimeout(connect, 1000 * tries);      // soon; after that, once a minute
  });
  chrome.action.setBadgeText({text: ''});
}

chrome.runtime.onStartup.addListener(connect);
chrome.runtime.onInstalled.addListener(connect);
chrome.alarms.onAlarm.addListener(connect);
chrome.alarms.create('aura', {periodInMinutes: 1});
connect();
