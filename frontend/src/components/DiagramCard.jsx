import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, Code2, Download, Maximize2, Minus, Plus, RotateCcw, X } from "lucide-react";
import { cachedUrl, parseSpec, renderUrl } from "../lib/diagram";

// follows the dark/light toggle so the diagram is redrawn in matching colours
function useTheme() {
  const get = () => document.documentElement.dataset.theme || "dark";
  const [theme, setTheme] = useState(get);
  useEffect(() => {
    const mo = new MutationObserver(() => setTheme(get()));
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    return () => mo.disconnect();
  }, []);
  return theme;
}

const fileName = (title) => (title || "diagram").replace(/[^\w]+/g, "-").replace(/^-|-$/g, "").slice(0, 60) || "diagram";

function Lightbox({ src, title, onClose }) {
  const [zoom, setZoom] = useState(1);
  useEffect(() => {
    const onKey = (e) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="lightbox" role="dialog" aria-modal="true" aria-label={title}
      onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="lightbox-bar">
        <span className="lightbox-title">{title}</span>
        <div className="lightbox-tools">
          <button className="icon-btn" onClick={() => setZoom((z) => Math.max(0.5, z - 0.25))} aria-label="Zoom out"><Minus size={16} /></button>
          <span className="zoom-val mono">{Math.round(zoom * 100)}%</span>
          <button className="icon-btn" onClick={() => setZoom((z) => Math.min(3, z + 0.25))} aria-label="Zoom in"><Plus size={16} /></button>
          <button className="icon-btn" onClick={() => setZoom(1)} aria-label="Reset zoom"><RotateCcw size={15} /></button>
          <a className="icon-btn" href={src} download={`${fileName(title)}.svg`} aria-label="Download SVG"><Download size={16} /></a>
          <button className="icon-btn" onClick={onClose} aria-label="Close"><X size={18} /></button>
        </div>
      </div>
      <div className="lightbox-stage" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
        <img src={src} alt={title} style={{ transform: `scale(${zoom})` }} />
      </div>
    </div>
  );
}

// A diagram inside an answer, shown like a figure in a report: the picture on a
// clean panel, a one-line caption underneath, and the buttons only on hover.
export default function DiagramCard({ code }) {
  const theme = useTheme();
  const spec = useMemo(() => parseSpec(code), [code]);
  const [src, setSrc] = useState(() => (spec ? cachedUrl(spec, theme) : null));
  const [failed, setFailed] = useState(!spec);
  const [open, setOpen] = useState(false);
  const [showSource, setShowSource] = useState(false);
  const title = spec?.title || "Diagram";

  useEffect(() => {
    if (!spec) return undefined;
    const ready = cachedUrl(spec, theme);
    if (ready) {
      setSrc(ready);
      setFailed(false);
      return undefined;
    }
    let cancelled = false;
    // keep showing the previous picture (e.g. other theme) until the new one is ready
    renderUrl(spec, theme)
      .then((url) => {
        if (cancelled) return;
        setSrc(url);
        setFailed(false);
      })
      .catch(() => !cancelled && setFailed(true));
    return () => {
      cancelled = true;
    };
  }, [spec, theme]);

  const state = failed ? "error" : src ? "ready" : "loading";

  return (
    <figure className={`dfig ${state}`}>
      <div className="dfig-canvas" onClick={() => state === "ready" && setOpen(true)}>
        {state === "loading" && (
          <div className="diagram-skeleton"><span className="spinner" /> Drawing diagram…</div>
        )}
        {state === "error" && (
          <div className="diagram-error">
            <AlertTriangle size={18} />
            <div><b>This diagram couldn't be drawn.</b><br />The rest of the answer is fine.</div>
          </div>
        )}
        {state === "ready" && (
          <>
            <img src={src} alt={title} />
            <div className="dfig-tools" onClick={(e) => e.stopPropagation()}>
              <button className={`icon-btn sm ${showSource ? "on" : ""}`} onClick={() => setShowSource((v) => !v)}
                title="Diagram data" aria-label="Show diagram data"><Code2 size={14} /></button>
              <a className="icon-btn sm" href={src} download={`${fileName(title)}.svg`} title="Download SVG" aria-label="Download SVG"><Download size={14} /></a>
              <button className="icon-btn sm" onClick={() => setOpen(true)} title="Enlarge" aria-label="Enlarge diagram"><Maximize2 size={14} /></button>
            </div>
          </>
        )}
      </div>
      {showSource && <pre className="diagram-source mono">{JSON.stringify(spec, null, 2)}</pre>}
      {spec?.title && <figcaption>{spec.title}</figcaption>}
      {open && src && <Lightbox src={src} title={title} onClose={() => setOpen(false)} />}
    </figure>
  );
}
