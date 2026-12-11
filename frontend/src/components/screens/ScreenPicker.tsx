import { SCREEN_KEYS, SCREEN_LABELS } from "../../lib/screens";

/** The screens a person may open: one tick each. Ticking every box means "no restriction" (they also get any screen added later). */
export function ScreenPicker({ value, onChange }: { value: string[]; onChange: (next: string[]) => void }) {
  const toggle = (key: string) => onChange(value.includes(key) ? value.filter((x) => x !== key) : SCREEN_KEYS.filter((x) => x === key || value.includes(x)));
  return (
    <fieldset className="screen-picker">
      <legend>Screens this person can open</legend>
      <div className="screen-picker-grid">
        {SCREEN_KEYS.map((key) => (
          <label key={key} className="screen-picker-item">
            <input type="checkbox" checked={value.includes(key)} onChange={() => toggle(key)} />
            {SCREEN_LABELS[key]}
          </label>
        ))}
      </div>
      <div className="screen-picker-actions">
        <button type="button" className="link-button" onClick={() => onChange([...SCREEN_KEYS])}>Tick all</button>
        <button type="button" className="link-button" onClick={() => onChange([])}>Clear</button>
        {value.length === 0 ? <span className="screen-picker-warn">Tick at least one screen.</span> : null}
      </div>
    </fieldset>
  );
}
