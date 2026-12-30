import React from 'react';
import type { CompatibleBucket, LoraSelection } from '../api';

interface Props {
  bucket: CompatibleBucket | null;
  selected: LoraSelection[];
  onChange: (next: LoraSelection[]) => void;
  disabled?: boolean;
}

const DEFAULT_STRENGTH = 1.0;
const MIN_STRENGTH = 0;
const MAX_STRENGTH = 1.5;
const STEP = 0.05;

const LoraPicker: React.FC<Props> = ({ bucket, selected, onChange, disabled }) => {
  const isChecked = (name: string) => selected.some((s) => s.name === name);
  const getStrength = (name: string) => {
    const found = selected.find((s) => s.name === name);
    return found ? found.strength : DEFAULT_STRENGTH;
  };

  const toggle = (name: string) => {
    if (disabled) return;
    if (isChecked(name)) {
      onChange(selected.filter((s) => s.name !== name));
    } else {
      onChange([...selected, { name, strength: DEFAULT_STRENGTH }]);
    }
  };

  const setStrength = (name: string, strength: number) => {
    if (disabled) return;
    if (!isChecked(name)) return;
    onChange(selected.map((s) => (s.name === name ? { ...s, strength } : s)));
  };

  const compatible = bucket?.compatible ?? [];
  const unclassified = bucket?.sin_clasificar ?? [];

  if (!bucket || (compatible.length === 0 && unclassified.length === 0)) {
    return <p className="hint">No hay LoRAs compatibles con esta familia.</p>;
  }

  const renderRow = (m: { name: string }, key: string) => {
    const checked = isChecked(m.name);
    const strength = getStrength(m.name);
    return (
      <div key={key} className="lora-row">
        <label className="lora-check">
          <input
            type="checkbox"
            checked={checked}
            disabled={disabled}
            onChange={() => toggle(m.name)}
          />
          <span className="lora-name">{m.name}</span>
        </label>
        <input
          type="range"
          className="lora-strength"
          min={MIN_STRENGTH}
          max={MAX_STRENGTH}
          step={STEP}
          value={strength}
          disabled={disabled || !checked}
          onChange={(e) => setStrength(m.name, Number(e.target.value))}
          aria-label={`Strength de ${m.name}`}
        />
        <span className="range-value">{strength.toFixed(2)}</span>
      </div>
    );
  };

  return (
    <div className="lora-picker">
      {compatible.length > 0 && (
        <div className="lora-group">
          <h4>Compatibles</h4>
          {compatible.map((m) => renderRow(m, `c-${m.name}`))}
        </div>
      )}
      {unclassified.length > 0 && (
        <div className="lora-group lora-group-warn">
          <h4>⚠ sin clasificar</h4>
          {unclassified.map((m) => renderRow(m, `u-${m.name}`))}
        </div>
      )}
    </div>
  );
};

export default LoraPicker;
