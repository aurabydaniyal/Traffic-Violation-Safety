import React, { useMemo, useState } from "react";
import { Activity, Download, FileJson, ShieldCheck, Trash2, X } from "lucide-react";

const FILTERS = ["ALL", "WRONG_WAY", "RESTRICTED_ZONE", "OVERSPEEDING", "RED_LIGHT_JUMP"];

const TYPE_COLORS = {
  WRONG_WAY: "#ef4444",
  RESTRICTED_ZONE: "#f59e0b",
  OVERSPEEDING: "#f97316",
  RED_LIGHT_JUMP: "#dc2626",
};

export default function EvidenceConsole({ status, violationsData, onClearLogs }) {
  const [filter, setFilter] = useState("ALL");
  const [selectedSnapshot, setSelectedSnapshot] = useState(null);

  const violations = violationsData?.violations || [];
  const summary = violationsData?.summary || { total: 0, by_type: {} };
  const byType = summary.by_type || {};

  const filtered = useMemo(() => {
    if (filter === "ALL") return violations;
    return violations.filter((item) => item.violation_type === filter);
  }, [violations, filter]);

  const sigState = status?.signal?.state || "UNKNOWN";
  const sigColor =
    sigState === "RED"
      ? "var(--accent-crimson)"
      : sigState === "GREEN"
      ? "var(--accent-emerald)"
      : sigState === "YELLOW"
      ? "var(--accent-amber)"
      : "var(--text-secondary)";

  const totalCount = Math.max(1, summary.total || 0);

  return (
    <aside className="panel" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      <div className="panel-header" style={{ marginBottom: 0 }}>
        <div className="panel-title">
          <Activity size={18} />
          <span>Live Telemetry &amp; Evidence Console</span>
        </div>
        <div className="control-group">
          <a href="/api/export/csv" className="btn" download="violations.csv">
            <Download size={13} />
            CSV
          </a>
          <a href="/api/export/json" className="btn" download="violations.json">
            <FileJson size={13} />
            JSON
          </a>
          <button
            type="button"
            className="btn btn-danger"
            onClick={onClearLogs}
            disabled={violations.length === 0}
          >
            <Trash2 size={13} />
            Clear
          </button>
        </div>
      </div>

      {/* Telemetry Strip */}
      <div className="telemetry-strip">
        <div className="metric-card">
          <div className="metric-label">Pipeline FPS</div>
          <div className="metric-value mono">{status?.fps ?? 0}</div>
        </div>
        <div className="metric-card">
          <div className="metric-label">Active Tracks</div>
          <div className="metric-value mono">{status?.active_tracks ?? 0}</div>
        </div>
        <div className="metric-card">
          <div className="metric-label">Signal State</div>
          <div className="metric-value mono" style={{ color: sigColor }}>
            {sigState}
          </div>
        </div>
        <div className="metric-card">
          <div className="metric-label">Violations</div>
          <div className="metric-value mono" style={{ color: "var(--accent-amber)" }}>
            {summary.total ?? 0}
          </div>
        </div>
      </div>

      {/* Analytics Summary Bar */}
      <div>
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            fontSize: "0.74rem",
            color: "var(--text-secondary)",
            flexWrap: "wrap",
            gap: 8,
          }}
        >
          <span>Wrong-Way: {byType.WRONG_WAY || 0}</span>
          <span>Zone: {byType.RESTRICTED_ZONE || 0}</span>
          <span>Overspeed: {byType.OVERSPEEDING || 0}</span>
          <span>Red-Light: {byType.RED_LIGHT_JUMP || 0}</span>
        </div>
        <div className="summary-bar">
          {["WRONG_WAY", "RESTRICTED_ZONE", "OVERSPEEDING", "RED_LIGHT_JUMP"].map((k) => {
            const count = byType[k] || 0;
            const pct = summary.total ? (count / totalCount) * 100 : 0;
            return (
              <div
                key={k}
                style={{
                  width: `${pct}%`,
                  background: TYPE_COLORS[k],
                }}
              />
            );
          })}
        </div>
      </div>

      {/* Filter Pills */}
      <div className="filter-pills">
        {FILTERS.map((f) => (
          <button
            key={f}
            type="button"
            className={`pill ${filter === f ? "active" : ""}`}
            onClick={() => setFilter(f)}
          >
            {f}
          </button>
        ))}
      </div>

      {/* Scrollable Evidence Feed */}
      <div className="evidence-list">
        {filtered.length === 0 ? (
          <div
            style={{
              textAlign: "center",
              padding: "36px 16px",
              color: "var(--text-secondary)",
              fontSize: "0.84rem",
              border: "1px dashed var(--border-subtle)",
              borderRadius: "var(--radius-md)",
            }}
          >
            <ShieldCheck size={28} style={{ color: "var(--accent-emerald)", marginBottom: 8 }} />
            <div>No recorded violations for this filter.</div>
          </div>
        ) : (
          filtered.map((item) => (
            <div key={item.id} className="evidence-card">
              <img
                src={item.snapshot_url}
                alt={`${item.violation_type} snapshot`}
                className="evidence-thumb"
                onClick={() => setSelectedSnapshot(item)}
              />
              <div style={{ minWidth: 0, display: "flex", flexDirection: "column", gap: 4 }}>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 6 }}>
                  <span className={`vbadge vbadge-${item.violation_type}`}>
                    {item.violation_type}
                  </span>
                  <span className="mono" style={{ fontSize: "0.7rem", color: "var(--text-muted)" }}>
                    #{item.id}
                  </span>
                </div>
                <div style={{ fontSize: "0.82rem", fontWeight: 600 }}>
                  ID #{item.track_id} • {String(item.vehicle_type).toUpperCase()}
                </div>
                <div style={{ fontSize: "0.76rem", color: "var(--text-secondary)" }}>
                  {item.details}
                </div>
                <div
                  className="mono"
                  style={{
                    fontSize: "0.7rem",
                    color: "var(--text-muted)",
                    display: "flex",
                    justifyContent: "space-between",
                  }}
                >
                  <span>{item.timestamp}</span>
                  <span>Conf: {Math.round((item.confidence || 0) * 100)}%</span>
                </div>
              </div>
            </div>
          ))
        )}
      </div>

      {/* Watermarked Snapshot Inspection Modal */}
      {selectedSnapshot && (
        <div className="modal-backdrop" onClick={() => setSelectedSnapshot(null)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <div className="panel-header">
              <div className="panel-title">
                <span className={`vbadge vbadge-${selectedSnapshot.violation_type}`}>
                  {selectedSnapshot.violation_type}
                </span>
                <span>
                  Track #{selectedSnapshot.track_id} ({selectedSnapshot.vehicle_type})
                </span>
              </div>
              <button
                type="button"
                className="btn"
                onClick={() => setSelectedSnapshot(null)}
              >
                <X size={14} />
                Close
              </button>
            </div>
            <img
              src={selectedSnapshot.snapshot_url}
              alt="Forensic Watermarked Snapshot"
              className="modal-img"
            />
            <div
              className="mono"
              style={{
                marginTop: 10,
                fontSize: "0.78rem",
                color: "var(--text-secondary)",
                display: "flex",
                justifyContent: "space-between",
                flexWrap: "wrap",
                gap: 8,
              }}
            >
              <span>{selectedSnapshot.details}</span>
              <span>
                Signal: {selectedSnapshot.signal_state} | {selectedSnapshot.timestamp}
              </span>
            </div>
          </div>
        </div>
      )}
    </aside>
  );
}
