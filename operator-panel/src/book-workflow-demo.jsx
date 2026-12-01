import React from 'react';

const steps = [
  ['01', 'Upload scans', 'NLB staff'],
  ['02', 'Extract & suggest', 'School server'],
  ['03', 'Review draft', 'NLB staff'],
  ['04', 'Publish & label', 'Reading Pod'],
];

export function BookWorkflowDemo() {
  return (
    <div className="book-demo">
      <div className="demo-heading">
        <div><p className="eyebrow">Book preparation</p><h2>Add a book to the Reading Pod</h2><p>From scanned pages to a reviewed, ready-to-read experience.</p></div>
        <span className="demo-badge">Example only · no data is saved</span>
      </div>
      <ol className="demo-steps" aria-label="Proposed book workflow">
        {steps.map(([number, title, owner], index) => <li key={number} className={index === 2 ? 'current' : ''}><span>{number}</span><div><strong>{title}</strong><small>{owner}</small></div></li>)}
      </ol>
      <div className="demo-grid">
        <section className="card demo-upload" aria-labelledby="upload-title">
          <div className="demo-section-heading"><div><p className="eyebrow">Step 01</p><h3 id="upload-title">Scanned pages</h3></div><span className="demo-status">Example upload</span></div>
          <p>Upload pages in reading order. Scans are held temporarily in S3 for the school server to pick up.</p>
          <div className="demo-drop"><span aria-hidden="true">↑</span><strong>Drop scanned pages here</strong><small>or choose files to upload</small><button type="button" disabled>Choose files</button></div>
          <div className="demo-files"><div><span className="file-icon">01</span><div><strong>page-01.jpg</strong><small>Cover · first page</small></div><span>Ready</span></div><div><span className="file-icon">02</span><div><strong>page-02.jpg</strong><small>Story page</small></div><span>Ready</span></div><div><span className="file-icon">03</span><div><strong>page-03.jpg</strong><small>Story page</small></div><span>Ready</span></div></div>
          <small>Example pages shown in order. Temporary scans would be deleted after the draft is uploaded and checked.</small>
        </section>
        <section className="card demo-review" aria-labelledby="review-title">
          <div className="demo-section-heading"><div><p className="eyebrow">Steps 02–03</p><h3 id="review-title">Review the draft</h3></div><span className="review-badge">Awaiting review</span></div>
          <p>The school server extracts text and images, then suggests sound and lighting effects for staff to review.</p>
          <div className="demo-book-title"><div><small>EXAMPLE BOOK</small><strong>The Little Seed</strong></div><span>Page 2 of 3</span></div>
          <div className="demo-page"><div className="demo-page-art" aria-label="Illustration placeholder"><span aria-hidden="true">✿</span><small>Extracted illustration</small></div><div className="demo-excerpt"><small>EXTRACTED TEXT</small><p>“The little seed woke up to the sound of rain. Slowly, it reached towards the light.”</p><span>Check the text against the scanned page.</span></div></div>
          <div className="demo-checkpoint"><div className="checkpoint-heading"><div><small>EXAMPLE CHECKPOINT</small><strong>“the sound of rain”</strong></div><span>Suggested</span></div><div className="effect-list"><div><span aria-hidden="true">♪</span><div><strong>Sound</strong><small>Soft rainfall</small></div></div><div><span aria-hidden="true">✦</span><div><strong>Lighting</strong><small>Gentle blue glow</small></div></div></div><small>Staff can check the phrase and suggested effects before approval.</small></div>
          <div className="demo-actions"><button type="button" disabled>Request changes</button><button type="button" className="demo-primary" disabled>Approve book</button></div>
        </section>
      </div>
      <section className="demo-publish" aria-label="Publishing and QR label"><div className="demo-qr" aria-hidden="true">▦</div><div><p className="eyebrow">Step 04 · After approval</p><h3>Publish and print a QR label</h3><p>The label will let readers open the approved book in the Reading Pod.</p></div><button type="button" disabled>Publish &amp; print label</button></section>
    </div>
  );
}
