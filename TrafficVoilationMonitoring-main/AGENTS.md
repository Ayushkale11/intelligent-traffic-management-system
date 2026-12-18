# AGENTS.md

Guidance for coding agents working in `TrafficVoilationMonitoring`.

## Architecture & Services

This project is a multi-service web application for traffic/helmet violation detection, license plate OCR, and e-challan generation:

| Service | Entrypoint | Port | Purpose |
| --- | --- | --- | --- |
| Frontend (React + Vite + Tailwind + Recoil) | [frontend/src/App.jsx](frontend/src/App.jsx) | `5173` | Video upload (`/`), video results (`/detect`), image upload (`/numberplate`), image results & e-challan (`/image`) |
| Admin Dashboard (React + Vite) | [dashboard/src/main.jsx](dashboard/src/main.jsx) | `5174` | Admin portal (`admin@example.com` / `admin123`) proxying `/api/*` to `:3000` for reviewing/approving/marking-paid all vehicle e-challans |
| Backend API (Express + Mongoose + Multer + Twilio) | [backend/index.js](backend/index.js) | `3000` | Proxies `/predict` to `:5002/process_video`, auto-persists violations to MongoDB, proxies `GET /video/:videoId`, serves `/challans`, `/addNumberPlate`, `/addBatchChallans`, and `/api/*` dashboard endpoints |
| Video Detection API (Flask) | [forvideo.py](forvideo.py) | `5002` | `POST /process_video`, `GET /video/<video_id>`, `GET /health` |
| Image Detection API (Flask) | [forimage.py](forimage.py) | `5003` | `POST /detect`, `GET /health` |
| Shared ML Detector | [detector.py](detector.py) | — | Caches YOLO models (`best.pt` or `yolov8n.pt` + `models/helmet.pt` + `models/license_plate.pt`) & EasyOCR reader, runs spatial violation matching & OCR, transcodes MP4 via `ffmpeg` |
| Database (MongoDB) | [backend/db.js](backend/db.js) | `27017` | Connects to `mongodb://localhost:27017/fine` using collection `fine` |
| Legacy Desktop Script | [final.py](final.py) | — | Standalone Tkinter + YOLOv3/Keras script (expects missing local weights/media and CUDA OpenCV) |

## Commands (Windows PowerShell 5.1)

This environment uses Windows PowerShell 5.1 (use `;`, not `&&`).

### Install dependencies
```powershell
cd backend; npm install
cd ..\frontend; npm install
pip install flask flask-cors opencv-python cvzone torch easyocr ultralytics
```

### Run all services (5 separate PowerShell windows)
```powershell
Start-Process powershell -ArgumentList '-NoExit', '-Command', 'cd E:\TrafficVoilationMonitoring-main\backend; node index.js'
Start-Process powershell -ArgumentList '-NoExit', '-Command', 'cd E:\TrafficVoilationMonitoring-main\frontend; npm run dev'
Start-Process powershell -ArgumentList '-NoExit', '-Command', 'cd E:\TrafficVoilationMonitoring-main\dashboard; npm run dev'
Start-Process powershell -ArgumentList '-NoExit', '-Command', 'cd E:\TrafficVoilationMonitoring-main; python forvideo.py'
Start-Process powershell -ArgumentList '-NoExit', '-Command', 'cd E:\TrafficVoilationMonitoring-main; python forimage.py'
```

### Build & health checks
```powershell
cd frontend; npm run build
Invoke-RestMethod http://localhost:3000/health
Invoke-RestMethod http://127.0.0.1:5002/health
Invoke-RestMethod http://127.0.0.1:5003/health
```

## Key Files & Behavior

- **[detector.py](detector.py)**:
  - Prefers `best.pt` in the repo root (custom classes: `["with helmet", "without helmet", "rider", "number plate"]`) and falls back to the multi-model pipeline (`yolov8n.pt` + `models/helmet.pt` + `models/license_plate.pt`) when `best.pt` is absent.
  - Loads YOLO models and the EasyOCR reader once at startup/first use (not per request).
  - Spatially associates `without helmet` detections with overlapping rider/two-wheeler and license plate boxes, upscales/enhances plate crops from source resolution for EasyOCR, and deduplicates plates across frames.
  - Resizes large/4K videos (`max_width=1280`, `frame_stride=2`) and re-encodes via `ffmpeg` (`libx264`, `yuv420p`, `+faststart`) so `<video>` tags in browsers can play the output MP4.
- **[backend/index.js](backend/index.js)**:
  - Auto-creates `backend/uploads/` and deletes uploaded videos after forwarding to `/process_video`.
  - `/predict` automatically stores unique extracted `Without Helmet` violator plates in MongoDB (`fine.fine`) and returns `{ videoUrl, violations, observedPlates }`.
  - `/addNumberPlate` checks duplicates by `numberplate` in MongoDB (`fine.fine`) and sends SMS via Twilio (`TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM_NUMBER` env vars override defaults).
- **Frontend state ([frontend/src/atoms/processedVideo.jsx](frontend/src/atoms/processedVideo.jsx))**:
  - `fileState` and `imageState` hold the `File` objects across route navigation (`/` -> `/detect`, `/numberplate` -> `/image`).
  - Do not include `selectedVideo` / `selectedImage` in the mount-only `setFile(null)` `useEffect` in [main.jsx](frontend/src/pages/main.jsx) or [forNumberPlate.jsx](frontend/src/pages/forNumberPlate.jsx), or selecting a file will immediately reset the Recoil state to `null`.
  - Keep static public asset paths rooted at `/images/...` (e.g., `/images/logo.png`).
