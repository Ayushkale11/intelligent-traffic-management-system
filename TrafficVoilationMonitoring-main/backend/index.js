const express = require("express");
const { User, Settings, Session } = require('./db');
const {
    saveBase64Evidence,
    readEvidenceFile,
    sha256Hex,
    signEvidenceToken,
    verifyEvidenceToken,
    buildEvidenceBundle,
    verifyEvidenceBundle,
} = require('./evidence_store');
const cors = require('cors');
const axios = require('axios');
const multer = require('multer');
const FormData = require('form-data');
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');

const app = express();
app.use(express.json({ limit: '25mb' }));
app.use((req, res, next) => {
    res.setHeader('X-Content-Type-Options', 'nosniff');
    res.setHeader('X-Frame-Options', 'DENY');
    next();
});
app.use(cors({
    origin: [
        'http://localhost:5173',
        'http://localhost:5174',
        'http://localhost:5500',
        'http://127.0.0.1:5173',
        'http://127.0.0.1:5174',
        'http://127.0.0.1:5500'
    ],
    credentials: true
}));

const uploadDir = path.join(__dirname, 'uploads');
fs.mkdirSync(uploadDir, { recursive: true });

const storage = multer.diskStorage({
    destination: function (req, file, cb) {
        cb(null, uploadDir);
    },
    filename: function (req, file, cb) {
        const safeName = path.basename(String(file.originalname || 'upload.bin')).replace(/[^A-Za-z0-9._-]/g, '_');
        cb(null, `${Date.now()}-${crypto.randomBytes(4).toString('hex')}-${safeName}`);
    }
});

// Lightweight dependency-free in-memory rate limiter for auth & upload routes
function createRateLimiter({ windowMs = 60000, max = 60 }) {
    const hits = new Map();
    return (req, res, next) => {
        const key = req.ip || req.socket?.remoteAddress || 'unknown';
        const now = Date.now();
        const rec = hits.get(key);
        if (!rec || now > rec.resetAt) {
            hits.set(key, { count: 1, resetAt: now + windowMs });
            return next();
        }
        rec.count += 1;
        if (rec.count > max) {
            res.setHeader('Retry-After', String(Math.ceil((rec.resetAt - now) / 1000)));
            return res.status(429).json({ detail: 'Too many requests; please retry shortly.' });
        }
        return next();
    };
}
const loginLimiter = createRateLimiter({ windowMs: 60000, max: Number(process.env.LOGIN_RATE_LIMIT_MAX) || 20 });
const uploadLimiter = createRateLimiter({ windowMs: 60000, max: Number(process.env.UPLOAD_RATE_LIMIT_MAX) || 20 });
const writeLimiter = createRateLimiter({ windowMs: 60000, max: Number(process.env.WRITE_RATE_LIMIT_MAX) || 120 });

const MIN_DETECTION_CONFIDENCE = Number(process.env.MIN_DETECTION_CONFIDENCE) || 0.50;
const MIN_OCR_CONFIDENCE = Number(process.env.MIN_OCR_CONFIDENCE) || 0.60;
const ALLOWED_VIOLATION_TYPES = new Set(['Without Helmet', 'Red Light Violation', 'Observed Traffic Plate']);
const VALID_APPROACHES = new Set(['N', 'S', 'E', 'W']);

const accountSid = process.env.TWILIO_ACCOUNT_SID || '';
const authToken = process.env.TWILIO_AUTH_TOKEN || '';
const twilioFrom = process.env.TWILIO_FROM_NUMBER || '';
const defaultPhone = process.env.DEFAULT_CHALLAN_PHONE || '';
const client = accountSid && authToken ? require('twilio')(accountSid, authToken) : null;

const IS_PROD = process.env.NODE_ENV === 'production';
const ADMIN_EMAIL = process.env.ADMIN_EMAIL || 'admin@example.com';
const _RAW_ADMIN_PASSWORD = process.env.ADMIN_PASSWORD;
if (!_RAW_ADMIN_PASSWORD && IS_PROD) {
    throw new Error('ADMIN_PASSWORD environment variable is required when NODE_ENV=production');
}
if (!_RAW_ADMIN_PASSWORD) {
    console.warn('[auth] WARNING: Using dev default ADMIN_PASSWORD. Set ADMIN_PASSWORD env var for production.');
}
const _ADMIN_PW_SALT = crypto.randomBytes(16);
const _ADMIN_PW_HASH = crypto.scryptSync(_RAW_ADMIN_PASSWORD || 'admin123', _ADMIN_PW_SALT, 64);
const OPERATOR_API_KEY = process.env.OPERATOR_API_KEY || '';
const REQUIRE_API_AUTH = IS_PROD || String(process.env.REQUIRE_API_AUTH || '').toLowerCase() === 'true';
const SESSION_COOKIE = 'itms_admin_session';
const SESSION_TTL_MS = 8 * 60 * 60 * 1000;

function verifyAdminPassword(candidate) {
    const derived = crypto.scryptSync(String(candidate || ''), _ADMIN_PW_SALT, 64);
    return crypto.timingSafeEqual(derived, _ADMIN_PW_HASH);
}

function hashSessionToken(token) {
    return crypto.createHash('sha256').update(String(token || '')).digest('hex');
}

const upload = multer({ storage });

function removeFileSafe(filePath) {
    if (filePath && fs.existsSync(filePath)) {
        fs.unlink(filePath, (err) => {
            if (err) console.error('Failed to clean up uploaded file:', err.message);
        });
    }
}

function parseCookies(req) {
    const raw = req.headers.cookie || '';
    const result = {};
    raw.split(';').forEach((part) => {
        const idx = part.indexOf('=');
        if (idx > 0) {
            const key = part.slice(0, idx).trim();
            if (key !== SESSION_COOKIE) return;
            try {
                result[key] = decodeURIComponent(part.slice(idx + 1).trim());
            } catch {
                result[key] = '';
            }
        }
    });
    return result;
}

async function getSessionUser(req) {
    const cookies = parseCookies(req);
    const token = cookies[SESSION_COOKIE];
    if (!token) return null;
    try {
        const doc = await Session.findOne({ tokenHash: hashSessionToken(token), expiresAt: { $gt: new Date() } }).lean();
        if (!doc || doc.role !== 'admin' || doc.email !== ADMIN_EMAIL) return null;
        return { email: doc.email, role: doc.role };
    } catch (_) {
        return null;
    }
}

async function requireAdmin(req, res, next) {
    const user = await getSessionUser(req);
    if (!user) {
        return res.status(401).json({ detail: 'Sign in required' });
    }
    req.adminUser = user;
    next();
}

async function requireAdminOrSignedEvidence(req, res, next) {
    const user = await getSessionUser(req);
    if (user) {
        req.adminUser = user;
        return next();
    }
    if (verifyEvidenceToken(req.params.violationId, req.params.kind, req.query.exp, req.query.sig)) {
        return next();
    }
    return res.status(401).json({ detail: 'Admin session or signed evidence token required' });
}

