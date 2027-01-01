import React, { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Printer, QrCode, X } from 'lucide-react';
import { QRCodeSVG } from 'qrcode.react';
import './book-labels.css';

function BookLabel({ book }) {
  return (
    <article className="book-qr-label">
      <QRCodeSVG value={book.book_qr} title={book.title} level="Q" size={144} marginSize={4} />
      <div>
        <p className="eyebrow">Reading Pod</p>
        <h3>{book.title}</h3>
        <p>Scan at the pod to start reading.</p>
        <code>{book.book_qr}</code>
      </div>
    </article>
  );
}

function LabelDialog({ books, selectedId, onClose }) {
  const dialog = useRef(null);
  const [choice, setChoice] = useState(selectedId);
  const selected = books.find(book => book.id === choice) ?? books[0];
  const labels = choice === '' ? books : [selected];

  useEffect(() => {
    const node = dialog.current;
    node.showModal();
    return () => node.close();
  }, []);

  return (
    <>
      <dialog className="book-qr-dialog" ref={dialog} aria-labelledby="book-qr-title" onCancel={onClose}>
        <header>
          <h2 id="book-qr-title">Book QR labels</h2>
          <button type="button" aria-label="Close book labels" onClick={onClose}><X size={18} /></button>
        </header>
        <p>Attach each label to its book. Scanning it starts the experience when the pod is free.
          For family check-in, use the code in Queue.</p>
        <label className="field">
          <span>Labels to print</span>
          <select value={choice === '' ? '' : selected.id} onChange={event => setChoice(event.target.value)}>
            {books.map(book => <option key={book.id} value={book.id}>{book.title}</option>)}
            <option value="">All installed books ({books.length})</option>
          </select>
        </label>
        <div className="book-qr-preview">
          {labels.map(book => <BookLabel key={book.id} book={book} />)}
        </div>
        <button type="button" className="book-qr-print" onClick={() => window.print()}>
          <Printer size={16} />{labels.length === 1 ? 'Print label' : `Print all ${labels.length} labels`}
        </button>
      </dialog>
      {/* Keep printed labels out of the dialog's scroll area for multi-page printing. */}
      <div className="book-qr-sheet" aria-hidden="true">
        {labels.map(book => <BookLabel key={book.id} book={book} />)}
      </div>
    </>
  );
}

export function BookLabels({ passages = [], selectedId, disabled }) {
  const [open, setOpen] = useState(false);
  const books = passages.filter(book => book.book_qr);
  const unavailable = disabled || !books.length;
  useEffect(() => {
    if (unavailable) setOpen(false);
  }, [unavailable]);

  return (
    <>
      <button type="button" className="book-qr-open" aria-haspopup="dialog" disabled={unavailable}
        onClick={() => setOpen(true)}>
        <QrCode size={16} />Book QR labels
      </button>
      {open && !unavailable && createPortal(
        <LabelDialog books={books} selectedId={selectedId} onClose={() => setOpen(false)} />,
        document.body,
      )}
    </>
  );
}
