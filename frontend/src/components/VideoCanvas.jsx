import React, { useRef, useState } from "react";
import {
  Crosshair,
  Gauge,
  OctagonAlert,
  Pause,
  Play,
  RotateCcw,
  ShieldAlert,
  Square,
  Video,
  X,
} from "lucide-react";

const FRAME_W = 960;
const FRAME_H = 540;

const MODE_META = {
  none: { label: "Inspect", required: 0 },
  zone: { label: "Draw Restricted Zone (4 pts)", required: 4 },
  speed: { label: "Draw Speed Lines A & B (4 pts)", required: 4 },
  stopline: { label: "Draw Stop Line (2 pts)", required: 2 },
};

export default function VideoCanvas({
  status,
  runtimeConfig,
  onSaveConfig,
  onStreamControl,
}) {
  const stageRef = useRef(null);
  const [drawMode, setDrawMode] = useState("none");
  const [draftPoints, setDraftPoints] = useState([]);

  const activeModeMeta = MODE_META[drawMode];
  const isDrawing = drawMode !== "none";
  const streamStatus = status?.status || "idle";
  const sourceType = runtimeConfig?.source_type || "none";
  const hasActiveSource = sourceType !== "none";

  const selectMode = (mode) => {
    setDrawMode(mode);
    setDraftPoints([]);
  };

  const handleStageClick = async (e) => {
    if (!isDrawing || !stageRef.current) return;

    const rect = stageRef.current.getBoundingClientRect();
    const x = Math.round(
      Math.max(0, Math.min(FRAME_W, ((e.clientX - rect.left) / rect.width) * FRAME_W))
    );
    const y = Math.round(
      Math.max(0, Math.min(FRAME_H, ((e.clientY - rect.top) / rect.height) * FRAME_H))
    );

    const nextPts = [...draftPoints, [x, y]];
    const required = activeModeMeta.required;

    if (nextPts.length < required) {
      setDraftPoints(nextPts);
      return;
    }

    // Completed calibration shape -> push to backend /api/config
    if (drawMode === "zone") {
      await onSaveConfig({ restricted_zone: nextPts });
    } else if (drawMode === "speed") {
      await onSaveConfig({
        speed_line_a: [nextPts[0], nextPts[1]],
        speed_line_b: [nextPts[2], nextPts[3]],
      });
    } else if (drawMode === "stopline") {
      await onSaveConfig({ stop_line: nextPts });
    }

    setDraftPoints([]);
    setDrawMode("none");
  };

  const resetDefaults = async () => {
    setDraftPoints([]);
    setDrawMode("none");
    await onSaveConfig({
      restricted_zone: [
        [70, 330],
        [340, 330],
        [340, 490],
        [70, 490],
      ],
      speed_line_a: [
        [180, 260],
        [780, 260],
      ],
      speed_line_b: [
        [140, 410],
        [820, 410],
      ],
      stop_line: [
        [160, 360],
        [800, 360],
      ],
    });
  };

  return (
    <section className="panel">
      <div className="panel-header">
        <div className="panel-title">
          <Video size={18} />
          <span>Live Annotated Feed & Interactive Calibration</span>
        </div>
        <span className="mono" style={{ fontSize: "0.75rem", color: "var(--text-secondary)" }}>
          {FRAME_W}x{FRAME_H} | {runtimeConfig?.source || "No source"}
        </span>
      </div>

      <div className="calibration-toolbar">
        <button
          type="button"
          className={`btn ${drawMode === "none" ? "btn-active" : ""}`}
          onClick={() => selectMode("none")}
        >
          <Crosshair size={14} />
          Inspect
        </button>
        <button
          type="button"
          className={`btn ${drawMode === "zone" ? "btn-amber" : ""}`}
          onClick={() => selectMode("zone")}
        >
          <ShieldAlert size={14} />
          Draw Restricted Zone (4 pts)
        </button>
        <button
          type="button"
          className={`btn ${drawMode === "speed" ? "btn-active" : ""}`}
          onClick={() => selectMode("speed")}
        >
          <Gauge size={14} />
          Draw Speed Lines A &amp; B (4 pts)
        </button>
        <button
          type="button"
          className={`btn ${drawMode === "stopline" ? "btn-danger" : ""}`}
          onClick={() => selectMode("stopline")}
        >
          <OctagonAlert size={14} />
          Draw Stop Line (2 pts)
        </button>
        <button type="button" className="btn" onClick={resetDefaults}>
          <RotateCcw size={14} />
          Reset ROIs
        </button>
      </div>

      <div
        ref={stageRef}
        className={`video-stage ${isDrawing ? "drawing" : ""}`}
        onClick={handleStageClick}
      >
        <img
          src="/api/video_feed"
          alt="Live Traffic Violation Stream"
          className="video-feed-img"
          draggable={false}
        />

        {isDrawing && (
          <svg
            className="calibration-svg"
            viewBox={`0 0 ${FRAME_W} ${FRAME_H}`}
            preserveAspectRatio="none"
          >
            {drawMode === "zone" && draftPoints.length >= 2 && (
              <polyline
                points={draftPoints.map((p) => `${p[0]},${p[1]}`).join(" ")}
                fill="rgba(245, 158, 11, 0.18)"
                stroke="#f59e0b"
                strokeWidth="3"
                strokeDasharray="6 4"
              />
            )}
            {drawMode === "speed" && draftPoints.length >= 2 && (
              <line
                x1={draftPoints[0][0]}
                y1={draftPoints[0][1]}
                x2={draftPoints[1][0]}
                y2={draftPoints[1][1]}
                stroke="#38bdf8"
                strokeWidth="3"
              />
            )}
            {draftPoints.map((pt, idx) => (
              <g key={`${pt[0]}-${pt[1]}-${idx}`}>
                <circle
                  cx={pt[0]}
                  cy={pt[1]}
                  r="7"
                  fill="#38bdf8"
                  stroke="#0f172a"
                  strokeWidth="2"
                />
                <text
                  x={pt[0] + 10}
                  y={pt[1] - 8}
                  fill="#f8fafc"
                  fontSize="14"
                  fontWeight="700"
                >
                  P{idx + 1}
                </text>
              </g>
            ))}
          </svg>
        )}
      </div>

      {isDrawing && (
        <div className="hint-banner">
          <span>
            <strong>{activeModeMeta.label}:</strong> Click point{" "}
            {draftPoints.length + 1} of {activeModeMeta.required} directly on the video feed.
          </span>
          <button
            type="button"
            className="btn"
            style={{ padding: "3px 8px" }}
            onClick={() => selectMode("none")}
          >
            <X size={13} />
            Cancel
          </button>
        </div>
      )}

      <div className="stream-controls-bar">
        <div className="control-group">
          {streamStatus === "paused" ? (
            <button
              type="button"
              className="btn btn-emerald"
              disabled={!hasActiveSource}
              onClick={() => onStreamControl("resume")}
            >
              <Play size={14} />
              Resume
            </button>
          ) : (
            <button
              type="button"
              className="btn btn-amber"
              disabled={!hasActiveSource || streamStatus !== "running"}
              onClick={() => onStreamControl("pause")}
            >
              <Pause size={14} />
              Pause
            </button>
          )}
          <button
            type="button"
            className="btn"
            disabled={!hasActiveSource}
            onClick={() => onStreamControl("restart")}
          >
            <RotateCcw size={14} />
            Restart
          </button>
          <button
            type="button"
            className="btn btn-danger"
            disabled={!hasActiveSource}
            onClick={() => onStreamControl("stop")}
          >
            <Square size={14} />
            Stop &amp; Purge Temp
          </button>
        </div>

        <span style={{ fontSize: "0.75rem", color: "var(--text-secondary)" }}>
          Zero-Persistence: Stopping deletes any temporary uploaded video immediately.
        </span>
      </div>
    </section>
  );
}
