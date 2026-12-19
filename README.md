# Intelligent Traffic Management System

A traffic management prototype for **density-based signal control, ambulance green corridors, and helmet and red-light enforcement**. The traffic dashboard simulates a multi-junction network on a map of downtown Atlanta. Each junction selects its normal green direction from local traffic demand. When an ambulance trip starts, signals along its route can give it temporary priority.

## What you can demonstrate

| Component | Input | What you see |
| --- | --- | --- |
| Adaptive signals | Camera or simulated demand on four approaches | A timed green phase for the selected approach |
| Ambulance green corridor | Selected hospital, driving route, simulated ambulance position and speed | Upcoming junctions clearing queues, holding green and returning to normal after passage |
| Vehicle detection and counting | Recorded traffic video and four regions marked on the first frame | An annotated video with current occupancy and cumulative entries |
| Helmet enforcement and penalties | Uploaded traffic images or video | Rider-to-plate matching, plate text and evidence; qualifying video detections generate e-challans for review |

## Run the connected demo

Use Python 3.11 with Flask, flask-cors, requests, NumPy, OpenCV, ultralytics, lap, torch and EasyOCR. Install FFmpeg and start local MongoDB. Run each command in a separate terminal from the repository root. Install Node dependencies with `npm install` in the three Node project directories on first use.

```powershell
python "Green Corridor/Vichaar2/backend/app.py"
python -m http.server 5500 --bind 127.0.0.1 --directory "Green Corridor/Vichaar2/frontend"
python TrafficVoilationMonitoring-main/forvideo.py
node TrafficVoilationMonitoring-main/backend/index.js
npm --prefix TrafficVoilationMonitoring-main/frontend run dev
npm --prefix TrafficVoilationMonitoring-main/dashboard run dev
```