async function requireOperator(req, res, next) {
    if (!REQUIRE_API_AUTH) return next();
    const user = await getSessionUser(req);
    if (user) {
        req.adminUser = user;
        return next();
    }
    const apiKey = String(req.headers['x-api-key'] || '');
    if (OPERATOR_API_KEY && apiKey) {
        const a = Buffer.from(apiKey, 'utf8');
        const b = Buffer.from(OPERATOR_API_KEY, 'utf8');
        if (a.length === b.length && crypto.timingSafeEqual(a, b)) return next();
    }
    return res.status(401).json({ detail: 'Operator API key or admin session required' });
}

async function getDefaultFineAmount() {
    try {
        const doc = await Settings.findOne({ key: 'default_fine' });
        if (doc && typeof doc.amount === 'number') return doc.amount;
    } catch (_) {}
    return 500;
}

function isValidPlate(numberplate) {
    if (!numberplate) return false;
    const trimmed = String(numberplate).trim();
    return (
        trimmed.length >= 4 &&
        !/^RLV-TRK-/i.test(trimmed) &&
        !trimmed.startsWith('No number plate') &&
        !trimmed.startsWith('Fallback model') &&
        trimmed !== 'Plate unreadable'
    );
}

function makeViolationId() {
    return `CHL-${Date.now().toString(36).toUpperCase()}-${crypto.randomBytes(2).toString('hex').toUpperCase()}`;
}

function toDashboardViolation(doc) {
    const id = doc.violation_id || String(doc._id);
    const plate = doc.normalized_registration || doc.numberplate || '';
    const conf = typeof doc.confidence === 'number' ? doc.confidence : 0.85;
    const hasPlateImg = Boolean(doc.plateImagePath || doc.plateImage);
    const hasFrameImg = Boolean(doc.evidenceImagePath || doc.evidenceImage || hasPlateImg);
    const penalty = doc.penalty && doc.penalty.reference ? {
        reference: doc.penalty.reference,
        fine_amount: doc.penalty.fine_amount,
        payment_status: doc.penalty.payment_status || doc.payment_status || 'unpaid',
        auto_generated: Boolean(doc.penalty.auto_generated),
        registration: plate
    } : null;

    const evidenceIntegrity = doc.evidenceBundleHash && doc.evidenceBundleSig
        ? (doc.plateImageHash && doc.evidenceImageHash ? 'VERIFIED' : 'INCOMPLETE')
        : ((doc.plateImagePath || doc.evidenceImagePath) ? 'FILE_HASHED' : (hasFrameImg ? 'LEGACY' : 'INCOMPLETE'));
    const signalVerStatus = doc.signalVerificationStatus || (doc.signalProof ? 'UNVERIFIED' : (doc.signal_state === 'UNKNOWN' ? 'UNKNOWN' : 'UNVERIFIED'));
    const detConf = typeof doc.detectionConfidence === 'number' ? doc.detectionConfidence : conf;
    const ocrConf = typeof doc.ocrConfidence === 'number' ? doc.ocrConfidence : conf;
    const sigConf = typeof doc.signalConfidence === 'number' ? doc.signalConfidence : (signalVerStatus === 'VERIFIED' ? 1.0 : 0.0);

    return {
        id,
        violation_id: id,
        junction_id: doc.junction_id || 'Junction 1',
        approach: doc.approach || 'N',
        camera_id: doc.camera_id || (doc.source === 'image' ? 'Image Upload' : 'Video Upload'),
        movement_id: doc.timestamp || (doc.frame != null ? `Frame ${doc.frame}` : doc.source || 'capture'),
        event_timestamp: doc.createdAt || new Date(),
        capture_ts_ms: doc.captureTsMs ?? null,
        frame_offset_ms: doc.frameOffsetMs ?? null,
        vehicle_class: doc.vehicle_class || 'vehicle',
        violation_type: doc.violationType || 'Without Helmet',
        suggested_registration: doc.suggested_registration || doc.numberplate || '',
        normalized_registration: doc.normalized_registration || '',
        raw_ocr: doc.numberplate || '',
        detection_confidence: detConf,
        ocr_confidence: ocrConf,
        signal_confidence: sigConf,
        ocr_selected_confidence: ocrConf,
        ocr_consensus_passed: ocrConf >= MIN_OCR_CONFIDENCE,
        ocr_votes: 1,
        ocr_consensus_agreement: 1,
        ocr_engine: 'EasyOCR',
        plate_detection_confidence: detConf,
        vehicle_tracking_id: doc.vehicle_tracking_id || (doc.frame != null ? String(doc.frame) : '—'),
        signal_state: doc.signal_state || 'n/a',
        signal_verification_status: signalVerStatus,
        evidence_integrity_status: evidenceIntegrity,
        approval_reasons: Array.isArray(doc.approvalReasons) ? doc.approvalReasons : [],
        crossing_confirmed: true,
        evidence_status: hasPlateImg ? 'complete' : 'plate_text_only',
        required_evidence_complete: Boolean(doc.plateImageHash && doc.evidenceImageHash && doc.evidenceBundleHash && doc.evidenceBundleSig),
        has_plate_crop: true,
        has_plate_source_frame: true,
        has_before_frame: false,
        has_after_frame: false,
        has_ocr_crop: hasPlateImg,
        has_annotated_frame: hasFrameImg,
        plate_image_sha256: doc.plateImageHash || '',
        evidence_image_sha256: doc.evidenceImageHash || '',
        bundle_hash: doc.evidenceBundleHash || '',
        evidence_storage: (doc.plateImagePath || doc.evidenceImagePath) ? 'file' : (hasFrameImg ? 'legacy-base64' : 'none'),
        has_event_clip: Boolean(doc.videoId),
        event_clip_status: doc.videoId ? 'available' : 'none',
        calibration_version: 'yolo-v8',
        signal_timeline_version: doc.source || 'video',
        review_status: doc.review_status || 'pending_review',
        penalty_status: penalty ? (penalty.auto_generated ? 'auto_generated' : 'approved_manual') : 'pending_review',
        payment_status: doc.payment_status || (penalty ? penalty.payment_status : 'unpaid'),
        penalty,
        review_history: doc.review_history || [],
        ocr_alternatives: plate ? [{ text: plate, votes: 1, weight: ocrConf }] : [],
        ocr_sample_results: plate ? [{ frame_id: doc.frame ?? 0, raw_text: plate, engine: 'EasyOCR', confidence: ocrConf, quality: 0.9 }] : [],
        plate_detection_diagnostics: [{ frame_id: doc.frame ?? 0, reason: doc.violationType || 'Detected', confidence: detConf, quality: { sharpness: 100, score: 0.9 } }]
    };
}

