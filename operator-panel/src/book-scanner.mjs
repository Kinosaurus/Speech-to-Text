// Keyboard-mode scanners type one uninterrupted code followed by Enter or Tab.
// Keep only a possible book code. Other bursts still need their suffix swallowed
// so scanning an unrelated QR cannot press the focused Start, Reset or End button.
const PREFIX = 'RPBOOK';
const BOOK = /^RPBOOK[0-9A-F]{16}$/;
const MAX_GAP_MS = 200;
const FAST_KEY_MS = 60;
const SUFFIX_MS = 150;

function editing(target) {
  return target?.isContentEditable || target?.tagName === 'TEXTAREA' ||
    (target?.tagName === 'INPUT' && !['button', 'submit', 'checkbox', 'radio'].includes(target.type));
}

function consume(event) {
  event.preventDefault();
  event.stopImmediatePropagation();
}

export function listenForBookScans(target, isBlocked, onScan) {
  let candidate = '';
  let blocked = false;
  let count = 0;
  let lastKey = -Infinity;
  let suffixUntil = -Infinity;

  function clear() {
    candidate = '';
    blocked = false;
    count = 0;
    lastKey = suffixUntil = -Infinity;
  }

  function keydown(event) {
    const { key, timeStamp: now } = event;
    if (event.defaultPrevented || event.isComposing || event.altKey || event.ctrlKey ||
        event.metaKey || editing(event.target)) return clear();
    // Uppercase scanners can insert a separate Shift press before each letter.
    if (key === 'Shift' || key === 'CapsLock') return;
    const gap = now - lastKey;
    if (key === 'Enter' || key === 'Tab' || key === '\r' || key === '\n') {
      const suffix = gap <= MAX_GAP_MS && (count >= 3 || gap <= FAST_KEY_MS);
      const code = candidate;
      const accept = suffix && !blocked && BOOK.test(code) && !isBlocked();
      const consumeKey = suffix || now <= suffixUntil;
      clear();
      if (consumeKey) {
        consume(event);
        suffixUntil = now + SUFFIX_MS; // Some readers append both CR and LF.
      }
      if (accept) onScan(code);
      return;
    }
    if (key.length !== 1) return clear();
    if (gap > MAX_GAP_MS) clear();
    lastKey = now;
    count++;
    // A scan that began while a session was ending must never start the next one.
    blocked ||= isBlocked();
    if (candidate !== null) {
      const next = candidate + key.toUpperCase();
      candidate = PREFIX.startsWith(next) || (candidate.length >= PREFIX.length &&
        candidate.length < 22 && /^[0-9a-f]$/i.test(key)) ? next : null;
    }
    // Suppress type-to-select on dropdowns and Space on focused buttons.
    if (candidate !== null || (gap <= FAST_KEY_MS && (count >= 3 || key === ' '))) consume(event);
  }

  function paste(event) {
    clear();
    if (event.defaultPrevented || editing(event.target)) return;
    const code = event.clipboardData?.getData('text/plain')?.trim().toUpperCase();
    if (!BOOK.test(code)) return;
    consume(event);
    suffixUntil = event.timeStamp + SUFFIX_MS;
    if (!isBlocked()) onScan(code);
  }

  const handlers = { keydown, paste, blur: clear, pointerdown: clear };
  for (const [name, handler] of Object.entries(handlers)) target.addEventListener(name, handler, true);
  return () => {
    for (const [name, handler] of Object.entries(handlers)) target.removeEventListener(name, handler, true);
  };
}
