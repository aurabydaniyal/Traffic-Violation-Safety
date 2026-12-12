# Live Traffic & Safety Violation Studio

Real-time automated traffic monitoring and violation detection console powered by **Ultralytics YOLO26n + ByteTrack**, **FastAPI**, and **React 18**.

## Key Features

- **Zero-Persistence Video Processing:** Uploaded videos stream to OS temporary storage and are deleted automatically when stopped, switched, or completed—never saved permanently.
- **5 Concurrent Enforcement Modules:**
  - **Wrong-Way Driving (`WRONG_WAY`)** — Trajectory vector dot-product check against configured lane flow.
  - **Restricted Zone Intrusion (`RESTRICTED_ZONE`)** — Interactive 4-point polygon calibration (`cv2.pointPolygonTest`).
  - **Virtual Dual-Line Speed Trap (`OVERSPEEDING`)** — Sub-frame segment-intersection speed estimation (`km/h`).
  - **Hybrid Red-Light Enforcement (`RED_LIGHT_JUMP`)** — Vision HSV traffic-light detection (`AUTO`) + manual phase override (`FORCE_RED` / `FORCE_GREEN`) + stop-line tripwire.
  - **Forensic Evidence & Anti-Spam (`EvidenceStore`)** — Cooldown deduplication, cropped snapshots with metadata footer banners, and atomic JSON/CSV audit logs.
- **Multi-Source Ingestion:** Ephemeral video upload (`.mp4`, `.avi`, `.mov`, `.mkv`, `.webm`), live RTSP/HTTP IP dashcam, and Browser-to-Backend WebSocket webcam bridge (`/ws/webcam`).

## Tech Stack

- **Backend:** Python, FastAPI, Uvicorn, Ultralytics (`yolo26n.pt` + ByteTrack), OpenCV, NumPy
- **Frontend:** React 18, Vite 6, Lucide Icons

## Quick Start

### 1. Backend (`localhost:8000`)
```bash
cd backend
python -m venv .venv
# Windows: .\.venv\Scripts\Activate.ps1  |  Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
uvicorn app:app --host 0.0.0.0 --port 8000 --workers 1
```

### 2. Frontend (`localhost:3000`)
```bash
cd frontend
npm install
npm run dev -- --host
```

Open **http://localhost:3000** in your browser.
