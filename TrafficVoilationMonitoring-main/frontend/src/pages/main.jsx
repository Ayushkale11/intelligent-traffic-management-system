import { useEffect, useState } from "react";
import { useRecoilState, useSetRecoilState } from "recoil";
import { fileState, recipientPhoneState } from "../atoms/processedVideo";
import { Link, useNavigate } from "react-router-dom";

const VideoPlayer = () => {
  const [selectedVideo, setSelectedVideo] = useState(null);
  const [hasFile, setHasFile] = useState(false);
  const [error, setError] = useState("");
  const setFile = useSetRecoilState(fileState);
  const [recipientPhone, setRecipientPhone] = useRecoilState(recipientPhoneState);
  const navigate = useNavigate();

  useEffect(() => {
    setFile(null);
  }, [setFile]);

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
        <input
          type="tel"
          value={recipientPhone}
          onChange={(e) => setRecipientPhone(e.target.value)}
          placeholder="Optional phone number for e-challan SMS"
          className="mt-4 w-4/6 max-w-xl border rounded px-3 py-2"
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
