import { useLiveBandValue, type EngineState } from '../hooks/useFftEngine';
import {
  BAND_COLORS,
  DEFAULT_CURVE_STEEPNESS,
  type BandMapping,
  type MappingCurve
} from '../lib/types';

interface Props {
  mappings: BandMapping[];
  stateRef: { current: EngineState };
  onChange: (mappings: BandMapping[]) => void;
  onBrowse: (mappingId: string) => void;
}

export function MappingList({ mappings, stateRef, onChange, onBrowse }: Props): React.ReactElement {
  const update = (id: string, patch: Partial<BandMapping>): void => {
    onChange(mappings.map((m) => (m.id === id ? { ...m, ...patch } : m)));
  };

  const remove = (id: string): void => {
    onChange(mappings.filter((m) => m.id !== id));
  };

  const add = (): void => {
    const mapping: BandMapping = {
      id: `band-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`,
      enabled: true,
      property: '',
      lowHz: 100,
      highHz: 1000,
      min: 0,
      max: 1,
      curve: 'linear',
      steepness: DEFAULT_CURVE_STEEPNESS,
      factor: 1
    };
    onChange([...mappings, mapping]);
  };

  return (
    <section className="panel">
      <div className="panel-header">
        <h2>Band → property mappings</h2>
        <button onClick={add}>Add mapping</button>
      </div>
      {mappings.length === 0 && (
        <p className="hint">No mappings yet — add one to map a frequency band to a property.</p>
      )}
      <div className="mapping-list">
        {mappings.map((m, idx) => (
          <MappingRow
            key={m.id}
            mapping={m}
            color={BAND_COLORS[idx % BAND_COLORS.length]}
            stateRef={stateRef}
            onUpdate={(patch) => update(m.id, patch)}
            onRemove={() => remove(m.id)}
            onBrowse={() => onBrowse(m.id)}
          />
        ))}
      </div>
    </section>
  );
}

interface RowProps {
  mapping: BandMapping;
  color: string;
  stateRef: { current: EngineState };
  onUpdate: (patch: Partial<BandMapping>) => void;
  onRemove: () => void;
  onBrowse: () => void;
}

function MappingRow({ mapping, color, stateRef, onUpdate, onRemove, onBrowse }: RowProps): React.ReactElement {
  const band = useLiveBandValue(stateRef, mapping.id);
  const num = (v: string): number => Number(v);

  return (
    <div className={`mapping-row ${mapping.enabled ? '' : 'disabled'}`}>
      <div className="mapping-head">
        <input
          type="checkbox"
          checked={mapping.enabled}
          onChange={(e) => onUpdate({ enabled: e.target.checked })}
          title="Enable this mapping"
        />
        <span className="swatch" style={{ background: color }} />
        <input
          className="uri-input"
          type="text"
          value={mapping.property}
          placeholder="Property URI (e.g. Scene.Sun.Renderable.Layers.Sun.Sun.Gamma)"
          onChange={(e) => onUpdate({ property: e.target.value })}
        />
        <button onClick={onBrowse} title="Browse the OpenSpace property tree">
          Browse…
        </button>
        <span className="live-value" title="Current mapped value">
          {band ? band.value.toFixed(3) : '—'}
        </span>
        <button className="danger" onClick={onRemove} title="Remove mapping">
          ✕
        </button>
      </div>
      <div className="mapping-params">
        <label>
          From (Hz)
          <input
            type="number"
            min={1}
            value={mapping.lowHz}
            onChange={(e) => onUpdate({ lowHz: num(e.target.value) })}
          />
        </label>
        <label>
          To (Hz)
          <input
            type="number"
            min={1}
            value={mapping.highHz}
            onChange={(e) => onUpdate({ highHz: num(e.target.value) })}
          />
        </label>
        <label>
          Min
          <input
            type="number"
            step="any"
            value={mapping.min}
            onChange={(e) => onUpdate({ min: num(e.target.value) })}
          />
        </label>
        <label>
          Max
          <input
            type="number"
            step="any"
            value={mapping.max}
            onChange={(e) => onUpdate({ max: num(e.target.value) })}
          />
        </label>
        <label>
          Curve
          <select
            value={mapping.curve ?? 'linear'}
            onChange={(e) => onUpdate({ curve: e.target.value as MappingCurve })}
            title="How band intensity is mapped onto the Min..Max range"
          >
            <option value="linear">Linear</option>
            <option value="exponential">Exponential</option>
          </select>
        </label>
        {mapping.curve === 'exponential' && (
          <label title="Positive: stays near Min until the band gets loud. Negative: rises quickly, then levels off near Max. 0 = linear.">
            Steepness
            <input
              type="number"
              step={0.5}
              min={-20}
              max={20}
              value={mapping.steepness ?? DEFAULT_CURVE_STEEPNESS}
              onChange={(e) => {
                const v = num(e.target.value);
                onUpdate({ steepness: Number.isFinite(v) ? Math.max(-20, Math.min(20, v)) : 0 });
              }}
            />
          </label>
        )}
        <label title="Multiplies the final value (after Min/Max and the curve) before it is sent to OpenSpace">
          Factor
          <input
            type="number"
            step={0.1}
            value={mapping.factor ?? 1}
            onChange={(e) => {
              const v = num(e.target.value);
              onUpdate({ factor: Number.isFinite(v) ? v : 1 });
            }}
          />
        </label>
        <div className="band-meter" title="Smoothed band energy">
          <div
            className="band-meter-fill"
            style={{ width: `${(band?.smoothed ?? 0) * 100}%`, background: color }}
          />
        </div>
      </div>
    </div>
  );
}