function evaluateAutoApprovalPolicy({
    cleanPlate,
    violationType,
    junction_id,
    approach,
    capture_ts_ms,
    detConf,
    ocrConf,
    signalState,
    signalVerificationStatus,
    plateHash,
    frameHash,
    bundleOk,
}) {
    const reasons = [];
    if (!isValidPlate(cleanPlate)) reasons.push('invalid_plate');
    if (!ALLOWED_VIOLATION_TYPES.has(violationType) || violationType === 'Observed Traffic Plate') {
        reasons.push('violation_type_requires_review');
    }
    if (!Number.isFinite(detConf) || detConf < MIN_DETECTION_CONFIDENCE) {
        reasons.push('low_detection_confidence');
    }
    if (!Number.isFinite(ocrConf) || ocrConf < MIN_OCR_CONFIDENCE) {
        reasons.push('low_ocr_confidence');
    }
    if (!junction_id || !VALID_APPROACHES.has(String(approach || '').toUpperCase())) {
        reasons.push('missing_junction_or_approach');
    }
    if (!Number.isFinite(capture_ts_ms) || capture_ts_ms <= 0) {
        reasons.push('missing_capture_timestamp');
    }
    if (!/^[a-f0-9]{64}$/i.test(plateHash || '') || !/^[a-f0-9]{64}$/i.test(frameHash || '')) {
        reasons.push('missing_evidence_image_hashes');
    }
    if (!bundleOk) {
        reasons.push('invalid_evidence_bundle');
    }
    if (violationType === 'Red Light Violation') {
        if (signalVerificationStatus !== 'VERIFIED') {
            reasons.push(`signal_${String(signalVerificationStatus || 'UNVERIFIED').toLowerCase()}`);
        }
        const s = String(signalState || '').toUpperCase();
        if (s !== 'RED' && s !== 'ALL_RED') {
            reasons.push('signal_not_unambiguous_red');
        }
    }
    return { autoApproved: reasons.length === 0, reasons };
}

async function verifySignalProofRemote(signalProof) {
    if (!signalProof || typeof signalProof !== 'object' || !signalProof.entry_hash || !signalProof.sig) {
        return { valid: false, status: 'UNVERIFIED' };
    }
    try {
        const gcUrl = process.env.GREEN_CORRIDOR_URL || 'http://127.0.0.1:5000';
        const resp = await axios.post(`${gcUrl}/signal-audit/verify-entry`, signalProof, {
            timeout: 1500,
            validateStatus: () => true,
        });
        if (resp.status === 200 && resp.data?.valid === true) {
            return { valid: true, status: 'VERIFIED' };
        }
        return { valid: false, status: resp.status === 409 ? 'INVALID' : 'UNKNOWN' };
    } catch (_) {
        return { valid: false, status: 'UNKNOWN' };
    }
}

