# TrafficVoilationMonitoring

## Traffic Violation Detection and E-Challan System

## Overview
This project is a web application that performs real-time object detection on video and image inputs to detect helmets and recognize license plate numbers on vehicles. The system automatically issues e-challans (fines) to violators by identifying traffic violations such as riding without a helmet. The following technologies and components have been used in the project: 

- **MERN Stack**: For building the web application. 
  - **MongoDB**: To store detected violations and user information.
  - **Express**: To handle backend APIs.
  - **React**: For the front-end user interface.
  - **Node.js**: Backend runtime environment.
- **YOLO (You Only Look Once)**: For object detection (helmets and license plates).
- **Twilio Messaging API**: To send e-challans to violators through SMS.

## How It Works
1. **Video Input**: An input video or image is uploaded to the web application.
2. **Object Detection**: YOLO is used to detect helmets and license plates from the video.
3. **Violation Identification**: If a violation (e.g., no helmet) is detected, the license plate number is extracted.
4. **E-Challan Generation**: The system stores the number plate of the violator.
5. **SMS Notification**: The violator receives an SMS with the fine details via Twilio.

## Detection model setup

The detector uses `best.pt` in the repository root first when it exists. Otherwise it
combines a helmet/no-helmet detector, a license-plate detector, and the checked-in
`yolov8n.pt` model for person/motorcycle context. Download the two specialized
weights on a network-enabled machine with PowerShell:

```powershell
.\setup_models.ps1
```

The script downloads the MIT-licensed [helmet/no-helmet YOLOv8 model](https://huggingface.co/iam-tsr/yolov8n-helmet-detection)
and [license-plate YOLOv8 model](https://huggingface.co/Koushim/yolov8-license-plate-detection)
into `weights/helmet.pt` and `weights/license_plate.pt`. The configured helmet
classes are `With Helmet` and `Without Helmet`; the plate class is `license_plate`.
You can set `HELMET_WEIGHTS` and `PLATE_WEIGHTS` to override those paths. Detection
accuracy depends on camera angle, resolution, lighting, and how closely the footage
matches each model's training data.

## End-to-end service flow

- Start Flask on ports 5002 and 5003, then start `backend/index.js` and the Vite app.
- Video requests to `POST /predict` return JSON with a processed H.264 video URL,
  per-plate violation details, persistence status, and notification status. The
  MP4 is served by Express under `/processed/`.
- Image requests go through `POST /detect-image` so image violations use the same
  MongoDB persistence and notification path as video violations.
- MongoDB uses `fine.fine`; duplicate plate text is stored once. Configure
  `MONGODB_URI` if MongoDB is not at localhost. SMS requires
  `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM_NUMBER`, and either a
  `CHALLAN_DEFAULT_PHONE` or a recipient supplied by the client. Without an SMS
  recipient or credentials, the API reports that notification was not sent.
