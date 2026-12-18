# Intelligent Traffic Management System

A traffic management prototype for **density-based signal control, ambulance green corridors, and helmet-violation e-challans**. The traffic dashboard simulates a multi-junction network on a map of downtown Atlanta. Each junction selects its normal green direction from local traffic demand. When an ambulance trip starts, signals along its route can give it temporary priority.

## What you can demonstrate

| Component | Input | What you see |
| --- | --- | --- |
| Adaptive signals | Simulated queues and waiting conditions on four approaches | A north–south or east–west green phase for each junction |
| Ambulance green corridor | Selected hospital, driving route, simulated ambulance position and speed | Upcoming junctions clearing queues, holding green and returning to normal after passage |
| Vehicle detection and counting | Recorded traffic video and four regions marked on the first frame | An annotated video with current occupancy and cumulative entries |
| Helmet enforcement and penalties | Uploaded traffic images or video | Rider-to-plate matching, plate text and evidence; qualifying video detections generate e-challans for review |

**Current integration:** The controller uses simulated queues. The counting notebook processes recorded footage separately. For roadside deployment, the intended input is camera-derived demand calibrated for each approach. The helmet-enforcement application has its own upload interface and administrator dashboard.

## Density-based signal control

The demo represents vehicle density using the number of vehicles queued on each approach. In standby mode, the dashboard sends the state of each junction to the Flask backend approximately every 1.6 seconds. The active policy, `ppo_v2.zip`, was trained using Proximal Policy Optimization (PPO) in SUMO. The browser demo generates the queues used during playback.

The policy evaluates each junction independently using ten inputs: four queue counts, four waiting indicators, the current green direction and the time spent in that phase. It selects north–south or east–west green. Selecting the current direction again keeps it green for another update.

## Ambulance green corridor

Select a starting position and a hospital on the map, then choose **Activate Emergency Mode**. OSRM returns the driving route. As the simulated ambulance moves, the controller checks which junctions lie within 40 m of the remaining route. For each eligible junction, it estimates arrival time from **remaining road distance ÷ ambulance speed**. It also checks the direct distance between the ambulance and the junction.

| Junction condition | Signal decision |
| --- | --- |
| Outside the remaining corridor, or arrival more than 30 s away | Use the normal local policy. |
| Arrival more than 14 s and at most 30 s away | Keep the local phase. Mark it as aligned if it already serves the ambulance approach. |
| Arrival within 14 s and direct distance greater than 50 m | Give the route direction green to clear the queue ahead of the ambulance. |
| Arrival within 14 s and direct distance at most 50 m | Hold green along the ambulance approach. |
| Passed junction leaves the remaining corridor | Release priority and resume local control. |

The dashboard displays the current mode, ETA and upcoming junctions. Its **Time Saved** indicator is an estimate based on 2.5 seconds per vehicle cleared during an override or hold. Measuring trip-time savings requires a comparison in which signals and queues affect ambulance movement.

## Vehicle detection and counting

The counting notebook uses **RF-DETR 2xLarge** to detect cars, motorcycles, buses and trucks. **ByteTrack** assigns an identifier to each tracked vehicle across frames. Mark four polygons on the first frame and run the notebook on a recorded clip:

- **Regions 1 and 2 — how many vehicles are here now?** Each frame counts tracked vehicles whose bounding-box bottom centre lies inside the region. A vehicle leaves the count when it leaves the region.
- **Regions 3 and 4 — how many tracked vehicles have entered?** The notebook checks five points on each bounding box. At least one point must lie inside the same region for three consecutive frames. Each track identifier contributes once per entry region during the run.

For example, on the documented 540-frame clip, the final frame showed **4 and 1** vehicles in the occupancy regions. Across the entire clip, the entry regions recorded **18 and 0** confirmed entries. These are different measurements: the 18 entries do not represent an 18-vehicle queue.

## Helmet violations and e-challans

1. **Upload footage.** The image and video services detect people, two-wheelers, helmet status and registration plates using YOLOv8 models.
2. **Match the rider to a plate.** The processor associates a helmetless detection with its rider and two-wheeler region, then looks for that vehicle’s plate inside or just below the region.
3. **Read and retain evidence.** The processor crops the plate from the full-resolution source, enlarges and enhances it, reads the registration with EasyOCR, and consolidates repeated readings across frames.
4. **Create the e-challan.** For qualifying video detections, the application saves a MongoDB record with a penalty reference, timestamp, registration reading, plate crop, annotated frame and video reference. SMS notification is optional.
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

- Calibrate camera regions for each approach, estimate queue and waiting values from tracked vehicles, and connect those measurements to the signal controller.
- Compare fixed-time signals, local PPO, and PPO with ambulance priority under the same traffic arrivals and ambulance route. Measure ambulance trip time alongside delay on opposing approaches.
- Evaluate vehicle counts against manually counted footage and verify complete rider-to-plate matches against labelled examples.

## Author and license

**Ayush Kale** · [GitHub](https://github.com/Imposter069) · [LinkedIn](https://www.linkedin.com/in/ayush-kale-905882335/) · [Email](mailto:kaleayush2006@gmail.com)

Licensed under the [Apache License 2.0](LICENSE).