async function createChallanRecord({
    numberplate,
    email = '',
    phonenumber = '',
    violationType = 'Without Helmet',
    vehicle_class = 'vehicle',
    junction_id = 'Junction 1',
    approach = 'N',
    signal_state = 'n/a',
    signal_proof = null,
    signal_verification_status = null,
    capture_ts_ms = null,
    frame_offset_ms = null,
    clock_skew_ms = 250,
    vehicle_tracking_id = '',
    timestamp = '',
    frame = null,
    confidence = null,
    detection_confidence = null,
    ocr_confidence = null,
    plateImage = '',
    evidenceImage = '',
    videoId = '',
    source = 'manual'
}) {
    const cleanPlate = String(numberplate || '').trim().toUpperCase();
    if (!isValidPlate(cleanPlate)) {
        return { dbStatus: 'skipped', smsStatus: 'skipped', msg: 'Valid number plate is required', r: 0 };
    }

    const match = { numberplate: cleanPlate, violationType };
    if (violationType === 'Red Light Violation' && videoId) {
        Object.assign(match, { videoId, vehicle_tracking_id });
    }
    const existing = await User.findOne(match);
    if (existing) {
        // Enrich missing images/video if newly available (store new media on disk with SHA-256)
        let updated = false;
        const existingId = existing.violation_id || String(existing._id);
        if (!existing.plateImagePath && !existing.plateImage && plateImage) {
            const saved = saveBase64Evidence(existingId, 'plate', plateImage);
            if (saved.path) { existing.plateImagePath = saved.path; existing.plateImageHash = saved.hash; updated = true; }
        }
        if (!existing.evidenceImagePath && !existing.evidenceImage && evidenceImage) {
            const saved = saveBase64Evidence(existingId, 'frame', evidenceImage);
            if (saved.path) { existing.evidenceImagePath = saved.path; existing.evidenceImageHash = saved.hash; updated = true; }
        }
        if (!existing.videoId && videoId) { existing.videoId = videoId; updated = true; }
        if (updated) await existing.save();
        return { dbStatus: 'already_exists', smsStatus: 'skipped', msg: 'Already exists', r: 0, violation_id: existingId };
    }

    const fineAmount = await getDefaultFineAmount();
    const violationId = makeViolationId();
    const penaltyRef = `SIM-${violationId.replace(/^CHL-/, '')}`;
    const recipient = phonenumber || defaultPhone;
    const normApproach = VALID_APPROACHES.has(String(approach || '').toUpperCase()) ? String(approach).toUpperCase() : '';
    const resolvedCaptureTsMs = (capture_ts_ms !== null && capture_ts_ms !== '' && Number.isFinite(Number(capture_ts_ms)) && Number(capture_ts_ms) > 0)
        ? Number(capture_ts_ms)
        : null;
    const resolvedFrameOffsetMs = (frame_offset_ms !== null && frame_offset_ms !== '' && Number.isFinite(Number(frame_offset_ms)))
        ? Number(frame_offset_ms)
        : null;
    const resolvedSkewMs = Number.isFinite(Number(clock_skew_ms)) ? Number(clock_skew_ms) : 250;
    const detConf = detection_confidence != null && Number.isFinite(Number(detection_confidence))
        ? Number(detection_confidence)
        : (confidence != null && Number.isFinite(Number(confidence)) ? Number(confidence) : null);
    const ocrConf = ocr_confidence != null && Number.isFinite(Number(ocr_confidence))
        ? Number(ocr_confidence)
        : (confidence != null && Number.isFinite(Number(confidence)) ? Number(confidence) : null);

    // Independently verify any supplied signal proof; manual signal strings are strictly UNVERIFIED.
    let resolvedSignalStatus = 'UNVERIFIED';
    if (signal_verification_status === 'AMBIGUOUS' || String(signal_state || '').toUpperCase() === 'AMBIGUOUS_TRANSITION') {
        resolvedSignalStatus = 'AMBIGUOUS';
    } else if (signal_proof && signal_proof.entry_hash && signal_proof.sig) {
        const proofCheck = await verifySignalProofRemote(signal_proof);
        resolvedSignalStatus = proofCheck.status;
    } else if (String(signal_state || '').toUpperCase() === 'UNKNOWN') {
        resolvedSignalStatus = 'UNKNOWN';
    }
    const signalConf = resolvedSignalStatus === 'VERIFIED' ? 1.0 : 0.0;

    const savedPlate = saveBase64Evidence(violationId, 'plate', plateImage);
    const savedFrame = saveBase64Evidence(violationId, 'frame', evidenceImage);
    const bundle = buildEvidenceBundle({
        violation_id: violationId,
        numberplate: cleanPlate,
        violation_type: violationType,
        junction_id,
        approach: normApproach || 'N',
        capture_ts_ms: resolvedCaptureTsMs,
        frame_offset_ms: resolvedFrameOffsetMs,
        clock_skew_ms: resolvedSkewMs,
        signal_state,
        signal_verification_status: resolvedSignalStatus,
        detection_confidence: detConf,
        ocr_confidence: ocrConf,
        signal_confidence: signalConf,
        plate_hash: savedPlate.hash,
        frame_hash: savedFrame.hash,
        signal_proof,
    });
    const bundleCheck = verifyEvidenceBundle(bundle.payload, bundle.bundleHash, bundle.bundleSig);
    const evidenceIntegrityStatus = bundleCheck.ok && savedPlate.hash && savedFrame.hash
        ? 'VERIFIED'
        : (bundleCheck.ok ? 'INCOMPLETE' : 'INVALID');

    const policy = evaluateAutoApprovalPolicy({
        cleanPlate,
        violationType,
        junction_id,
        approach: normApproach,
        capture_ts_ms: resolvedCaptureTsMs,
        detConf,
        ocrConf,
        signalState: signal_state,
        signalVerificationStatus: resolvedSignalStatus,
        plateHash: savedPlate.hash,
        frameHash: savedFrame.hash,
        bundleOk: bundleCheck.ok,
    });
    const isAuto = source === 'video' && policy.autoApproved;
    const needsReview = !isAuto;

    const plate = new User({
        violation_id: violationId,
        numberplate: cleanPlate,
        suggested_registration: cleanPlate,
        normalized_registration: cleanPlate,
        email,
        phonenumber: recipient,
        violationType,
        vehicle_class,
        junction_id,
        approach: normApproach || 'N',
        signal_state,
        signalVerificationStatus: resolvedSignalStatus,
        detectionConfidence: detConf,
        ocrConfidence: ocrConf,
        signalConfidence: signalConf,
        evidenceIntegrityStatus,
        approvalReasons: isAuto ? ['all_checks_passed'] : policy.reasons,
        vehicle_tracking_id,
        camera_id: source === 'image' ? 'Image Upload' : 'Video Camera',
        timestamp,
        frame,
        confidence,
        plateImage: '',
        plateImagePath: savedPlate.path,
        plateImageHash: savedPlate.hash,
        evidenceImage: '',
        evidenceImagePath: savedFrame.path,
        evidenceImageHash: savedFrame.hash,
        captureTsMs: resolvedCaptureTsMs,
        frameOffsetMs: resolvedFrameOffsetMs,
        clockSkewMs: resolvedSkewMs,
        signalProof: signal_proof || null,
        evidenceBundleHash: bundle.bundleHash,
        evidenceBundleSig: bundle.bundleSig,
        videoId,
        source,
        review_status: isAuto ? 'approved' : 'pending_review',
        payment_status: 'unpaid',
        penalty: {
            reference: isAuto ? penaltyRef : '',
            fine_amount: fineAmount,
            payment_status: 'unpaid',
            auto_generated: isAuto,
            created_at: new Date()
        }
    });
    await plate.save();

    if (needsReview) {
        const displayReasons = policy.reasons.length ? policy.reasons : ['manual_submission_requires_review'];
        return {
            dbStatus: 'pending_review',
            smsStatus: 'skipped',
            msg: `Pending human review (${displayReasons.join(', ')})`,
            review_status: 'pending_review',
            approval_reasons: displayReasons,
            signal_verification_status: resolvedSignalStatus,
            evidence_integrity_status: evidenceIntegrityStatus,
            r: 1,
            violation_id: violationId,
        };
    }
    if (!client || !twilioFrom || !recipient) {
        return {
            dbStatus: 'saved',
            smsStatus: 'skipped: Twilio not configured',
            status: 'partial_success',
            msg: 'Saved to MongoDB & Admin Dashboard (SMS skipped: Twilio not configured)',
            r: 1,
            violation_id: violationId
        };
    }

    try {
        const message = await client.messages.create({
            body: `Traffic violation (${violationType}) detected for ${cleanPlate}. Please pay e-challan fine of Rs.${fineAmount}.`,
            from: twilioFrom,
            to: recipient
        });
        console.log(`Message SID: ${message.sid}`);
        return {
            dbStatus: 'saved',
            smsStatus: 'sent',
            status: 'success',
            msg: 'Saved to MongoDB & SMS sent successfully!',
            r: 1,
            violation_id: violationId
        };
    } catch (twilioErr) {
        console.error('Twilio SMS failed:', twilioErr.message);
        return {
            dbStatus: 'saved',
            smsStatus: `failed: ${twilioErr.message}`,
            status: 'partial_success',
            msg: `Saved to MongoDB & Admin Dashboard, but SMS failed: ${twilioErr.message}`,
            r: 1,
            violation_id: violationId
        };
    }
}

app.get('/health', (req, res) => {
    res.json({ status: 'ok' });
});

app.get('/challans', requireAdmin, async (req, res) => {
    try {
        const challans = await User.find({}, { plateImage: 0, evidenceImage: 0 }).sort({ createdAt: -1 }).limit(100);
        res.json({ challans });
    } catch (error) {
        res.status(500).json({ error: error.message });
    }
});

app.post('/addNumberPlate', writeLimiter, requireOperator, async (req, res) => {
    try {
        const result = await createChallanRecord({ ...req.body, source: ['video-manual', 'image'].includes(req.body.source) ? req.body.source : 'manual' });
        if (result.dbStatus === 'skipped') {
            return res.status(400).json(result);
        }
        return res.json(result);
    } catch (error) {
        console.error('Error in /addNumberPlate:', error);
        return res.status(500).json({ msg: error.message || 'Server error', r: 0 });
    }
});

app.post('/addBatchChallans', writeLimiter, requireOperator, async (req, res) => {
    try {
        const items = Array.isArray(req.body?.plates) ? req.body.plates : [];
        if (!items.length) {
            return res.status(400).json({ msg: 'No plates provided', results: [] });
        }
        const results = [];
        for (const item of items) {
            const r = await createChallanRecord({
                numberplate: item.plate_text || item.numberplate,
                violationType: item.violationType || 'Observed Traffic Plate',
                vehicle_class: item.vehicle_class || 'vehicle',
                signal_state: item.signal_state || 'n/a',
                signal_proof: item.signal_proof || null,
                capture_ts_ms: item.capture_ts_ms ?? null,
                clock_skew_ms: item.clock_skew_ms ?? 250,
                timestamp: item.timestamp || '',
                frame: item.frame ?? null,
                confidence: item.confidence ?? null,
                plateImage: item.plate_image || item.plateImage || '',
                evidenceImage: item.evidence_image || item.evidenceImage || '',
                videoId: item.videoId || req.body?.videoId || '',
                source: 'video-manual'
            });
            results.push({ plate: item.plate_text || item.numberplate, ...r });
        }
        const savedCount = results.filter((x) => x.dbStatus === 'saved').length;
        const existingCount = results.filter((x) => x.dbStatus === 'already_exists').length;
        return res.json({
            msg: `Added ${savedCount} new challan(s) to Admin Dashboard (${existingCount} already stored).`,
            savedCount,
            existingCount,
            results
        });
    } catch (error) {
        console.error('Error in /addBatchChallans:', error);
        return res.status(500).json({ msg: error.message || 'Server error' });
    }
});

