import { Component, useEffect, useRef, type ErrorInfo, type ReactNode } from "react";
import { AlertTriangle, Copy, RotateCcw, X } from "lucide-react";
import { api, type Appearance } from "./bridge";

export class ErrorBoundary extends Component<
  { children: ReactNode },
  { error: Error | null; copied: boolean }
> {
  state = { error: null as Error | null, copied: false };

  static getDerivedStateFromError(error: Error) {
    return { error, copied: false };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("StemStudio AI UI Error:", error, info.componentStack);
  }

  private copyError = async () => {
    const err = this.state.error;
    const text = err ? `${err.name}: ${err.message}\n${err.stack ?? ""}`.trim() : "Unknown error";
    try {
      await api.copy(text);
    } catch {
      try {
        await navigator.clipboard.writeText(text);
      } catch {
        // ignore clipboard failure
      }
    }
    this.setState({ copied: true });
  };

  render() {
    if (!this.state.error) return this.props.children;
    const details = `${this.state.error.name}: ${this.state.error.message}`;
    return <div className="app-shell">
      <main className="content" style={{ display: "grid", placeItems: "center", padding: "24px" }}>
        <div className="modal" style={{ maxWidth: 520, padding: 24, gap: 16 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <AlertTriangle size={22} color="#dc2626" />
            <h2 style={{ fontSize: 19 }}>Unexpected UI Error</h2>
          </div>
          <p className="subtitle" style={{ marginTop: 0 }}>
            StemStudio AI caught an unexpected interface error instead of closing or showing a blank screen.
          </p>
          <pre className="log-output" style={{ marginTop: 0, maxHeight: 160 }}>{details}</pre>
          <div className="button-row" style={{ gap: 10 }}>
            <button className="primary" onClick={() => window.location.reload()}>
              <RotateCcw size={15} /> Reload
            </button>
            <button className="secondary" onClick={() => void this.copyError()}>
              <Copy size={15} /> {this.state.copied ? "Copied!" : "Copy Error"}
            </button>
          </div>
        </div>
      </main>
    </div>;
  }
}

export function Logo({ size = 36 }: { size?: number }) {
  return <svg width={size} height={size} viewBox="0 0 128 128" aria-hidden="true" className="shrink-0">
    <rect x="2" y="2" width="124" height="124" rx="29" fill="#17181c" />
    <rect x="3" y="3" width="122" height="122" rx="28" fill="none" stroke="#303139" strokeWidth="2" />
    <g fill="none" strokeLinecap="round" strokeWidth="6">
      <path d="M23 57v14m11-24v34m11-45v56m11-37v18" stroke="#fff" />
      <path d="M67 30v68m11-46v24m11-38v52m11-35v18m11-24v30" stroke="#dc2626" />
    </g>
  </svg>;
}

export function Segmented<T extends string>({ label, value, options, onChange, disabled = false, className = "" }: {
  label: string; value: T; options: { value: T; label: string }[];
  onChange: (value: T) => void; disabled?: boolean; className?: string;
}) {
  return <div role="group" aria-label={label} className={`segmented${className ? ` ${className}` : ""}`}>
    {options.map(option => <button key={option.value} type="button" disabled={disabled}
      aria-pressed={value === option.value} onClick={() => onChange(option.value)}>{option.label}</button>)}
  </div>;
}

export const appearances: { value: Appearance; label: string }[] = [
  { value: "dark", label: "Dark" }, { value: "system", label: "System" }, { value: "light", label: "Light" },
];

export function Switch({ label, checked, onChange }: { label: string; checked: boolean; onChange: (checked: boolean) => void }) {
  return <button type="button" role="switch" aria-checked={checked} aria-label={label}
    className="switch" onClick={() => onChange(!checked)}><span /></button>;
}

export function Modal({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    const dialog = ref.current;
    const focusable = () => Array.from(dialog?.querySelectorAll<HTMLElement>(
      'button:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex="0"]',
    ) ?? []);
    focusable()[0]?.focus();
    const keydown = (event: KeyboardEvent) => {
      if (event.key === "Escape") { event.preventDefault(); closeRef.current(); }
      if (event.key === "Tab") {
        const elements = focusable();
        const first = elements[0], last = elements.at(-1);
        if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
        else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
      }
    };
    document.addEventListener("keydown", keydown);
    return () => { document.removeEventListener("keydown", keydown); previous?.focus(); };
  }, []);
  return <div className="modal-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) onClose(); }}>
    <div ref={ref} role="dialog" aria-modal="true" aria-labelledby="modal-title" className="modal">
      <div className="modal-heading"><h2 id="modal-title">{title}</h2>
        <button className="icon-button" aria-label="Close settings" onClick={onClose}><X size={19} /></button>
      </div>
      <div className="modal-body">{children}</div>
    </div>
  </div>;
}
