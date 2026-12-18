import { useEffect, useState } from "react";
import { useRecoilState, useSetRecoilState } from "recoil";
import {
  approachState,
  fileState,
  junctionIdState,
  recipientPhoneState,
  signalModeState,
  stopLineState,
} from "../atoms/processedVideo";
import { Link, useNavigate } from "react-router-dom";

const VideoPlayer = () => {
  const [selectedVideo, setSelectedVideo] = useState(null);
  const [hasFile, setHasFile] = useState(false);
  const [error, setError] = useState("");
  const [liveSignalInfo, setLiveSignalInfo] = useState(null);
  const setFile = useSetRecoilState(fileState);
  const [recipientPhone, setRecipientPhone] = useRecoilState(recipientPhoneState);
  const [junctionId, setJunctionId] = useRecoilState(junctionIdState);
  const [signalMode, setSignalMode] = useRecoilState(signalModeState);
  const [approach, setApproach] = useRecoilState(approachState);
  const [line, setLine] = useRecoilState(stopLineState);
  const navigate = useNavigate();

  useEffect(() => {
    setFile(null);
  }, [setFile]);

  useEffect(() => {
    let cancelled = false;
    const fetchLiveSignal = async () => {
      try {
        const res = await fetch(
          `http://127.0.0.1:5000/signal-state/${encodeURIComponent(junctionId)}?approach=${encodeURIComponent(approach)}`
        );
        if (!cancelled && res.ok) {
          setLiveSignalInfo(await res.json());
        }
      } catch {
        if (!cancelled) setLiveSignalInfo(null);
      }
    };
    fetchLiveSignal();
    const timer = setInterval(fetchLiveSignal, 2500);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [junctionId, approach]);

  useEffect(() => {
    return () => {
      if (selectedVideo) URL.revokeObjectURL(selectedVideo);
    };
  }, [selectedVideo]);

  const handleVideoChange = (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    if (selectedVideo) URL.revokeObjectURL(selectedVideo);
    setFile(file);
    setSelectedVideo(URL.createObjectURL(file));
    setHasFile(true);
    setError("");
  };

  const handleDetect = () => {
    if (!hasFile) {
      setError("Please select a video file first.");
      return;
    }
    navigate("/detect");
  };

  return (
    <div className="min-h-screen">
      <header className="px-6 bg-slate-100 shadow-lg flex justify-between items-center">
        <img src="/images/logo.png" alt="Logo" className="h-20 w-20" />
        <p className="text-red-600 text-2xl font-semibold font-sans">Traffic Violation Monitoring</p>
        <div className="flex gap-2">
          <Link
            to="/numberplate"
            className="bg-red-500 text-white px-4 py-2 rounded-md text-sm font-medium hover:bg-red-600"
          >
            Image Detection
          </Link>
          <a
            href="http://localhost:5174/"
            target="_blank"
            rel="noreferrer"
            className="bg-slate-800 text-white px-4 py-2 rounded-md text-sm font-medium hover:bg-slate-900"
          >
            Admin Dashboard
          </a>
        </div>
      </header>
      <main className="min-w-full flex flex-col items-center justify-center mt-8 px-4">
        <label
          htmlFor="video-upload"
          className="w-4/6 h-[70vh] outline-dashed rounded-lg outline-red-600 flex items-center justify-center cursor-pointer shadow-lg overflow-hidden"
        >
          {!selectedVideo ? (
            <div className="flex items-center flex-col text-xl text-red-600 font-sans">
              <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="currentColor" className="w-10 h-10 mb-2">
                <path
                  fillRule="evenodd"
                  d="M12 2.25c-5.385 0-9.75 4.365-9.75 9.75s4.365 9.75 9.75 9.75 9.75-4.365 9.75-9.75S17.385 2.25 12 2.25Zm.53 5.47a.75.75 0 0 0-1.06 0l-3 3a.75.75 0 1 0 1.06 1.06l1.72-1.72v5.69a.75.75 0 0 0 1.5 0v-5.69l1.72 1.72a.75.75 0 1 0 1.06-1.06l-3-3Z"
                  clipRule="evenodd"
                />
              </svg>
              Click here to select a video
            </div>
          ) : (
            <video controls src={selectedVideo} className="w-full h-full object-contain rounded-lg" />
          )}
        </label>

        <input id="video-upload" type="file" accept="video/*" onChange={handleVideoChange} className="hidden" />
        {error && <p className="text-red-600 font-medium mt-3">{error}</p>}
        <div className="mt-4 w-4/6 max-w-3xl grid grid-cols-1 md:grid-cols-3 gap-3">
          <div className="flex flex-col">
            <label className="text-xs font-semibold text-slate-600 mb-1">Junction</label>
            <select
              value={junctionId}
              onChange={(e) => setJunctionId(e.target.value)}
              className="border rounded px-3 py-2 text-sm bg-white"
            >
              <option value="J0">J0 (Corridor Start)</option>
              <option value="J1">J1</option>
              <option value="J2">J2</option>
              <option value="J3">J3</option>
              <option value="J4">J4</option>
            </select>
          </div>
          <div className="flex flex-col">
            <label className="text-xs font-semibold text-slate-600 mb-1">Camera Approach</label>
            <select
              value={approach}
              onChange={(e) => setApproach(e.target.value)}
              className="border rounded px-3 py-2 text-sm bg-white"
            >
              <option value="N">North (N)</option>
              <option value="S">South (S)</option>
              <option value="E">East (E)</option>
              <option value="W">West (W)</option>
            </select>
          </div>
          <div className="flex flex-col">
            <label className="text-xs font-semibold text-slate-600 mb-1">Signal Enforcement Mode</label>
            <select
              value={signalMode}
              onChange={(e) => setSignalMode(e.target.value)}
              className="border rounded px-3 py-2 text-sm bg-white"
            >
              <option value="AUTO">
                Auto Sync ({liveSignalInfo ? `Live: ${liveSignalInfo.signal_state}` : "Corridor"})
              </option>
              <option value="RED">RED (Enforce Stop-Line + Helmet)</option>
              <option value="GREEN">GREEN (Helmet Only)</option>
            </select>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-4 mt-3 text-sm">
          <label>Stop line at {line.percent}% from top
            <input className="ml-2" type="range" min="20" max="95" value={line.percent}
              onChange={e => setLine({ ...line, percent: Number(e.target.value) })} />
          </label>
          <label>Travel direction
            <select className="ml-2 border rounded p-1" value={line.direction}
              onChange={e => setLine({ ...line, direction: e.target.value })}>
              <option value="down">Toward bottom</option>
              <option value="up">Toward top</option>
            </select>
          </label>
        </div>
        <p className="text-xs text-slate-600 mt-2">
          Use footage of one approach. Auto follows the signal during processing.
          For recorded clips, verify the original phase before approving any crossing.
          Unknown signals disable crossing detection.
        </p>
        {liveSignalInfo && (
          <div className="mt-2 text-xs text-slate-600">
            Green Corridor {junctionId} ({approach}):{" "}
            <strong className={liveSignalInfo.signal_state === "RED" ? "text-red-600" : liveSignalInfo.signal_state === "GREEN" ? "text-emerald-700" : "text-slate-600"}>
              {liveSignalInfo.signal_state}
            </strong>{" "}
            ({liveSignalInfo.mode})
          </div>
        )}
        <input
          type="tel"
          value={recipientPhone}
          onChange={(e) => setRecipientPhone(e.target.value)}
          placeholder="Optional phone number for e-challan SMS"
          className="mt-3 w-4/6 max-w-3xl border rounded px-3 py-2"
        />
        <button
          className="bg-red-500 text-white px-6 py-2 rounded-md shadow hover:bg-red-600 focus:outline-none focus:ring-2 focus:ring-red-500 focus:ring-opacity-50 mt-5"
          onClick={handleDetect}
        >
          DETECT
        </button>
      </main>
    </div>
  );
};

export default VideoPlayer;