app.post('/predict', uploadLimiter, requireOperator, upload.single('video'), async (req, res) => {
    const uploadedPath = req.file ? req.file.path : null;
    try {
        if (!req.file) {
            return res.status(400).json({ error: 'No video file provided' });
        }

        const form = new FormData();
        form.append('video', fs.createReadStream(uploadedPath), req.file.originalname);
        if (req.body?.signal_state) form.append('signal_state', String(req.body.signal_state));
        if (req.body?.junction_id) form.append('junction_id', String(req.body.junction_id));
        for (const field of ['direction', 'stop_line_ratio', 'video_start_ts_ms', 'clock_skew_ms', 'live_capture']) {
            if (req.body?.[field] !== undefined && req.body?.[field] !== '') form.append(field, String(req.body[field]));
        }
        if (req.body?.approach) form.append('approach', String(req.body.approach));

        const response = await axios.post('http://127.0.0.1:5002/process_video', form, {
            headers: {
                ...form.getHeaders()
            },
            timeout: 0,
            maxBodyLength: Infinity,
            maxContentLength: Infinity
        });

        const data = response.data;
        const recipientPhone = req.body?.phonenumber ? String(req.body.phonenumber).trim() : '';
        const enrichedViolations = [];
        for (const v of (data.violations || [])) {
            const challanResult = await createChallanRecord({
                numberplate: v.plate_text,
                phonenumber: recipientPhone,
                violationType: v.violation_type || 'Without Helmet',
                vehicle_class: v.vehicle_class || 'motorcycle',
                junction_id: v.junction_id || data.junction_id || req.body?.junction_id || 'Junction 1',
                approach: v.approach || data.approach || req.body?.approach || 'N',
                signal_state: v.signal_state || data.signal_state || 'n/a',
                signal_proof: v.signal_proof || data.signal_proof || null,
                signal_verification_status: v.signal_verification_status || data.signal_verification_status || null,
                capture_ts_ms: v.capture_ts_ms ?? data.capture_ts_ms ?? null,
                frame_offset_ms: v.frame_offset_ms ?? null,
                clock_skew_ms: v.clock_skew_ms ?? data.clock_skew_ms ?? 250,
                vehicle_tracking_id: v.tracking_id || '',
                timestamp: v.timestamp || '',
                frame: v.frame ?? null,
                confidence: v.confidence ?? null,
                detection_confidence: v.detection_confidence ?? v.confidence ?? null,
                ocr_confidence: v.ocr_confidence ?? v.confidence ?? null,
                plateImage: v.plate_image || '',
                evidenceImage: v.evidence_image || '',
                videoId: data.video_id || '',
                source: 'video'
            });
            enrichedViolations.push({
                ...v,
                dbStatus: challanResult.dbStatus,
                smsStatus: challanResult.smsStatus,
                challanMessage: challanResult.msg,
                violation_id: challanResult.violation_id
            });
        }

        res.json({
            videoId: data.video_id,
            videoUrl: `http://localhost:3000/video/${encodeURIComponent(data.video_id)}`,
            framesProcessed: data.frames_processed,
            fps: data.fps,
            durationSeconds: data.duration_seconds,
            mode: data.mode,
            signalState: data.signal_state || 'UNKNOWN',
            junctionId: data.junction_id || 'J0',
            violations: enrichedViolations,
            observedPlates: data.observed_plates || []
        });
    } catch (error) {
        console.error('Error predicting:', error.message);
        const status = error.response?.status || 500;
        res.status(status).json({ error: error.response?.data?.error || error.message || error.toString() });
    } finally {
        removeFileSafe(uploadedPath);
    }
});

app.get('/video/:videoId', requireOperator, async (req, res) => {
    try {
        const headers = {};
        if (req.headers.range) {
            headers.Range = req.headers.range;
        }
        const upstream = await axios.get(`http://127.0.0.1:5002/video/${encodeURIComponent(req.params.videoId)}`, {
            headers,
            responseType: 'stream',
            validateStatus: () => true
        });
        res.status(upstream.status);
        ['content-type', 'content-length', 'content-range', 'accept-ranges'].forEach((h) => {
            if (upstream.headers[h]) res.setHeader(h, upstream.headers[h]);
        });
        upstream.data.pipe(res);
    } catch (error) {
        res.status(502).json({ error: error.message });
    }
});

// ================= Admin Dashboard /api/* Endpoints =================

app.post('/api/auth/login', loginLimiter, async (req, res) => {
    try {
        const { email, password } = req.body || {};
        if (String(email || '').trim().toLowerCase() !== ADMIN_EMAIL.toLowerCase() || !verifyAdminPassword(password)) {
            return res.status(401).json({ detail: 'Invalid email or password' });
        }
        const token = crypto.randomBytes(32).toString('hex');
        const user = { email: ADMIN_EMAIL, role: 'admin' };
        await Session.create({
            tokenHash: hashSessionToken(token),
            email: user.email,
            role: user.role,
            expiresAt: new Date(Date.now() + SESSION_TTL_MS)
        });
        const cookieFlags = `Path=/; HttpOnly; SameSite=Lax; Max-Age=${Math.floor(SESSION_TTL_MS / 1000)}${IS_PROD ? '; Secure' : ''}`;
        res.setHeader('Set-Cookie', `${SESSION_COOKIE}=${encodeURIComponent(token)}; ${cookieFlags}`);
        return res.json(user);
    } catch (error) {
        return res.status(500).json({ detail: error.message });
    }
});

app.post('/api/auth/logout', async (req, res) => {
    const cookies = parseCookies(req);
    const token = cookies[SESSION_COOKIE];
    if (token) {
        try {
            await Session.deleteOne({ tokenHash: hashSessionToken(token) });
        } catch {
            return res.status(503).json({ detail: 'Session revocation unavailable' });
        }
    }
    res.setHeader('Set-Cookie', `${SESSION_COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax`);
    return res.json({ ok: true });
});

app.get('/api/auth/me', requireAdmin, (req, res) => {
    res.json(req.adminUser);
});

app.get('/api/settings/fine', requireAdmin, async (req, res) => {
    const amount = await getDefaultFineAmount();
    res.json({ amount });
});

app.put('/api/settings/fine', requireAdmin, async (req, res) => {
    const amount = Number(req.body?.amount);
    if (!Number.isFinite(amount) || amount < 0) {
        return res.status(400).json({ detail: 'Invalid fine amount' });
    }
    await Settings.findOneAndUpdate(
        { key: 'default_fine' },
        { $set: { amount } },
        { upsert: true, new: true }
    );
    res.json({ amount });
});

