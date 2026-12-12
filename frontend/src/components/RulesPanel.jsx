import React, { useEffect, useState } from "react";
import { ArrowDown, ArrowLeft, ArrowRight, ArrowUp, Sliders } from "lucide-react";

const DIRECTION_PRESETS = [
  { label: "Down", vec: [0, 1], Icon: ArrowDown },
  { label: "Up", vec: [0, -1], Icon: ArrowUp },
  { label: "Right", vec: [1, 0], Icon: ArrowRight },
  { label: "Left", vec: [-1, 0], Icon: ArrowLeft },
];

export default function RulesPanel({ runtimeConfig, signalInfo, onSaveConfig }) {
  const [trapDist, setTrapDist] = useState(runtimeConfig?.speed_trap_distance_m ?? 10);
  const [speedLimit, setSpeedLimit] = useState(runtimeConfig?.speed_limit_kmh ?? 60);

  useEffect(() => {
    if (runtimeConfig) {
      setTrapDist(runtimeConfig.speed_trap_distance_m ?? 10);
      setSpeedLimit(runtimeConfig.speed_limit_kmh ?? 60);
    }
  }, [runtimeConfig?.speed_trap_distance_m, runtimeConfig?.speed_limit_kmh]);

  const currentDir = runtimeConfig?.allowed_direction || [0, 1];
  const signalMode = runtimeConfig?.signal_mode || "AUTO";
  const conf = runtimeConfig?.confidence_threshold ?? 0.4;
  const cooldown = runtimeConfig?.cooldown_seconds ?? 15;
  const minDisp = runtimeConfig?.min_displacement_px ?? 25;
  const monitorPedestrians = Boolean(runtimeConfig?.monitor_pedestrians);

  const isSameDir = (a, b) => Number(a[0]) === Number(b[0]) && Number(a[1]) === Number(b[1]);

  const applySpeedSettings = (e) => {
    e.preventDefault();
    onSaveConfig({
      speed_trap_distance_m: Number(trapDist),
      speed_limit_kmh: Number(speedLimit),
    });
  };

  return (
    <section className="panel">
      <div className="panel-header">
        <div className="panel-title">
          <Sliders size={18} />
          <span>Rule Calibration &amp; Signal Override</span>
        </div>
      </div>

      <div className="field-group">
        <label className="field-label">Allowed Traffic Flow (Wrong-Way Vector)</label>
        <div className="four-col">
          {DIRECTION_PRESETS.map(({ label, vec, Icon }) => {
            const active = isSameDir(currentDir, vec);
            return (
              <button
                key={label}
                type="button"
                className={`btn ${active ? "btn-active" : ""}`}
                onClick={() => onSaveConfig({ allowed_direction: vec })}
              >
                <Icon size={14} />
                {label}
              </button>
            );
          })}
        </div>
      </div>

      <form onSubmit={applySpeedSettings} className="field-group">
        <div className="two-col">
          <div>
            <label className="field-label">Trap Distance (m)</label>
            <input
              type="number"
              min="1"
              max="200"
              step="0.5"
              className="input mono"
              value={trapDist}
              onChange={(e) => setTrapDist(e.target.value)}
            />
          </div>
          <div>
            <label className="field-label">Speed Limit (km/h)</label>
            <input
              type="number"
              min="10"
              max="200"
              step="1"
              className="input mono"
              value={speedLimit}
              onChange={(e) => setSpeedLimit(e.target.value)}
            />
          </div>
        </div>
        <button type="submit" className="btn" style={{ marginTop: 6 }}>
          Apply Speed Trap Calibration
        </button>
      </form>

      <div className="field-group">
        <label className="field-label">
          <span>Traffic Signal Phase</span>
          <span className="mono" style={{ color: "var(--text-primary)" }}>
            {signalInfo?.state || "UNKNOWN"} [{signalInfo?.source || "AUTO"}]
          </span>
        </label>
        <div className="three-col">
          <button
            type="button"
            className={`btn ${signalMode === "AUTO" ? "btn-active" : ""}`}
            onClick={() => onSaveConfig({ signal_mode: "AUTO" })}
          >
            AUTO
          </button>
          <button
            type="button"
            className={`btn ${signalMode === "FORCE_RED" ? "btn-danger" : ""}`}
            onClick={() => onSaveConfig({ signal_mode: "FORCE_RED" })}
          >
            Force RED
          </button>
          <button
            type="button"
            className={`btn ${signalMode === "FORCE_GREEN" ? "btn-emerald" : ""}`}
            onClick={() => onSaveConfig({ signal_mode: "FORCE_GREEN" })}
          >
            Force GREEN
          </button>
        </div>
      </div>

      <div className="field-group">
        <label className="field-label">
          <span>Confidence Threshold</span>
          <span className="mono">{Number(conf).toFixed(2)}</span>
        </label>
        <input
          type="range"
          min="0.15"
          max="0.85"
          step="0.05"
          value={conf}
          onChange={(e) => onSaveConfig({ confidence_threshold: parseFloat(e.target.value) })}
        />
      </div>

      <div className="two-col">
        <div className="field-group">
          <label className="field-label">
            <span>Cooldown (s)</span>
            <span className="mono">{cooldown}s</span>
          </label>
          <input
            type="range"
            min="3"
            max="60"
            step="1"
            value={cooldown}
            onChange={(e) => onSaveConfig({ cooldown_seconds: parseInt(e.target.value, 10) })}
          />
        </div>
        <div className="field-group">
          <label className="field-label">
            <span>Min Disp (px)</span>
            <span className="mono">{minDisp}px</span>
          </label>
          <input
            type="range"
            min="10"
            max="100"
            step="5"
            value={minDisp}
            onChange={(e) => onSaveConfig({ min_displacement_px: parseInt(e.target.value, 10) })}
          />
        </div>
      </div>

      <label className="toggle-row" style={{ cursor: "pointer" }}>
        <span>Monitor Pedestrians (COCO Class 0)</span>
        <input
          type="checkbox"
          checked={monitorPedestrians}
          onChange={(e) => onSaveConfig({ monitor_pedestrians: e.target.checked })}
        />
      </label>
    </section>
  );
}
