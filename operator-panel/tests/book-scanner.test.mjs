import assert from 'node:assert/strict';
import test from 'node:test';
import { listenForBookScans } from '../src/book-scanner.mjs';

const code = 'RPBOOK01ABCDEF98765432';

function reader() {
  const handlers = new Map();
  const scans = [];
  let blocked = false;
  let time = 0;
  const target = {
    addEventListener(type, fn, capture) {
      assert.equal(capture, true);
      handlers.set(type, fn);
    },
    removeEventListener(type, fn, capture) {
      assert.equal(capture, true);
      assert.equal(handlers.get(type), fn);
      handlers.delete(type);
    },
  };
  const close = listenForBookScans(target, () => blocked, value => scans.push(value));
  function send(type, props = {}) {
    let consumed = false;
    let stopped = false;
    handlers.get(type)?.({
      timeStamp: time += 12,
      target: { tagName: 'BUTTON' },
      preventDefault() { consumed = true; },
      stopImmediatePropagation() { stopped = true; },
      ...props,
    });
    assert.equal(stopped, consumed);
    return consumed;
  }
  const key = (key, props) => send('keydown', { key, ...props });
  const type = (text, props) => [...text].map(char => key(char, props));
  const paste = (text, props) => send('paste', { clipboardData: { getData: () => text }, ...props });
  return { scans, key, type, paste, close, send, wait(ms) { time += ms; }, block(b) { blocked = b; } };
}

test('consume the whole book scan, normalize case and release once at its terminator', () => {
  const r = reader();
  const select = { target: { tagName: 'SELECT' } };
  for (const c of code) {
    if (/[A-Z]/.test(c)) r.key('Shift', select);
    assert.equal(r.key(c, select), true);
  }
  assert.deepEqual(r.scans, []);
  assert.equal(r.key('Enter', select), true);
  assert.equal(r.key('Enter'), true);
  assert.deepEqual(r.scans, [code]);
  r.type(code.toLowerCase());
  assert.equal(r.key('Tab'), true);
  assert.deepEqual(r.scans, [code, code]);
});

test('block a scan if busy at its beginning, middle or terminator, without deferring it', () => {
  const r = reader();
  for (const at of ['begin', 'middle', 'end', 'all']) {
    r.block(at === 'begin' || at === 'all');
    r.type(code.slice(0, 8));
    r.block(at === 'middle' || at === 'all');
    r.type(code.slice(8));
    r.block(at === 'end' || at === 'all');
    assert.equal(r.key('Enter'), true);
    r.block(false);
    assert.equal(r.key('\n'), true);
    assert.deepEqual(r.scans, []);
  }
  r.type(code);
  r.key('Enter');
  assert.deepEqual(r.scans, [code]);
});

test('unknown, malformed and extra data cannot click focused action buttons', () => {
  const r = reader();
  for (const busy of [false, true]) {
    r.block(busy);
    for (const text of ['X', 'XY', 'https://example.com', '01234', code.slice(0, -1), code + '0',
      'X' + code, code + code, 'RPBOOKZ1ABCDEF98765432', 'X'.repeat(400)]) {
      r.type(text);
      assert.equal(r.key('Enter'), true);
    }
    r.key('X');
    assert.equal(r.key(' '), true);
    assert.equal(r.key('Enter'), true);
  }
  assert.deepEqual(r.scans, []);
});

test('stale fragments and interrupted scans cannot combine into a book code', () => {
  const r = reader();
  for (const interrupt of [() => r.wait(350), () => r.send('blur'), () => r.send('pointerdown')]) {
    r.type(code.slice(0, 11));
    interrupt();
    r.type(code.slice(11));
    r.key('Enter');
  }
  assert.deepEqual(r.scans, []);
});

test('keep ordinary keyboard controls, shortcuts, and typing into editors available', () => {
  const r = reader();
  for (const target of [{ tagName: 'INPUT', type: 'url' }, { tagName: 'TEXTAREA' }, { isContentEditable: true }]) {
    assert.ok(r.type(code, { target }).every(prevented => !prevented));
    assert.equal(r.key('Enter', { target }), false);
    assert.equal(r.paste(code, { target }), false);
  }
  for (const flag of ['ctrlKey', 'metaKey', 'altKey', 'isComposing']) {
    assert.equal(r.key('r', { [flag]: true }), false);
  }
  r.block(true);
  assert.equal(r.key('Tab'), false);
  assert.equal(r.key('Enter'), false);
  assert.equal(r.key(' '), false);
  r.wait(300);
  assert.equal(r.key('Enter'), false);
  assert.deepEqual(r.scans, []);
});

test('paste accepts an exact tagged code only outside active sessions, and listeners detach', () => {
  const r = reader();
  assert.equal(r.paste('https://example.org'), false);
  assert.equal(r.paste(code + ' more'), false);
  r.block(true);
  assert.equal(r.paste(code), true);
  assert.equal(r.key('Enter'), true);
  assert.deepEqual(r.scans, []);
  r.block(false);
  assert.equal(r.paste(code.toLowerCase() + '\r\n'), true);
  assert.equal(r.key('Enter'), true);
  r.close();
  r.type(code);
  assert.equal(r.key('Enter'), false);
  assert.equal(r.paste(code), false);
  assert.deepEqual(r.scans, [code]);
});