async function buildViolationQuery(queryParams) {
    const mongoQuery = {};
    if (queryParams.q) {
        const regex = new RegExp(String(queryParams.q).trim().replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'i');
        mongoQuery.$or = [
            { numberplate: regex },
            { normalized_registration: regex },
            { suggested_registration: regex },
            { violation_id: regex }
        ];
    }
    if (queryParams.review_status) {
        mongoQuery.review_status = queryParams.review_status;
    }
    if (queryParams.payment_status) {
        mongoQuery.payment_status = queryParams.payment_status;
    }
    if (queryParams.camera_id) {
        mongoQuery.camera_id = new RegExp(String(queryParams.camera_id).trim(), 'i');
    }
    if (queryParams.vehicle_class) {
        mongoQuery.vehicle_class = queryParams.vehicle_class;
    }
    if (queryParams.date_from || queryParams.date_to) {
        mongoQuery.createdAt = {};
        if (queryParams.date_from) mongoQuery.createdAt.$gte = new Date(queryParams.date_from);
        if (queryParams.date_to) mongoQuery.createdAt.$lte = new Date(queryParams.date_to);
    }
    return mongoQuery;
}

function enforcementStats(docs) {
    const redLight = docs.filter(d => d.violationType === 'Red Light Violation');
    const total = docs.length;
    const pending = docs.filter((d) => ['pending', 'pending_review', 'needs_more_evidence'].includes(d.review_status || 'pending_review')).length;
    const approved = docs.filter((d) => d.review_status === 'approved').length;
    const rejected = docs.filter((d) => d.review_status === 'rejected').length;
    const withPenalty = docs.filter((d) => d.penalty && d.penalty.reference);
    const autoPenalties = withPenalty.filter((d) => d.penalty.auto_generated).length;
    const paid = withPenalty.filter((d) => (d.penalty.payment_status || d.payment_status) === 'paid').length;
    const unpaid = withPenalty.length - paid;
    const uniqueVideos = new Set(docs.map((d) => d.videoId).filter(Boolean)).size;

    return {
        total_violations: total,
        pending_review: pending,
        approved_violations: approved,
        rejected_violations: rejected,
        total_penalties: withPenalty.length,
        auto_generated_penalties: autoPenalties,
        paid_penalties: paid,
        unpaid_penalties: unpaid,
        total_recordings: uniqueVideos,
        processed_frames: docs.reduce((acc, d) => Math.max(acc, Number(d.frame || 0)), 0),
        detected_vehicles: total,
        helmet_violations: docs.filter(d => d.violationType === 'Without Helmet').length,
        red_light_violations: redLight.length,
        confirmed_crossings: redLight.filter(d => d.review_status === 'approved').length,
        red_light_candidates: redLight.length,
        unreadable_registrations: docs.filter((d) => !d.numberplate).length,
        latest_processing_fps: 10
    };
}

// Exclude video evidence, phone numbers and image data from polling queries.
const statsFields = 'violationType review_status penalty payment_status videoId frame numberplate';

app.get('/api/stats', requireAdmin, async (req, res) => {
    try {
        res.json(enforcementStats(await User.find().select(statsFields).lean()));
    } catch (error) {
        res.status(500).json({ detail: error.message });
    }
});

app.get('/api/public-summary', async (req, res) => {
    try {
        const docs = await User.find().select(statsFields + ' junction_id signal_state createdAt')
            .sort({ createdAt: -1 }).lean();
        const stats = enforcementStats(docs);
        const recent = docs.slice(0, 6).map(d => ({
            numberplate: d.numberplate ? '***' + d.numberplate.slice(-3) : 'Unknown',
            violation_type: d.violationType || 'Without Helmet',
            junction_id: d.junction_id || 'Junction 1',
            signal_state: d.signal_state || 'n/a',
            review_status: d.review_status || 'pending_review',
            created_at: d.createdAt || null
        }));
        const { total_violations, helmet_violations, red_light_violations, pending_review, unpaid_penalties } = stats;
        res.json({
            summary: { total_violations, helmet_violations, red_light_violations, pending_review, unpaid_penalties },
            recent
        });
    } catch (error) {
        res.status(500).json({ detail: 'Enforcement summary unavailable' });
    }
});

app.get('/api/violations', requireAdmin, async (req, res) => {
    try {
        const page = Math.max(1, parseInt(req.query.page || '1', 10));
        const pageSize = Math.max(1, Math.min(100, parseInt(req.query.page_size || '20', 10)));
        const mongoQuery = await buildViolationQuery(req.query);
        const total = await User.countDocuments(mongoQuery);
        const docs = await User.find(mongoQuery)
            .sort({ createdAt: -1 })
            .skip((page - 1) * pageSize)
            .limit(pageSize)
            .lean();
        res.json({
            items: docs.map(toDashboardViolation),
            total,
            page,
            page_size: pageSize
        });
    } catch (error) {
        res.status(500).json({ detail: error.message });
    }
});

async function findViolationDoc(idOrViolationId) {
    let doc = await User.findOne({ violation_id: idOrViolationId });
    if (!doc && /^[0-9a-fA-F]{24}$/.test(idOrViolationId)) {
        doc = await User.findById(idOrViolationId);
    }
    return doc;
}

app.get('/api/violations/:id', requireAdmin, async (req, res) => {
    try {
        const doc = await findViolationDoc(req.params.id);
        if (!doc) return res.status(404).json({ detail: 'Violation not found' });
        res.json(toDashboardViolation(doc.toObject()));
    } catch (error) {
        res.status(500).json({ detail: error.message });
    }
});

app.post('/api/violations/:id/review', requireAdmin, async (req, res) => {
    try {
        const doc = await findViolationDoc(req.params.id);
        if (!doc) return res.status(404).json({ detail: 'Violation not found' });

        const { action, corrected_registration, fine_amount, note } = req.body || {};
        const cleanReg = String(corrected_registration || doc.numberplate || '').trim().toUpperCase();
        const actor = req.adminUser?.email || ADMIN_EMAIL;

        if (action === 'approve') {
            doc.review_status = 'approved';
            if (cleanReg) {
                doc.normalized_registration = cleanReg;
                doc.numberplate = cleanReg;
            }
            const amount = Number.isFinite(Number(fine_amount)) ? Number(fine_amount) : (await getDefaultFineAmount());
            const existingRef = doc.penalty?.reference || `SIM-${(doc.violation_id || String(doc._id)).replace(/^CHL-/, '')}`;
            doc.penalty = {
                reference: existingRef,
                fine_amount: amount,
                payment_status: doc.payment_status || 'unpaid',
                auto_generated: Boolean(doc.penalty?.auto_generated),
                created_at: doc.penalty?.created_at || new Date()
            };
        } else if (action === 'reject') {
            doc.review_status = 'rejected';
        } else if (action === 'request_more_evidence') {
            doc.review_status = 'needs_more_evidence';
        } else {
            return res.status(400).json({ detail: 'Unknown review action' });
        }

        doc.review_history.push({
            action,
            actor_email: actor,
            created_at: new Date(),
            details: { note: note || '', registration: cleanReg }
        });
        await doc.save();
        res.json(toDashboardViolation(doc.toObject()));
    } catch (error) {
        res.status(500).json({ detail: error.message });
    }
});

