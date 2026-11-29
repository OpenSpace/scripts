import { useEffect, useRef } from 'react';
import type { EngineState } from '../hooks/useFftEngine';
import { BAND_COLORS, type BandMapping } from '../lib/types';

const F_MIN = 20;
const F_MAX = 20000;
const LOG_SPAN = Math.log(F_MAX / F_MIN);
const GRID_FREQS = [50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000];
/** Grab tolerance (px) around a band's edges for resizing. */
const EDGE_PX = 6;
/** Smallest band width (px) that resizing allows. */
const MIN_WIDTH_PX = 8;

type DragMode = 'move' | 'low' | 'high';

interface Hit {
  id: string;
  mode: DragMode;
}

interface Drag extends Hit {
  pointerId: number;
  startX: number;
  startLow: number;
  startHigh: number;
}

interface Props {
  stateRef: { current: EngineState };
  mappings: BandMapping[];
  /** Called while dragging a band overlay to move or resize it. */
  onUpdateMapping: (id: string, patch: Partial<BandMapping>) => void;
}

/** x position (px) of frequency `f` on a log axis of width `w`. */
function xForFreq(f: number, w: number): number {
  return (Math.log(Math.min(Math.max(f, F_MIN), F_MAX) / F_MIN) / LOG_SPAN) * w;
}

/** Frequency at x position `x` on a log axis of width `w`. */
function freqForX(x: number, w: number): number {
  return F_MIN * Math.exp((x / w) * LOG_SPAN);
}

/** Round to 3 significant digits so dragged values stay readable (e.g. 20.4, 1230). */
function roundHz(f: number): number {
  const digits = 2 - Math.floor(Math.log10(f));
  if (digits >= 0) {
    const p = Math.pow(10, digits);
    return Math.round(f * p) / p;
  }
  const p = Math.pow(10, -digits);
  return Math.round(f / p) * p;
}

function formatHz(f: number): string {
  return f >= 1000 ? `${roundHz(f) / 1000}k` : `${roundHz(f)}`;
}

/**
 * Live spectrum on a log-frequency axis with one colored overlay per
 * mapping (its band range and current smoothed level). Overlays can be
 * dragged to move the band, or dragged at their edges to resize it.
 */
