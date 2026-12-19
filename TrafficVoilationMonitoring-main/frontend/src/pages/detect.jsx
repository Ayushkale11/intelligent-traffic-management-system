import { useRecoilState, useRecoilValue } from "recoil";
import {
  approachState,
  fileState,
  junctionIdState,
  processedVideoState,
  recipientPhoneState,
  signalModeState,
  stopLineState,
} from "../atoms/processedVideo";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import axios from "axios";

export function Detect() {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const file = useRecoilValue(fileState);
  const junctionId = useRecoilValue(junctionIdState);
  const signalMode = useRecoilValue(signalModeState);
  const line = useRecoilValue(stopLineState);
  const approach = useRecoilValue(approachState);
  const recipientPhone = useRecoilValue(recipientPhoneState);
  const [processedData, setProcessedData] = useRecoilState(processedVideoState);
  const [manualStatuses, setManualStatuses] = useState({});
  const [batchMessage, setBatchMessage] = useState("");

  useEffect(() => {
    if (!file) {
      setError("No video selected. Please upload a video first.");
      return;
    }

    const detectTrafficViolation = async () => {
      try {
        setLoading(true);
        setError("");
        setProcessedData(null);

        const formData = new FormData();
        formData.append("video", file);
        formData.append("junction_id", junctionId || "J0");
        formData.append("signal_state", signalMode || "AUTO");
        formData.append("approach", approach || "N");
        formData.append("direction", line.direction);
        formData.append("stop_line_ratio", String(line.percent / 100));
        if (recipientPhone) {
          formData.append("phonenumber", recipientPhone);
        }

        const response = await axios.post("http://localhost:3000/predict", formData, {
          headers: {
            "Content-Type": "multipart/form-data",
          },
          withCredentials: true,
          timeout: 0,
        });

        setProcessedData(response.data);
      } catch (err) {
        console.error("Error sending video to backend:", err);
        setError(err.response?.data?.error || err.message || "Video processing failed.");
      } finally {
        setLoading(false);
      }
    };

    detectTrafficViolation();
  }, [file, junctionId, signalMode, approach, line, recipientPhone, setProcessedData]);

  const issueManualChallan = async (plateObj) => {
    const plateText = plateObj.plate_text;
    try {
      const res = await axios.post("http://localhost:3000/addNumberPlate", {
        numberplate: plateText,
        violationType: "Observed Traffic Plate",
        timestamp: plateObj.timestamp || "",
        frame: plateObj.frame ?? null,
        confidence: plateObj.confidence ?? null,
        plateImage: plateObj.plate_image || "",
        evidenceImage: plateObj.evidence_image || "",
        videoId: processedData?.videoId || "",
        source: "video-manual",
      }, { withCredentials: true });
      setManualStatuses((prev) => ({ ...prev, [plateText]: res.data.msg }));
    } catch (err) {
      setManualStatuses((prev) => ({
        ...prev,
        [plateText]: err.response?.data?.msg || err.message,
      }));
    }
  };

  const storeAllObservedPlates = async () => {
    const plates = processedData?.observedPlates || [];
    if (!plates.length) return;
    try {
      const res = await axios.post("http://localhost:3000/addBatchChallans", {
        plates,
        videoId: processedData?.videoId || "",
      }, { withCredentials: true });
      setBatchMessage(res.data.msg);
      const next = {};
      (res.data.results || []).forEach((item) => {
        next[item.plate] = item.msg;
      });
      setManualStatuses((prev) => ({ ...prev, ...next }));
    } catch (err) {
      setBatchMessage(err.response?.data?.msg || err.message);
    }
  };

  if (loading) {
    return (
      <div className="min-h-screen min-w-screen flex flex-col justify-center items-center gap-4">
        <div role="status">
          <svg
            aria-hidden="true"
            className="inline w-20 h-20 text-gray-200 animate-spin dark:text-gray-600 fill-red-600"
            viewBox="0 0 100 101"
            fill="none"
            xmlns="http://www.w3.org/2000/svg"
          >
            <path
              d="M100 50.5908C100 78.2051 77.6142 100.591 50 100.591C22.3858 100.591 0 78.2051 0 50.5908C0 22.9766 22.3858 0.59082 50 0.59082C77.6142 0.59082 100 22.9766 100 50.5908ZM9.08144 50.5908C9.08144 73.1895 27.4013 91.5094 50 91.5094C72.5987 91.5094 90.9186 73.1895 90.9186 50.5908C90.9186 27.9921 72.5987 9.67226 50 9.67226C27.4013 9.67226 9.08144 27.9921 9.08144 50.5908Z"
              fill="currentColor"
            />
            <path
              d="M93.9676 39.0409C96.393 38.4038 97.8624 35.9116 97.0079 33.5539C95.2932 28.8227 92.871 24.3692 89.8167 20.348C85.8452 15.1192 80.8826 10.7238 75.2124 7.41289C69.5422 4.10194 63.2754 1.94025 56.7698 1.05124C51.7666 0.367541 46.6976 0.446843 41.7345 1.27873C39.2613 1.69328 37.813 4.19778 38.4501 6.62326C39.0873 9.04874 41.5694 10.4717 44.0505 10.1071C47.8511 9.54855 51.7191 9.52689 55.5402 10.0491C60.8642 10.7766 65.9928 12.5457 70.6331 15.2552C75.2735 17.9648 79.3347 21.5619 82.5849 25.841C84.9175 28.9121 86.7997 32.2913 88.1811 35.8758C89.083 38.2158 91.5421 39.6781 93.9676 39.0409Z"
              fill="currentFill"
            />
          </svg>
          <span className="sr-only">Loading...</span>
        </div>
        <p className="text-gray-700 font-medium">
          Running YOLO helmet/plate detection & OCR... Large videos may take ~30–90 seconds.
        </p>
      </div>
    );
  }

  const violations = processedData?.violations || [];
  const observedPlates = processedData?.observedPlates || [];

  return (
    <div className="min-h-screen bg-slate-50">
      <header className="px-6 bg-slate-100 shadow flex justify-between items-center">
        <img src="/images/logo.png" alt="Logo" className="h-20 w-20" />
        <p className="text-red-600 text-2xl font-semibold font-sans">Traffic Violation Results</p>
        <div className="flex gap-2">
          <Link to="/" className="bg-red-500 text-white px-4 py-2 rounded-md text-sm hover:bg-red-600">
            Upload Video
          </Link>
          <Link to="/numberplate" className="bg-slate-700 text-white px-4 py-2 rounded-md text-sm hover:bg-slate-800">
            Image Detection
          </Link>
          <a
            href="http://localhost:5174/"
            target="_blank"
            rel="noreferrer"
            className="bg-emerald-700 text-white px-4 py-2 rounded-md text-sm hover:bg-emerald-800"
          >
            Admin Dashboard
          </a>
        </div>
      </header>

      <main className="max-w-6xl mx-auto p-6 flex flex-col gap-6">
        {error && (
          <div className="bg-red-50 border border-red-300 text-red-700 px-4 py-3 rounded text-center">
            {error}
          </div>
        )}

        {processedData?.videoUrl && (
          <div className="bg-white rounded-lg shadow p-4 flex flex-col items-center gap-3">
            <video
              controls
              autoPlay
              src={processedData.videoUrl}
              className="w-full max-h-[65vh] rounded-lg bg-black"
            />
            <div className="w-full flex flex-wrap justify-between items-center text-sm text-gray-600 gap-2">
              <span>
                Frames: <strong>{processedData.framesProcessed}</strong> | Duration:{" "}
                <strong>{processedData.durationSeconds}s</strong> | Mode: <strong>{processedData.mode}</strong> |{" "}
                Final signal: <strong>{processedData.junctionId || "J0"} ({processedData.signalState || "UNKNOWN"})</strong>
              </span>
              <a
                href={processedData.videoUrl}
                download="detected_traffic.mp4"
                className="bg-green-600 text-white px-4 py-2 rounded-md shadow hover:bg-green-700"
              >
                Download Result Video
              </a>
            </div>
          </div>
        )}

        {processedData && (
          <div className="grid md:grid-cols-2 gap-6">
            <section className="bg-white rounded-lg shadow p-4">
              <h2 className="text-lg font-bold text-red-600 mb-3">
                Traffic Violations & Auto E-Challan ({violations.length})
              </h2>
              {violations.length === 0 ? (
                <p className="text-sm text-gray-500">No violations detected in this video.</p>
              ) : (
                <div className="flex flex-col gap-3">
                  {violations.map((v, idx) => (
                    <div key={`${v.plate_text}-${idx}`} className="border rounded-md p-3 flex gap-3 items-center">
                      {v.plate_image && (
                        <img
                          src={`data:image/jpeg;base64,${v.plate_image}`}
                          alt={v.plate_text}
                          className="w-28 h-14 object-contain bg-gray-100 rounded border"
                        />
                      )}
                      <div className="flex-1 text-sm">
                        <div className="font-bold text-base">{v.plate_text || `Track #${v.tracking_id} (plate unreadable)`}</div>
                        <div className="text-gray-600">
                          {v.violation_type} | {v.junction_id || "J0"} [{v.signal_state || "n/a"}] | Time: {v.timestamp} (Frame {v.frame}) | Conf: {v.confidence}
                        </div>
                        <div className="mt-1 flex flex-wrap gap-2 text-xs">
                          <span className="px-2 py-0.5 rounded bg-green-100 text-green-800">
                            MongoDB: {v.dbStatus}
                          </span>
                          <span className="px-2 py-0.5 rounded bg-blue-100 text-blue-800">
                            SMS: {v.smsStatus}
                          </span>
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </section>

            <section className="bg-white rounded-lg shadow p-4">
              <div className="flex justify-between items-center mb-3 gap-2">
                <h2 className="text-lg font-bold text-slate-800">
                  Observed License Plates ({observedPlates.length})
                </h2>
                {observedPlates.length > 0 && (
                  <button
                    onClick={storeAllObservedPlates}
                    className="bg-emerald-700 text-white px-3 py-1.5 rounded text-xs font-semibold hover:bg-emerald-800"
                  >
                    Send All to Admin Dashboard
                  </button>
                )}
              </div>
              {batchMessage && (
                <div className="mb-3 text-xs font-semibold text-emerald-800 bg-emerald-50 border border-emerald-200 rounded px-3 py-2">
                  {batchMessage}
                </div>
              )}
              {observedPlates.length === 0 ? (
                <p className="text-sm text-gray-500">No readable license plates extracted.</p>
              ) : (
                <div className="flex flex-col gap-3">
                  {observedPlates.map((p, idx) => (
                    <div key={`${p.plate_text}-${idx}`} className="border rounded-md p-3 flex gap-3 items-center">
                      {p.plate_image && (
                        <img
                          src={`data:image/jpeg;base64,${p.plate_image}`}
                          alt={p.plate_text}
                          className="w-28 h-14 object-contain bg-gray-100 rounded border"
                        />
                      )}
                      <div className="flex-1 text-sm">
                        <div className="font-bold text-base">{p.plate_text}</div>
                        <div className="text-gray-600">
                          Time: {p.timestamp} (Frame {p.frame}) | Conf: {p.confidence}
                        </div>
                        {manualStatuses[p.plate_text] && (
                          <div className="text-xs text-green-700 mt-1">{manualStatuses[p.plate_text]}</div>
                        )}
                      </div>
                      <button
                        onClick={() => issueManualChallan(p)}
                        className="bg-red-500 text-white px-3 py-1.5 rounded text-xs hover:bg-red-600"
                      >
                        Store E-Challan
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </section>
          </div>
        )}
      </main>
    </div>
  );
}
