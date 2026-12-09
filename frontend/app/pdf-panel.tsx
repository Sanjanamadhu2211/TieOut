"use client";

import { useEffect, useRef, useState } from "react";
import { Document, Page, pdfjs } from "react-pdf";
import type { PdfTarget } from "./types";

// Bundle the worker with the app so it is never loaded from a CDN.
pdfjs.GlobalWorkerOptions.workerSrc = new URL(
  "pdfjs-dist/build/pdf.worker.min.mjs",
  import.meta.url,
).toString();

type Props = {
  target: PdfTarget;
  onClose: () => void;
};

export default function PdfPanel({ target, onClose }: Props) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const [pageSize, setPageSize] = useState<{
    width: number;
    height: number;
  } | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const wrap = wrapRef.current;
    if (!wrap) return;

    const resize = () => setWidth(wrap.clientWidth);
    resize();
    const observer = new ResizeObserver(resize);
    observer.observe(wrap);
    return () => observer.disconnect();
  }, []);

  const file = `/api/pdf?source=${encodeURIComponent(target.source)}`;
  const highlightStyle =
    target.bbox && pageSize
      ? {
          left: `${(target.bbox[0] / pageSize.width) * 100}%`,
          top: `${(target.bbox[1] / pageSize.height) * 100}%`,
          width: `${((target.bbox[2] - target.bbox[0]) / pageSize.width) * 100}%`,
          height: `${((target.bbox[3] - target.bbox[1]) / pageSize.height) * 100}%`,
        }
      : null;

  return (
    <section
      className="pdf-panel"
      data-testid="pdf-panel"
      aria-label="PDF viewer"
    >
      <div className="pdf-panel-head">
        <div>
          <p className="pdf-source">{target.source}</p>
          {target.page !== null ? (
            <p className="muted">Page {target.page}</p>
          ) : null}
        </div>
        <button
          type="button"
          className="close-button"
          onClick={onClose}
          aria-label="Close PDF viewer"
        >
          Close
        </button>
      </div>

      {target.page === null ? (
        <p className="pdf-no-page">
          This filing has no page view. The file name is shown above.
        </p>
      ) : failed ? (
        <p className="pdf-no-page">Could not load this PDF.</p>
      ) : (
        <div className="pdf-wrap" ref={wrapRef}>
          <Document
            file={file}
            loading={<p className="muted">Loading PDF…</p>}
            error={<p className="muted">Could not load this PDF.</p>}
            onLoadError={() => setFailed(true)}
          >
            {width > 0 ? (
              <div className="pdf-page-wrap">
                <Page
                  pageNumber={target.page}
                  width={width}
                  renderTextLayer={false}
                  renderAnnotationLayer={false}
                  loading={<p className="muted">Loading page…</p>}
                  error={<p className="muted">Could not load this page.</p>}
                  onLoadSuccess={(page) =>
                    setPageSize({
                      width: page.originalWidth,
                      height: page.originalHeight,
                    })
                  }
                />
                {highlightStyle ? (
                  <div
                    className="pdf-highlight"
                    data-testid="pdf-highlight"
                    style={highlightStyle}
                    aria-hidden="true"
                  />
                ) : null}
              </div>
            ) : null}
          </Document>
        </div>
      )}
    </section>
  );
}