export function SpectrumView({ stateRef, mappings, onUpdateMapping }: Props): React.ReactElement {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const mappingsRef = useRef(mappings);
  mappingsRef.current = mappings;
  const onUpdateRef = useRef(onUpdateMapping);
  onUpdateRef.current = onUpdateMapping;

  const hoverRef = useRef<Hit | null>(null);
  const dragRef = useRef<Drag | null>(null);

  // Drawing loop
  useEffect(() => {
    let raf = 0;

    const draw = (): void => {
      raf = requestAnimationFrame(draw);
      const canvas = canvasRef.current;
      if (!canvas) return;

      const dpr = window.devicePixelRatio || 1;
      const w = canvas.clientWidth;
      const h = canvas.clientHeight;
      if (w === 0 || h === 0) return;
      if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
        canvas.width = Math.round(w * dpr);
        canvas.height = Math.round(h * dpr);
      }

      const ctx = canvas.getContext('2d');
      if (!ctx) return;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, w, h);

      const state = stateRef.current;
      const freqData = state.freqData;
      const sampleRate = state.sampleRate;
      const fftSize = state.fftSize;
      const binHz = sampleRate > 0 && fftSize > 0 ? sampleRate / fftSize : 0;

      // Grid + labels
      ctx.strokeStyle = 'rgba(255,255,255,0.08)';
      ctx.fillStyle = 'rgba(255,255,255,0.45)';
      ctx.font = '10px system-ui, sans-serif';
      ctx.lineWidth = 1;
      for (const f of GRID_FREQS) {
        const x = xForFreq(f, w);
        ctx.beginPath();
        ctx.moveTo(x, 0);
        ctx.lineTo(x, h);
        ctx.stroke();
        ctx.fillText(f >= 1000 ? `${f / 1000}k` : `${f}`, x + 3, h - 4);
      }

      // Spectrum (log-spaced sampling)
      if (freqData && binHz > 0) {
        ctx.beginPath();
        ctx.moveTo(0, h);
        const steps = Math.max(120, Math.floor(w / 2));
        for (let s = 0; s <= steps; s++) {
          const x = (s / steps) * w;
          const f = freqForX(x, w);
          const bin = f / binHz;
          const i0 = Math.min(freqData.length - 1, Math.floor(bin));
          const i1 = Math.min(freqData.length - 1, i0 + 1);
          const frac = bin - Math.floor(bin);
          const v = (freqData[i0] * (1 - frac) + freqData[i1] * frac) / 255;
          ctx.lineTo(x, h - v * (h - 8) - 4);
        }
        ctx.lineTo(w, h);
        ctx.closePath();
        const grad = ctx.createLinearGradient(0, 0, 0, h);
        grad.addColorStop(0, 'rgba(79,195,247,0.55)');
        grad.addColorStop(1, 'rgba(79,195,247,0.06)');
        ctx.fillStyle = grad;
        ctx.fill();
        ctx.strokeStyle = 'rgba(79,195,247,0.9)';
        ctx.stroke();
      } else {
        ctx.fillStyle = 'rgba(255,255,255,0.35)';
        ctx.font = '12px system-ui, sans-serif';
        ctx.fillText('No audio — start a capture to see the spectrum', 12, 20);
      }

      // Band overlays
      const bands = state.bands;
      const active = dragRef.current ?? hoverRef.current;
      mappingsRef.current.forEach((m, idx) => {
        if (!m.enabled) return;
        const color = BAND_COLORS[idx % BAND_COLORS.length];
        const x0 = xForFreq(m.lowHz, w);
        const x1 = xForFreq(m.highHz, w);
        const isActive = active?.id === m.id;

        ctx.fillStyle = withAlpha(color, isActive ? 0.2 : 0.1);
        ctx.fillRect(x0, 0, x1 - x0, h);
        ctx.strokeStyle = withAlpha(color, 0.8);
        ctx.lineWidth = 1;
        ctx.strokeRect(x0 + 0.5, 0.5, x1 - x0 - 1, h - 1);

        // Emphasize the edge being hovered/dragged
        if (isActive && active.mode !== 'move') {
          const ex = active.mode === 'low' ? x0 : x1;
          ctx.strokeStyle = color;
          ctx.lineWidth = 3;
          ctx.beginPath();
          ctx.moveTo(ex, 0);
          ctx.lineTo(ex, h);
          ctx.stroke();
        }

        const band = bands.find((b) => b.id === m.id);
        if (band) {
          const y = h - band.smoothed * (h - 8) - 4;
          ctx.strokeStyle = color;
          ctx.lineWidth = 2;
          ctx.beginPath();
          ctx.moveTo(x0, y);
          ctx.lineTo(x1, y);
          ctx.stroke();
        }

        // Frequency readout for the hovered/dragged band
        if (isActive) {
          const label = `${formatHz(m.lowHz)} – ${formatHz(m.highHz)} Hz`;
          ctx.font = '11px system-ui, sans-serif';
          const tw = ctx.measureText(label).width;
          const lx = Math.min(Math.max(4, (x0 + x1) / 2 - tw / 2), w - tw - 4);
          ctx.fillStyle = 'rgba(0,0,0,0.6)';
          ctx.fillRect(lx - 4, 4, tw + 8, 16);
          ctx.fillStyle = color;
          ctx.fillText(label, lx, 16);
        }
      });
    };

    raf = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(raf);
  }, [stateRef]);

  // Pointer interaction: drag a band to move it, drag its edges to resize it.
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;

    const localX = (e: PointerEvent): number => e.clientX - canvas.getBoundingClientRect().left;

    const hitTest = (x: number): Hit | null => {
      const w = canvas.clientWidth;
      const ms = mappingsRef.current;
      // Topmost (last drawn) first
      for (let i = ms.length - 1; i >= 0; i--) {
        const m = ms[i];
        if (!m.enabled) continue;
        const x0 = xForFreq(m.lowHz, w);
        const x1 = xForFreq(m.highHz, w);
        // Keep the middle grabbable for narrow bands
        const edge = Math.min(EDGE_PX, (x1 - x0) / 3);
        if (Math.abs(x - x0) <= edge) return { id: m.id, mode: 'low' };
        if (Math.abs(x - x1) <= edge) return { id: m.id, mode: 'high' };
        if (x > x0 && x < x1) return { id: m.id, mode: 'move' };
      }
      return null;
    };

    const cursorFor = (hit: Hit | null, dragging: boolean): string => {
      if (!hit) return '';
      if (hit.mode === 'move') return dragging ? 'grabbing' : 'grab';
      return 'ew-resize';
    };

    const onPointerDown = (e: PointerEvent): void => {
      if (e.button !== 0) return;
      const hit = hitTest(localX(e));
      if (!hit) return;
      const m = mappingsRef.current.find((mm) => mm.id === hit.id);
      if (!m) return;
      e.preventDefault();
      canvas.setPointerCapture(e.pointerId);
      dragRef.current = {
        ...hit,
        pointerId: e.pointerId,
        startX: localX(e),
        startLow: m.lowHz,
        startHigh: m.highHz
      };
      canvas.style.cursor = cursorFor(hit, true);
    };

    const onPointerMove = (e: PointerEvent): void => {
      const x = localX(e);
      const drag = dragRef.current;
      if (!drag) {
        const hit = hitTest(x);
        hoverRef.current = hit;
        canvas.style.cursor = cursorFor(hit, false);
        return;
      }
      if (e.pointerId !== drag.pointerId) return;

      const w = canvas.clientWidth;
      const minRatio = Math.exp((MIN_WIDTH_PX / w) * LOG_SPAN);
      if (drag.mode === 'move') {
        // Shift both edges by the same log-distance, keeping the band's
        // width on the (log) axis and staying inside [F_MIN, F_MAX].
        let dLog = ((x - drag.startX) / w) * LOG_SPAN;
        const lo = Math.min(0, Math.log(F_MIN / drag.startLow));
        const hi = Math.max(0, Math.log(F_MAX / drag.startHigh));
        dLog = Math.min(hi, Math.max(lo, dLog));
        onUpdateRef.current(drag.id, {
          lowHz: roundHz(drag.startLow * Math.exp(dLog)),
          highHz: roundHz(drag.startHigh * Math.exp(dLog))
        });
      } else if (drag.mode === 'low') {
        const f = Math.min(drag.startHigh / minRatio, Math.max(F_MIN, freqForX(x, w)));
        onUpdateRef.current(drag.id, { lowHz: roundHz(f) });
      } else {
        const f = Math.max(drag.startLow * minRatio, Math.min(F_MAX, freqForX(x, w)));
        onUpdateRef.current(drag.id, { highHz: roundHz(f) });
      }
    };

    const endDrag = (e: PointerEvent): void => {
      const drag = dragRef.current;
      if (!drag || e.pointerId !== drag.pointerId) return;
      dragRef.current = null;
      if (canvas.hasPointerCapture(e.pointerId)) {
        canvas.releasePointerCapture(e.pointerId);
      }
      const hit = hitTest(localX(e));
      hoverRef.current = hit;
      canvas.style.cursor = cursorFor(hit, false);
    };

    const onPointerLeave = (): void => {
      if (!dragRef.current) {
        hoverRef.current = null;
        canvas.style.cursor = '';
      }
    };

    canvas.addEventListener('pointerdown', onPointerDown);
    canvas.addEventListener('pointermove', onPointerMove);
    canvas.addEventListener('pointerup', endDrag);
    canvas.addEventListener('pointercancel', endDrag);
    canvas.addEventListener('pointerleave', onPointerLeave);
    return () => {
      canvas.removeEventListener('pointerdown', onPointerDown);
      canvas.removeEventListener('pointermove', onPointerMove);
      canvas.removeEventListener('pointerup', endDrag);
      canvas.removeEventListener('pointercancel', endDrag);
      canvas.removeEventListener('pointerleave', onPointerLeave);
    };
  }, []);

  return <canvas ref={canvasRef} className="spectrum-canvas" />;
}

function withAlpha(hex: string, alpha: number): string {
  const r = parseInt(hex.slice(1, 3), 16);
  const g = parseInt(hex.slice(3, 5), 16);
  const b = parseInt(hex.slice(5, 7), 16);
  return `rgba(${r},${g},${b},${alpha})`;
}
