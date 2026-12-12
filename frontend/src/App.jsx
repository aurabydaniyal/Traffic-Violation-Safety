import React, { useCallback, useEffect, useState } from "react";
import { Shield } from "lucide-react";
import VideoCanvas from "./components/VideoCanvas.jsx";
import SourceControl from "./components/SourceControl.jsx";
import RulesPanel from "./components/RulesPanel.jsx";
import EvidenceConsole from "./components/EvidenceConsole.jsx";

export default function App() {
  const [status, setStatus] = useState(null);
  const [violationsData, setViolationsData] = useState({
    violations: [],
    summary: { total: 0, by_type: {} },
  });

  const fetchStatus = useCallback(async () => {
    try {
      const res = await fetch("/api/status");
      if (res.ok) {
        const data = await res.json();
        setStatus(data);
      }
    } catch {
      // Backend warming up
    }
  }, []);

  const fetchViolations = useCallback(async () => {
    try {
      const res = await fetch("/api/violations");
      if (res.ok) {
        const data = await res.json();
        setViolationsData(data);
      }
    } catch {
      // Backend warming up
    }
  }, []);

  useEffect(() => {
    fetchStatus();
    fetchViolations();
    const timer = setInterval(() => {
      fetchStatus();
      fetchViolations();
    }, 1000);
    return () => clearInterval(timer);
  }, [fetchStatus, fetchViolations]);

  const handleSaveConfig = async (partialConfig) => {
    try {
      const res = await fetch("/api/config", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(partialConfig),
      });
      if (res.ok) {
        await fetchStatus();
      }
    } catch {}
  };

  const handleStreamControl = async (action) => {
    try {
      const res = await fetch("/api/stream/control", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action }),
      });
      if (res.ok) {
        await fetchStatus();
      }
    } catch {}
  };

  const handleClearLogs = async () => {
    try {
      const res = await fetch("/api/violations", { method: "DELETE" });
      if (res.ok) {
        await fetchViolations();
        await fetchStatus();
      }
    } catch {}
  };

  const runtimeConfig = status?.runtime_config || {};
  const streamState = status?.status || "idle";

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand-group">
          <div className="brand-icon">
            <Shield size={20} />
          </div>
          <div>
            <div className="brand-title">Live Traffic &amp; Safety Violation Studio</div>
            <div className="brand-subtitle">
              YOLO26n + ByteTrack Edge Enforcement • Ephemeral Zero-DB Architecture
            </div>
          </div>
        </div>

        <div className="topbar-meta">
          <span className="status-pill">
            <span className={`dot ${streamState}`} />
            <span>Stream: {streamState.toUpperCase()}</span>
          </span>
          <span className="status-pill mono">
            Mode: {runtimeConfig?.signal_mode || "AUTO"}
          </span>
          <span className="status-pill mono">
            Limit: {runtimeConfig?.speed_limit_kmh ?? 60} km/h
          </span>
        </div>
      </header>

      <main className="workspace-grid">
        <div className="left-column">
          <VideoCanvas
            status={status}
            runtimeConfig={runtimeConfig}
            onSaveConfig={handleSaveConfig}
            onStreamControl={handleStreamControl}
          />
          <div className="dual-panels">
            <SourceControl
              runtimeConfig={runtimeConfig}
              onRefreshStatus={fetchStatus}
              onStopStream={() => handleStreamControl("stop")}
            />
            <RulesPanel
              runtimeConfig={runtimeConfig}
              signalInfo={status?.signal}
              onSaveConfig={handleSaveConfig}
            />
          </div>
        </div>

        <div className="right-column">
          <EvidenceConsole
            status={status}
            violationsData={violationsData}
            onClearLogs={handleClearLogs}
          />
        </div>
      </main>
    </div>
  );
}