app.post('/api/penalties/:reference/mark-paid', requireAdmin, async (req, res) => {
    try {
        const doc = await User.findOne({ 'penalty.reference': req.params.reference });
        if (!doc) return res.status(404).json({ detail: 'Penalty not found' });
        doc.payment_status = 'paid';
        if (doc.penalty) doc.penalty.payment_status = 'paid';
        doc.review_history.push({
            action: 'mark_paid',
            actor_email: req.adminUser?.email || ADMIN_EMAIL,
            created_at: new Date(),
            details: { note: req.body?.note || 'Marked paid by administrator' }
        });
        await doc.save();
        res.json(toDashboardViolation(doc.toObject()));
    } catch (error) {
        res.status(500).json({ detail: error.message });
    }
});

app.use('/api/evidence/:violationId/:kind', (req, res, next) => {
    res.set('Cache-Control', 'private, no-store');
    if (req.params.kind !== 'bundle' && !['frame', 'plate', 'ocr', 'video', 'before', 'after', 'plate_source', 'annotated'].includes(req.params.kind)) {
        return res.status(404).json({ detail: 'Unknown evidence kind' });
    }
    next();
});

function imageEvidence(doc, kind) {
    const plate = kind === 'plate' || kind === 'ocr';
    const primary = plate ? 'plateImage' : 'evidenceImage';
    const alternate = plate ? 'evidenceImage' : 'plateImage';
    const field = doc[primary + 'Path'] || doc[primary] ? primary : alternate;
    return { relPath: doc[field + 'Path'], expectedHash: doc[field + 'Hash'], legacy: doc[field] };
}

app.post('/api/evidence/verify-bundle', requireAdmin, async (req, res) => {
    try {
        const { bundle, bundle_hash, bundle_sig, signal_proof } = req.body || {};
        if (!bundle || typeof bundle !== 'object' || Array.isArray(bundle)) {
            return res.status(400).json({ integrity_ok: false, reason: 'bundle object is required' });
        }
        const sigRes = verifyEvidenceBundle(bundle, bundle_hash, bundle_sig);
        let signalChainOk = null;
        const proofToCheck = signal_proof || (bundle.signal_entry_hash && bundle.signal_sig ? {
            junction_id: bundle.junction_id,
            seq: bundle.signal_seq,
            phase_color: bundle.signal_phase_color,
            entry_hash: bundle.signal_entry_hash,
            sig: bundle.signal_sig,
        } : null);
        if (proofToCheck && signal_proof && signal_proof.ts_ms !== undefined) {
            const check = await verifySignalProofRemote(signal_proof);
            signalChainOk = check.valid;
        }
        const integrityOk = sigRes.ok && (signalChainOk !== false);
        return res.status(integrityOk ? 200 : 409).json({
            integrity_ok: integrityOk,
            hash_ok: sigRes.hash_ok,
            sig_ok: sigRes.sig_ok,
            signal_chain_ok: signalChainOk,
            reason: !sigRes.ok ? sigRes.reason : (signalChainOk === false ? 'Signal proof verification failed' : 'OK'),
        });
    } catch (error) {
        return res.status(500).json({ integrity_ok: false, reason: error.message });
    }
});

app.get('/api/evidence/:violationId/bundle/verify', requireAdmin, async (req, res) => {
    try {
        const doc = await findViolationDoc(req.params.violationId);
        if (!doc) return res.status(404).json({ detail: 'Violation not found' });

        const tamperedFields = [];
        let plateOk = true;
        let frameOk = true;
        if (doc.plateImagePath) {
            const pFile = readEvidenceFile(doc.plateImagePath, doc.plateImageHash);
            plateOk = Boolean(pFile && pFile.verified);
            if (!plateOk) tamperedFields.push('plate_image');
        }
        if (doc.evidenceImagePath) {
            const fFile = readEvidenceFile(doc.evidenceImagePath, doc.evidenceImageHash);
            frameOk = Boolean(fFile && fFile.verified);
            if (!frameOk) tamperedFields.push('frame_image');
        }

        const bundleCheck = buildEvidenceBundle({
            violation_id: doc.violation_id || String(doc._id),
            numberplate: doc.numberplate,
            violation_type: doc.violationType,
            junction_id: doc.junction_id,
            approach: doc.approach || 'N',
            capture_ts_ms: doc.captureTsMs,
            frame_offset_ms: doc.frameOffsetMs ?? null,
            clock_skew_ms: doc.clockSkewMs,
            signal_state: doc.signal_state,
            signal_verification_status: doc.signalVerificationStatus || 'UNVERIFIED',
            detection_confidence: doc.detectionConfidence ?? null,
            ocr_confidence: doc.ocrConfidence ?? null,
            signal_confidence: doc.signalConfidence ?? null,
            plate_hash: doc.plateImageHash,
            frame_hash: doc.evidenceImageHash,
            signal_proof: doc.signalProof,
        });
        const sigRes = verifyEvidenceBundle(
            bundleCheck.payload,
            doc.evidenceBundleHash,
            doc.evidenceBundleSig
        );
        if (!sigRes.ok && doc.evidenceBundleHash) {
            tamperedFields.push('bundle_signature');
        }

        let signalChainOk = null;
        if (doc.signalProof && doc.signalProof.entry_hash) {
            const check = await verifySignalProofRemote(doc.signalProof);
            signalChainOk = check.status === 'UNKNOWN' ? null : check.valid;
            if (signalChainOk === false) tamperedFields.push('signal_proof');
        }

        const integrityOk = plateOk && frameOk && (!doc.evidenceBundleHash || sigRes.ok) && (signalChainOk !== false);
        return res.json({
            violation_id: doc.violation_id || String(doc._id),
            integrity_ok: integrityOk,
            file_hashes_ok: plateOk && frameOk,
            plate_hash_ok: plateOk,
            frame_hash_ok: frameOk,
            bundle_sig_ok: doc.evidenceBundleHash ? sigRes.ok : null,
            signal_chain_ok: signalChainOk,
            signal_verification_status: doc.signalVerificationStatus || 'UNVERIFIED',
            tampered_fields: tamperedFields,
            bundle_hash: doc.evidenceBundleHash || null,
            bundle: bundleCheck.payload,
        });
    } catch (error) {
        return res.status(500).json({ detail: error.message });
    }
});

