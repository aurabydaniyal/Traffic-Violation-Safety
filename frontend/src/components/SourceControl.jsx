import React, { useEffect, useRef, useState } from "react";
import { Camera, Film, Radio, Upload } from "lucide-react";

export default function SourceControl({ runtimeConfig, onRefreshStatus, onStopStream }) {
  const [tab, setTab] = useState("upload");
  const [loopVideo, setLoopVideo] = useState(true);
  const [dragOver, setDragOver] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [uploadPct, setUploadPct] = useState(0);

  const [rtspUrl, setRtspUrl] = useState("rtsp://");
  const [hostCamIdx, setHostCamIdx] = useState("0");
  const [connecting, setConnecting] = useState(false);

  const [browserCamActive, setBrowserCamActive] = useState(false);
  const [errorMsg, setErrorMsg] = useState("");

  const fileInputRef = useRef(null);
  const hiddenVideoRef = useRef(null);
  const canvasRef = useRef(null);
  const wsRef = useRef(null);
  const mediaStreamRef = useRef(null);
  const timerRef = useRef(null);

  const stopBrowserCam = (notifyBackend = true) => {
    if (timerRef.current) {
      clearInterval(timerRef.current);
      timerRef.current = null;
    }
    if (wsRef.current) {
      try {
        wsRef.current.close();
      } catch {}
      wsRef.current = null;
    }
    if (mediaStreamRef.current) {
      mediaStreamRef.current.getTracks().forEach((track) => track.stop());
      mediaStreamRef.current = null;
    }
    setBrowserCamActive(false);
    if (notifyBackend && runtimeConfig?.source_type === "browser_cam") {
      onStopStream();
    }
  };

  useEffect(() => {
    return () => stopBrowserCam(false);
  }, []);

  useEffect(() => {
    if (runtimeConfig?.source_type !== "browser_cam" && browserCamActive) {
      stopBrowserCam(false);
    }
  }, [runtimeConfig?.source_type]);

  const handleFileUpload = (file) => {
    if (!file) return;
    stopBrowserCam(false);
    setErrorMsg("");
    setUploading(true);
    setUploadPct(0);

    const formData = new FormData();
    formData.append("file", file);
    formData.append("loop_video", String(loopVideo));

    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/source/upload", true);
    xhr.upload.onprogress = (ev) => {
      if (ev.lengthComputable) {
        setUploadPct(Math.round((ev.loaded / ev.total) * 100));
      }
    };
    xhr.onload = () => {
      setUploading(false);
      if (xhr.status >= 200 && xhr.status < 300) {
        setUploadPct(100);
        onRefreshStatus();
      } else {
        try {
          const parsed = JSON.parse(xhr.responseText);
          setErrorMsg(parsed.detail || "Upload failed.");
        } catch {
          setErrorMsg("Upload failed.");
        }
      }
    };
    xhr.onerror = () => {
      setUploading(false);
      setErrorMsg("Network error during video upload.");
    };
    xhr.send(formData);
  };

  const handleConnect = async (sourceType, sourceVal) => {
    stopBrowserCam(false);
    setErrorMsg("");
    setConnecting(true);
    try {
      const res = await fetch("/api/source/connect", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ source_type: sourceType, source: sourceVal }),
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || "Failed to connect source.");
      }
      onRefreshStatus();
    } catch (err) {
      setErrorMsg(err.message);
    } finally {
      setConnecting(false);
    }
  };

  const startBrowserCam = async () => {
    setErrorMsg("");
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { width: 960, height: 540 },
        audio: false,
      });
      mediaStreamRef.current = stream;

      const videoEl = hiddenVideoRef.current;
      videoEl.srcObject = stream;
      await videoEl.play();

      const wsProto = window.location.protocol === "https:" ? "wss:" : "ws:";
      const wsUrl = `${wsProto}//${window.location.host}/ws/webcam`;
      const ws = new WebSocket(wsUrl);
      ws.binaryType = "arraybuffer";
      wsRef.current = ws;

      ws.onopen = () => {
        setBrowserCamActive(true);
        const canvas = canvasRef.current;
        const ctx = canvas.getContext("2d");

        timerRef.current = setInterval(() => {
          if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return;
          if (wsRef.current.bufferedAmount > 256 * 1024) return;
          ctx.drawImage(videoEl, 0, 0, 960, 540);
          canvas.toBlob(
            async (blob) => {
              if (blob && wsRef.current?.readyState === WebSocket.OPEN) {
                wsRef.current.send(await blob.arrayBuffer());
              }
            },
            "image/jpeg",
            0.75
          );
        }, 62); // ~16 FPS
        onRefreshStatus();
      };

      ws.onerror = () => {
        setErrorMsg("WebSocket error while streaming browser camera.");
        stopBrowserCam(false);
      };

      ws.onclose = () => {
        setBrowserCamActive(false);
      };
    } catch (err) {
      setErrorMsg(err.message || "Unable to access browser webcam.");
      stopBrowserCam(false);
    }
  };

  return (
    <section className="panel">
      <div className="panel-header">
        <div className="panel-title">
          <Film size={18} />
          <span>Video &amp; Camera Ingestion</span>
        </div>
      </div>

      <div className="tabs">
        <button
          type="button"
          className={`tab-btn ${tab === "upload" ? "active" : ""}`}
          onClick={() => setTab("upload")}
        >
          <Upload size={14} />
          Ephemeral Video
        </button>
        <button
          type="button"
          className={`tab-btn ${tab === "dashcam" ? "active" : ""}`}
          onClick={() => setTab("dashcam")}
        >
          <Radio size={14} />
          RTSP / IP Cam
        </button>
        <button
          type="button"
          className={`tab-btn ${tab === "webcam" ? "active" : ""}`}
          onClick={() => setTab("webcam")}
        >
          <Camera size={14} />
          Webcam Bridge
        </button>
      </div>

      {tab === "upload" && (
        <div>
          <div
            className={`dropzone ${dragOver ? "dragover" : ""}`}
            onClick={() => fileInputRef.current?.click()}
            onDragOver={(e) => {
              e.preventDefault();
              setDragOver(true);
            }}
            onDragLeave={() => setDragOver(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragOver(false);
              const file = e.dataTransfer.files?.[0];
              if (file) handleFileUpload(file);
            }}
          >
            <Upload size={22} style={{ color: "var(--accent-cyan)", marginBottom: 6 }} />
            <div style={{ fontSize: "0.84rem", fontWeight: 600 }}>
              {uploading ? `Streaming to /tmp (${uploadPct}%)...` : "Drop traffic video or click to browse"}
            </div>
            <div style={{ fontSize: "0.73rem", color: "var(--text-secondary)", marginTop: 4 }}>
              Supports .mp4, .avi, .mov, .mkv, .webm (auto-deleted on stop/switch)
            </div>
            <input
              ref={fileInputRef}
              type="file"
              accept=".mp4,.avi,.mov,.mkv,.webm"
              style={{ display: "none" }}
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) handleFileUpload(f);
                e.target.value = "";
              }}
            />
          </div>

          {uploading && (
            <div className="progress-track">
              <div className="progress-fill" style={{ width: `${uploadPct}%` }} />
            </div>
          )}

          <label className="toggle-row" style={{ marginTop: 10, cursor: "pointer" }}>
            <span>Loop Uploaded Video (Continuous Rule Testing)</span>
            <input
              type="checkbox"
              checked={loopVideo}
              onChange={(e) => setLoopVideo(e.target.checked)}
            />
          </label>
        </div>
      )}

      {tab === "dashcam" && (
        <div>
          <div className="field-group">
            <label className="field-label">RTSP or HTTP Stream URL</label>
            <input
              type="text"
              className="input mono"
              value={rtspUrl}
              onChange={(e) => setRtspUrl(e.target.value)}
              placeholder="rtsp://username:password@192.168.1.50:554/stream1"
            />
          </div>
          <button
            type="button"
            className="btn btn-primary"
            style={{ width: "100%" }}
            disabled={connecting || !rtspUrl.trim()}
            onClick={() => handleConnect("dashcam", rtspUrl.trim())}
          >
            <Radio size={14} />
            {connecting ? "Connecting..." : "Connect Live Dashcam"}
          </button>
        </div>
      )}

      {tab === "webcam" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          {!browserCamActive ? (
            <button type="button" className="btn btn-primary" onClick={startBrowserCam}>
              <Camera size={14} />
              Use Laptop / Browser Webcam (WS Bridge)
            </button>
          ) : (
            <button type="button" className="btn btn-danger" onClick={() => stopBrowserCam(true)}>
              <Camera size={14} />
              Stop Browser Webcam
            </button>
          )}
          <div style={{ fontSize: "0.73rem", color: "var(--text-secondary)" }}>
            Streams live camera frames over WebSocket directly into RAM for real-time AI inference.
          </div>

          <div
            style={{
              borderTop: "1px solid var(--border-subtle)",
              paddingTop: 10,
              display: "flex",
              alignItems: "center",
              gap: 8,
            }}
          >
            <input
              type="text"
              className="input mono"
              style={{ width: 90 }}
              value={hostCamIdx}
              onChange={(e) => setHostCamIdx(e.target.value)}
              aria-label="Host Camera Device Index"
            />
            <button
              type="button"
              className="btn"
              style={{ flex: 1 }}
              disabled={connecting}
              onClick={() => handleConnect("webcam", hostCamIdx.trim())}
            >
              Connect Host Device Index
            </button>
          </div>
        </div>
      )}

      {errorMsg && <div className="error-text">{errorMsg}</div>}

      {/* Hidden elements for Browser Webcam WebSocket capture */}
      <video ref={hiddenVideoRef} playsInline muted style={{ display: "none" }} />
      <canvas ref={canvasRef} width={960} height={540} style={{ display: "none" }} />
    </section>
  );
}
