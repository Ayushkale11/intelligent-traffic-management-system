import { useRecoilState, useRecoilValue } from "recoil";
import { imageState, processedImageState } from "../atoms/processedVideo";
import { useState, useEffect } from "react";
import { Link } from "react-router-dom";
import axios from "axios";

export function Image() {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const file = useRecoilValue(imageState);
  const [processedImage, setProcessedImage] = useRecoilState(processedImageState);
  const [numberplate, setNumberPlate] = useState("");
  const [plateCropImage, setPlateCropImage] = useState("");
  const [violations, setViolations] = useState([]);
  const [email, setEmail] = useState("jaya1234@gmail.com");
  const [phonenumber, setPhoneNumber] = useState("+919912860955");
  const [message, setMessage] = useState("");

  useEffect(() => {
    if (!file) {
      setError("No image selected. Please upload an image first.");
      return;
    }

    const detectTrafficViolation = async () => {
      try {
        setLoading(true);
        setError("");
        setProcessedImage(null);

        const formData = new FormData();
        formData.append("image", file);

        const response = await axios.post("http://localhost:5003/detect", formData, {
          headers: {
            "Content-Type": "multipart/form-data",
          },
        });

        setProcessedImage(response.data.image);
        setNumberPlate(response.data.number_plate_text);
        const vList = response.data.violations || [];
        const obsList = response.data.observed_plates || [];
        setViolations(vList);
        const firstCrop = vList[0]?.plate_image || obsList[0]?.plate_image || "";
        setPlateCropImage(firstCrop);
      } catch (err) {
        console.error("Error sending image to backend:", err);
        setError(err.response?.data?.error || err.message || "Image detection failed.");
      } finally {
        setLoading(false);
      }
    };

    detectTrafficViolation();
  }, [file, setProcessedImage]);

  if (loading) {
    return (
      <div className="min-h-screen min-w-screen flex justify-center items-center">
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
      </div>
    );
  }

  return (
    <div className="min-h-screen min-w-screen flex justify-center items-center flex-col gap-3 p-6">
      {error && (
        <div className="bg-red-50 border border-red-300 text-red-700 px-4 py-3 rounded max-w-xl text-center">
          {error}
        </div>
      )}
      {processedImage && (
        <img
          src={`data:image/jpeg;base64,${processedImage}`}
          alt="Processed"
          className="w-4/6 h-[60vh] object-contain rounded-lg shadow-lg"
        />
      )}
      {violations.length > 0 && (
        <div className="text-sm font-semibold text-red-600">
          Violations detected: {violations.length} ({violations.map((v) => v.plate_text).join(", ")})
        </div>
      )}
      <div className="flex flex-wrap gap-2 items-center justify-center mt-2">
        <input
          type="text"
          value={numberplate}
          onChange={(e) => setNumberPlate(e.target.value)}
          placeholder="Number Plate"
          className="border rounded px-3 py-1.5 text-sm font-semibold"
        />
        <input
          type="email"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          placeholder="Email"
          className="border rounded px-3 py-1.5 text-sm"
        />
        <input
          type="text"
          value={phonenumber}
          onChange={(e) => setPhoneNumber(e.target.value)}
          placeholder="Phone Number"
          className="border rounded px-3 py-1.5 text-sm"
        />
      </div>
      <div className="flex gap-3 mt-2">
        <button
          className="bg-red-500 text-white px-4 py-2 rounded-md shadow hover:bg-red-600 focus:outline-none focus:ring-2 focus:ring-red-500 focus:ring-opacity-50"
          onClick={async function () {
            try {
              const response1 = await axios.post("http://localhost:3000/addNumberPlate", {
                numberplate,
                email,
                phonenumber,
                violationType: violations.length > 0 ? "Without Helmet" : "Manual E-Challan",
                plateImage: plateCropImage,
                evidenceImage: processedImage || "",
                source: "image",
              }, { withCredentials: true });
              setMessage(response1.data.msg);
            } catch (err) {
              setMessage(err.response?.data?.msg || err.message);
            }
          }}
        >
          SEND E-CHALLAN
        </button>
        <Link to="/numberplate" className="bg-slate-600 text-white px-4 py-2 rounded-md shadow hover:bg-slate-700">
          Back
        </Link>
        <a
          href="http://localhost:5174/"
          target="_blank"
          rel="noreferrer"
          className="bg-emerald-700 text-white px-4 py-2 rounded-md shadow hover:bg-emerald-800"
        >
          Admin Dashboard
        </a>
      </div>
      {message && <div className="font-semibold text-gray-800">{message.toUpperCase()}</div>}
    </div>
  );
}