app.get('/api/evidence/:violationId/bundle', requireAdmin, async (req, res) => {
    try {
        const doc = await findViolationDoc(req.params.violationId);
        if (!doc) return res.status(404).json({ detail: 'Violation not found' });
        const bundleCheck = buildEvidenceBundle({
            violation_id: doc.violation_id || String(doc._id),
            numberplate: doc.numberplate,
            violation_type: doc.violationType,
            junction_id: doc.junction_id,
            approach: doc.approach || 'N',
            capture_ts_ms: doc.captureTsMs,
            frame_offset_ms: doc.frameOffsetMs ?? null,
            clock_skew_ms: doc.clockSkewMs,
            signal_state: doc.signal_state,
            signal_verification_status: doc.signalVerificationStatus || 'UNVERIFIED',
            detection_confidence: doc.detectionConfidence ?? null,
            ocr_confidence: doc.ocrConfidence ?? null,
            signal_confidence: doc.signalConfidence ?? null,
            plate_hash: doc.plateImageHash,
            frame_hash: doc.evidenceImageHash,
            signal_proof: doc.signalProof,
        });
        return res.json({
            violation_id: doc.violation_id || String(doc._id),
            bundle: bundleCheck.payload,
            bundle_hash: doc.evidenceBundleHash || bundleCheck.bundleHash,
            bundle_sig: doc.evidenceBundleSig || null,
            signal_proof: doc.signalProof || null,
            signal_verification_status: doc.signalVerificationStatus || 'UNVERIFIED',
            has_persisted_bundle: Boolean(doc.evidenceBundleHash && doc.evidenceBundleSig),
        });
    } catch (error) {
        return res.status(500).json({ detail: error.message });
    }
});

app.get('/api/evidence/:violationId/:kind/verify', requireAdmin, async (req, res) => {
    try {
        const doc = await findViolationDoc(req.params.violationId);
        if (!doc) return res.status(404).json({ detail: 'Violation not found' });
        if (req.params.kind === 'video') return res.status(400).json({ detail: 'Video hashes unavailable' });
        const { relPath, expectedHash, legacy } = imageEvidence(doc, req.params.kind);
        if (relPath) {
            const fileObj = readEvidenceFile(relPath, expectedHash);
            if (!fileObj) return res.status(404).json({ detail: 'Evidence file missing from storage', integrity_ok: false });
            return res.json({
                violation_id: doc.violation_id || String(doc._id),
                kind: req.params.kind,
                storage: 'file',
                expected_sha256: expectedHash || null,
                actual_sha256: fileObj.sha256,
                integrity_ok: fileObj.verified,
            });
        }
        const b64 = legacy;
        if (b64) {
            const hash = sha256Hex(Buffer.from(b64, 'base64'));
            return res.json({ violation_id: doc.violation_id || String(doc._id), kind: req.params.kind, storage: 'legacy-base64', actual_sha256: hash, integrity_ok: null });
        }
        return res.json({ violation_id: doc.violation_id || String(doc._id), kind: req.params.kind, storage: 'none', integrity_ok: null });
    } catch (error) {
        return res.status(500).json({ detail: error.message });
    }
});

app.get('/api/evidence/:violationId/:kind/sign', requireAdmin, async (req, res) => {
    const { violationId, kind } = req.params;
    const { exp, sig } = signEvidenceToken(violationId, kind, 300);
    return res.json({ url: `/api/evidence/${encodeURIComponent(violationId)}/${encodeURIComponent(kind)}?exp=${exp}&sig=${sig}`, exp });
});

app.get('/api/evidence/:violationId/:kind', requireAdminOrSignedEvidence, async (req, res) => {
    try {
        const doc = await findViolationDoc(req.params.violationId);
        if (!doc) return res.status(404).json({ detail: 'Violation not found' });

        const kind = req.params.kind;
        if (kind === 'video') {
            if (!doc.videoId) return res.status(404).json({ detail: 'No video clip available' });
            const headers = {};
            if (req.headers.range) headers.Range = req.headers.range;
            const upstream = await axios.get(`http://127.0.0.1:5002/video/${encodeURIComponent(doc.videoId)}`, {
                headers,
                responseType: 'stream',
                validateStatus: () => true
            });
            res.status(upstream.status);
            ['content-type', 'content-length', 'content-range', 'accept-ranges'].forEach((h) => {
                if (upstream.headers[h]) res.setHeader(h, upstream.headers[h]);
            });
            return upstream.data.pipe(res);
        }

        const { relPath, expectedHash, legacy } = imageEvidence(doc, kind);
        if (relPath) {
            const fileObj = readEvidenceFile(relPath, expectedHash);
            if (fileObj) {
                res.setHeader('X-Content-SHA256', fileObj.sha256);
                res.setHeader('X-Evidence-Storage', 'file');
                res.setHeader('X-Evidence-Integrity', fileObj.verified ? 'OK' : 'TAMPERED');
                if (!fileObj.verified) {
                    return res.status(409).json({ detail: 'Evidence integrity check failed (SHA-256 mismatch)' });
                }
                res.setHeader('Content-Type', 'image/jpeg');
                return res.send(fileObj.buffer);
            }
        }

        if (relPath) return res.status(404).json({ detail: 'Evidence file missing from storage' });
        const base64Data = legacy;

        if (base64Data) {
            const buf = Buffer.from(base64Data, 'base64');
            res.setHeader('X-Content-SHA256', sha256Hex(buf));
            res.setHeader('X-Evidence-Storage', 'legacy-base64');
            res.setHeader('Content-Type', 'image/jpeg');
            return res.send(buf);
        }

        // Clean SVG placeholder showing plate text when stored manually without image
        const safePlate = String(doc.numberplate || 'UNKNOWN').replace(/[<>&"]/g, '');
        const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="480" height="200"><rect width="100%" height="100%" fill="#f4f6f8"/><rect x="40" y="45" width="400" height="110" rx="10" fill="#fff" stroke="#1e293b" stroke-width="4"/><text x="240" y="112" font-family="Arial,sans-serif" font-size="34" font-weight="bold" text-anchor="middle" fill="#0f172a">${safePlate}</text></svg>`;
        res.setHeader('Content-Type', 'image/svg+xml');
        return res.send(svg);
    } catch (error) {
        res.status(500).json({ detail: error.message });
    }
});

app.get('/api/export.csv', requireAdmin, async (req, res) => {
    try {
        const mongoQuery = await buildViolationQuery(req.query);
        const docs = await User.find(mongoQuery).sort({ createdAt: -1 }).lean();
        const escapeCsv = (val) => `"${String(val ?? '').replace(/"/g, '""')}"`;
        const rows = [
            ['Violation ID', 'Number Plate', 'Violation Type', 'Review Status', 'Payment Status', 'Fine Amount', 'Timestamp', 'Source', 'Created At'].join(',')
        ];
        for (const d of docs) {
            rows.push([
                escapeCsv(d.violation_id || d._id),
                escapeCsv(d.numberplate),
                escapeCsv(d.violationType),
                escapeCsv(d.review_status),
                escapeCsv(d.payment_status),
                escapeCsv(d.penalty?.fine_amount ?? ''),
                escapeCsv(d.timestamp),
                escapeCsv(d.source),
                escapeCsv(d.createdAt ? new Date(d.createdAt).toISOString() : '')
            ].join(','));
        }
        res.setHeader('Content-Type', 'text/csv');
        res.setHeader('Content-Disposition', 'attachment; filename="echallans.csv"');
        res.send(rows.join('\n'));
    } catch (error) {
        res.status(500).json({ detail: error.message });
    }
});

if (require.main === module) {
    const PORT = Number(process.env.PORT) || 3000;
    app.listen(PORT, () => console.log(`Server running on port ${PORT}`));
}
module.exports = app;