Open the [corridor dashboard](http://127.0.0.1:5500/dashboard.html) and keep it running. Use **Upload J0 clip** for your own video or **Analyze Sample Clip** for the optional local file `TrafficVoilationMonitoring-main/input/traffic (1).mp4`. These buttons analyze the first 45 frames with a stride of three. For a continuous webcam feed, run the following from the root.

```powershell
python VD/camera_demand.py --video 0 --junction-id 0 --continuous
```

Use a stream URL or video path in place of the webcam index. Calibrate with `--rois polygons.json`. Supply a JSON object keyed by N, S, E and W, each containing a polygon of normalized [x, y] pairs. The example polygons in `VD/camera_demand.py` assume an overhead view. Check the orientation and exclude outbound lanes before relying on counts.

## Live policies and benchmark

For PPO inference use an interpreter with `stable-baselines3` installed. If the backend virtual environment is available on Windows, launch the corridor backend with the following command in place of the first command above.

```powershell
& ".\Green Corridor\Vichaar2\backend\venv\Scripts\python.exe" "Green Corridor/Vichaar2/backend/app.py"
```

Select **Fixed-Time** (15 seconds per axis), **Fair Density**, **PPO v2** or **PPO v3**. The controller label identifies a Fair Density fallback if a model cannot load. PPO v3 operates on consecutive groups of four junctions. Queue counts approximate total vehicle counts because the dashboard has no separate moving vehicle input.

**Run 4-Junction Benchmark** compares seven runs under identical generated demand for 180 simulated seconds with seed 42. Wait is the elapsed red wait per approach. Positive savings mean faster arrival than fixed timing. Short runs may end before arrival. The CLI accepts `python "Green Corridor/Vichaar2/backend/benchmark_policies.py" --steps 180 --seed 42`.

Run `node test_dashboard.cjs` from the repository root to exercise the dashboard logic with Flask and simulated map and clock APIs. Set `CORRIDOR_PYTHON` to the absolute path of the backend interpreter and `REQUIRE_PPO=1` to require both models.

## Local authentication and verification

Set environment variables in the process that starts each service. The servers do not automatically load the root `.env.example`. Use distinct credentials and signing secrets. Set `DISPATCH_AUTH_REQUIRED=1` and `REQUIRE_API_AUTH=true` to exercise authenticated operation locally. Production mode requires configured passwords and enables both gates on their respective servers. Use HTTPS for production cookies. Driver revocation and controller state are in memory and assume a single Flask process.

Use the same hostname across the admin and upload frontends and Express so the browser sends the admin session. API clients can also supply the operator key in `X-API-Key` on operator routes. Keep the key out of frontend bundles.

Run `node TrafficVoilationMonitoring-main/backend/security.test.cjs` with local MongoDB running. It uses a disposable database and evidence directory, disables SMS, and checks sessions, operator access, signed links and evidence integrity. Image verification reports `integrity_ok: null` when no reference hash exists for legacy or absent images.

Clearance uses simulated time supplied by the dashboard. Use one dashboard to drive the controller. The benchmark and normal-trip comparison include clearance time. Linear route fallback is for simulation only.

## Density-based signal control

The YOLOv8 and ByteTrack service estimates occupancy from vehicle bottom centers. Wait time is the longest continuous nearly stationary track on each approach, using a movement tolerance of 1% of frame height. The service posts `junction_id`, `queues` and `waits` to `POST /get-corridor-signals`. The compatibility endpoint `/camera-demand` accepts the same measurements.

A camera update stores observations. The next dashboard tick applies them alongside route data, so the camera cannot advance the clock twice or override ambulance priority. The controller ranks approaches by queue and wait and limits starvation. Uncovered approaches use simulated demand. Pausing a feed or going 120 seconds without an update restores simulation.

## Signal-aware enforcement

Select the junction and approach in [Violation Upload](http://localhost:5173). Use single-approach footage and set the horizontal stop line and travel direction. Auto checks `/signal-state/J0?approach=N` for the selected location about once per second during processing. Missing signals or signals older than five seconds disable crossing detection. Manual RED and GREEN apply to the whole clip.

A track must cross in the selected direction on consecutive analyzed frames under red. Unreadable plates remain in the video results. Identified red-light candidates go to admin review without a fine or SMS. Verify the signal at capture time before approval. Live polling cannot reconstruct historical phases.

The corridor dashboard polls `/integration/overview` every four seconds. Express shares the statistics logic from the protected `/api/stats` endpoint through `/api/public-summary` with masked recent plates. Use the admin dashboard for full evidence. Run `python -m unittest -v test_traffic_integration` for regression checks.

## Ambulance green corridor

Select a starting position and a hospital on the map, then choose **Activate Emergency Mode**. OSRM returns the driving route. As the simulated ambulance moves, the controller checks which junctions lie within 40 m of the remaining route. For each eligible junction, it estimates arrival time from **remaining road distance ÷ desired speed**. It also checks the direct distance between the ambulance and the junction.

| Junction condition | Signal decision |
| --- | --- |
| Outside the remaining corridor, or arrival more than 30 s away | Use the normal local policy. |
| Arrival more than 14 s and at most 30 s away | Keep the local phase. Mark it as aligned if it already serves the ambulance approach. |
| Arrival within 14 s and direct distance greater than 50 m | Give the route direction green to clear the queue ahead of the ambulance. |
| Arrival within 14 s and direct distance at most 50 m | Hold green along the ambulance approach. |
| Ambulance passes the junction by more than 12 m or leaves the active list | Serve the next waiting ambulance or resume local control. |

The dashboard simulates two trips under the selected policy, starting from the same signal state with shared arrivals and independent queues. Within 75 m the ambulance slows for congestion or red and stops 24 m before a red junction. **Saved** shows normal time minus corridor time after both arrive. Speed controls playback. Camera observations apply to both runs.

Select **Two-ambulance demo at J0** before starting to use synthetic perpendicular routes without OSRM. The first reservation goes to the earliest ETA. Later requests wait in order until the owner clears. The API expects a complete active vehicle list with stable IDs and routes on each tick. Use a single driving dashboard per backend because the junction clocks and reservations are shared.

## Vehicle detection and counting

The counting notebook uses **RF-DETR 2xLarge** to detect cars, motorcycles, buses and trucks. **ByteTrack** assigns an identifier to each tracked vehicle across frames. Mark four polygons on the first frame and run the notebook on a recorded clip:

- **Regions 1 and 2 — how many vehicles are here now?** Each frame counts tracked vehicles whose bounding-box bottom centre lies inside the region. A vehicle leaves the count when it leaves the region.
- **Regions 3 and 4 — how many tracked vehicles have entered?** The notebook checks five points on each bounding box. At least one point must lie inside the same region for three consecutive frames. Each track identifier contributes once per entry region during the run.

For example, on the documented 540-frame clip, the final frame showed **4 and 1** vehicles in the occupancy regions. Across the entire clip, the entry regions recorded **18 and 0** confirmed entries. These are different measurements: the 18 entries do not represent an 18-vehicle queue.

## Helmet violations and e-challans

1. **Upload footage.** The image and video services detect people, two-wheelers, helmet status and registration plates using YOLOv8 models.
2. **Match the rider to a plate.** The processor associates a helmetless detection with its rider and two-wheeler region, then looks for that vehicle’s plate inside or just below the region.
3. **Read and retain evidence.** The processor crops the plate from the full-resolution source, enlarges and enhances it, reads the registration with EasyOCR, and consolidates repeated readings across frames.
4. **Create the e-challan.** For qualifying helmet detections, the application saves a MongoDB record with a penalty reference, timestamp, registration reading, plate crop, annotated frame and video reference. SMS notification is optional.
5. **Review and track the record.** An administrator can inspect the evidence, correct the plate text, approve or reject the e-challan, mark a fine as paid and export filtered records to CSV. Payment status is entered by an administrator.

## Where to start

The paths below are relative to each component’s own project directory.

| Component | Entry points | Technologies |
| --- | --- | --- |
| Signal and corridor demo | `frontend/login.html`, `frontend/dashboard.html`, `backend/app.py` | JavaScript, Leaflet, OpenStreetMap, OSRM, Flask, Stable-Baselines3, PyTorch |
| Vehicle counting | `CV_basics (1).ipynb` | Python notebook, RF-DETR, ByteTrack, OpenCV, Supervision |
| Enforcement processing | `detector.py`, `forvideo.py`, `forimage.py` | Flask, YOLOv8, OpenCV, EasyOCR, FFmpeg |
| E-challan application | `frontend/`, `dashboard/`, `backend/index.js` | React, Vite, Node.js, Express, MongoDB |

**Corridor API.** The dashboard requests the driving route with `POST /get-route` and submits junction states to `POST /get-corridor-signals`.

**Local enforcement demo.** With its services running, open the [upload interface](http://localhost:5173) to process a clip, then the [admin dashboard](http://localhost:5174) to review the resulting records. The Express API uses port `3000`, the video processor uses `5002`, the image processor uses `5003`, and local MongoDB uses `27017`.

## Next steps

- Validate camera regions and wait estimates against field observations.
- Extend the four-junction benchmark with per-vehicle delay on opposing approaches and multiple demand scenarios.
- Evaluate vehicle counts against manually counted footage and verify complete rider-to-plate matches against labelled examples.

## Author and license

**Ayush Kale** · [GitHub](https://github.com/Imposter069) · [LinkedIn](https://www.linkedin.com/in/ayush-kale-905882335/) · [Email](mailto:kaleayush2006@gmail.com)

Licensed under the [Apache License 2.0](LICENSE).
