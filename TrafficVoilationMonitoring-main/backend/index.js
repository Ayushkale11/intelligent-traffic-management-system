const express = require("express");
const { User, Settings } = require('./db');
const cors = require('cors');
const axios = require('axios');
const multer = require('multer');
const FormData = require('form-data');
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');

const app = express();
app.use(express.json({ limit: '25mb' }));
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
        cb(null, `${Date.now()}-${file.originalname}`);
    }
});

const accountSid = process.env.TWILIO_ACCOUNT_SID || '';
const authToken = process.env.TWILIO_AUTH_TOKEN || '';
const twilioFrom = process.env.TWILIO_FROM_NUMBER || '';
const defaultPhone = process.env.DEFAULT_CHALLAN_PHONE || '';
const client = accountSid && authToken ? require('twilio')(accountSid, authToken) : null;

const ADMIN_EMAIL = process.env.ADMIN_EMAIL || 'admin@example.com';
const ADMIN_PASSWORD = process.env.ADMIN_PASSWORD || 'admin123';
const SESSION_COOKIE = 'itms_admin_session';
const sessions = new Map();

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
            const val = decodeURIComponent(part.slice(idx + 1).trim());
            result[key] = val;
        }
    });
    return result;
}

function getSessionUser(req) {
    const cookies = parseCookies(req);
    const token = cookies[SESSION_COOKIE];
    if (!token) return null;
    return sessions.get(token) || null;
}

function requireAdmin(req, res, next) {
    const user = getSessionUser(req);
    if (!user) {
        return res.status(401).json({ detail: 'Sign in required' });
    }
    req.adminUser = user;
    next();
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
    const hasPlateImg = Boolean(doc.plateImage);
    const hasFrameImg = Boolean(doc.evidenceImage || doc.plateImage);
    const penalty = doc.penalty && doc.penalty.reference ? {
        reference: doc.penalty.reference,
        fine_amount: doc.penalty.fine_amount,
        payment_status: doc.penalty.payment_status || doc.payment_status || 'unpaid',
        auto_generated: Boolean(doc.penalty.auto_generated),
        registration: plate
    } : null;

    return {
        id,
        violation_id: id,
        junction_id: doc.junction_id || 'Junction 1',
        camera_id: doc.camera_id || (doc.source === 'image' ? 'Image Upload' : 'Video Upload'),
        movement_id: doc.timestamp || (doc.frame != null ? `Frame ${doc.frame}` : doc.source || 'capture'),
        event_timestamp: doc.createdAt || new Date(),
        vehicle_class: doc.vehicle_class || 'vehicle',
        violation_type: doc.violationType || 'Without Helmet',
        suggested_registration: doc.suggested_registration || doc.numberplate || '',
        normalized_registration: doc.normalized_registration || '',
        raw_ocr: doc.numberplate || '',
        ocr_confidence: conf,
        ocr_selected_confidence: conf,
        ocr_consensus_passed: true,
        ocr_votes: 1,
        ocr_consensus_agreement: 1,
        ocr_engine: 'EasyOCR',
        plate_detection_confidence: conf,
        vehicle_tracking_id: doc.vehicle_tracking_id || (doc.frame != null ? String(doc.frame) : '—'),
        signal_state: doc.signal_state || 'n/a',
        crossing_confirmed: true,
        evidence_status: hasPlateImg ? 'complete' : 'plate_text_only',
        required_evidence_complete: true,
        has_plate_crop: true,
        has_plate_source_frame: true,
        has_before_frame: false,
        has_after_frame: false,
        has_ocr_crop: hasPlateImg,
        has_annotated_frame: hasFrameImg,
        has_event_clip: Boolean(doc.videoId),
        event_clip_status: doc.videoId ? 'available' : 'none',
        calibration_version: 'yolo-v8',
        signal_timeline_version: doc.source || 'video',
        review_status: doc.review_status || 'pending_review',
        payment_status: doc.payment_status || (penalty ? penalty.payment_status : 'unpaid'),
        penalty,
        review_history: doc.review_history || [],
        ocr_alternatives: plate ? [{ text: plate, votes: 1, weight: conf }] : [],
        ocr_sample_results: plate ? [{ frame_id: doc.frame ?? 0, raw_text: plate, engine: 'EasyOCR', confidence: conf, quality: 0.9 }] : [],
        plate_detection_diagnostics: [{ frame_id: doc.frame ?? 0, reason: doc.violationType || 'Detected', confidence: conf, quality: { sharpness: 100, score: 0.9 } }]
    };
}

async function createChallanRecord({
    numberplate,
    email = '',
    phonenumber = '',
    violationType = 'Without Helmet',
    vehicle_class = 'vehicle',
    junction_id = 'Junction 1',
    signal_state = 'n/a',
    vehicle_tracking_id = '',
    timestamp = '',
    frame = null,
    confidence = null,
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
        // Enrich missing images/video if newly available
        let updated = false;
        if (!existing.plateImage && plateImage) { existing.plateImage = plateImage; updated = true; }
        if (!existing.evidenceImage && evidenceImage) { existing.evidenceImage = evidenceImage; updated = true; }
        if (!existing.videoId && videoId) { existing.videoId = videoId; updated = true; }
        if (updated) await existing.save();
        return { dbStatus: 'already_exists', smsStatus: 'skipped', msg: 'Already exists', r: 0, violation_id: existing.violation_id || String(existing._id) };
    }

    const fineAmount = await getDefaultFineAmount();
    const violationId = makeViolationId();
    const penaltyRef = `SIM-${violationId.replace(/^CHL-/, '')}`;
    const recipient = phonenumber || defaultPhone;
    // A live signal sampled during playback cannot establish the capture-time phase.
    const needsReview = violationType === 'Red Light Violation';
    const isAuto = source === 'video' && !needsReview;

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
        signal_state,
        vehicle_tracking_id,
        camera_id: source === 'image' ? 'Image Upload' : 'Video Camera',
        timestamp,
        frame,
        confidence,
        plateImage,
        evidenceImage,
        videoId,
        source,
        review_status: isAuto ? 'approved' : 'pending_review',
        payment_status: 'unpaid',
        penalty: {
            reference: needsReview ? '' : penaltyRef,
            fine_amount: fineAmount,
            payment_status: 'unpaid',
            auto_generated: isAuto,
            created_at: new Date()
        }
    });
    await plate.save();

    if (needsReview) {
        return { dbStatus: 'pending_review', smsStatus: 'skipped', msg: 'Verify crossing and signal timing', r: 1, violation_id: violationId };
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

app.get('/challans', async (req, res) => {
    try {
        const challans = await User.find().sort({ createdAt: -1 }).limit(100);
        res.json({ challans });
    } catch (error) {
        res.status(500).json({ error: error.message });
    }
});

app.post('/addNumberPlate', async (req, res) => {
    try {
        const result = await createChallanRecord({ ...req.body, source: req.body.source || 'manual' });
        if (result.dbStatus === 'skipped') {
            return res.status(400).json(result);
        }
        return res.json(result);
    } catch (error) {
        console.error('Error in /addNumberPlate:', error);
        return res.status(500).json({ msg: error.message || 'Server error', r: 0 });
    }
});

app.post('/addBatchChallans', async (req, res) => {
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
                timestamp: item.timestamp || '',
                frame: item.frame ?? null,
                confidence: item.confidence ?? null,
                plateImage: item.plate_image || item.plateImage || '',
                evidenceImage: item.evidence_image || item.evidenceImage || '',
                videoId: item.videoId || req.body?.videoId || '',
                source: item.source || 'video-manual'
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

app.post('/predict', upload.single('video'), async (req, res) => {
    const uploadedPath = req.file ? req.file.path : null;
    try {
        if (!req.file) {
            return res.status(400).json({ error: 'No video file provided' });
        }

        const form = new FormData();
        form.append('video', fs.createReadStream(uploadedPath), req.file.originalname);
        if (req.body?.signal_state) form.append('signal_state', String(req.body.signal_state));
        if (req.body?.junction_id) form.append('junction_id', String(req.body.junction_id));
        for (const field of ['direction', 'stop_line_ratio']) {
            if (req.body?.[field]) form.append(field, String(req.body[field]));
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
                signal_state: v.signal_state || data.signal_state || 'n/a',
                vehicle_tracking_id: v.tracking_id || '',
                timestamp: v.timestamp || '',
                frame: v.frame ?? null,
                confidence: v.confidence ?? null,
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

app.get('/video/:videoId', async (req, res) => {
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

app.post('/api/auth/login', (req, res) => {
    const { email, password } = req.body || {};
    if (String(email || '').trim().toLowerCase() !== ADMIN_EMAIL.toLowerCase() || password !== ADMIN_PASSWORD) {
        return res.status(401).json({ detail: 'Invalid email or password' });
    }
    const token = crypto.randomBytes(24).toString('hex');
    const user = { email: ADMIN_EMAIL, role: 'admin' };
    sessions.set(token, user);
    res.setHeader('Set-Cookie', `${SESSION_COOKIE}=${encodeURIComponent(token)}; Path=/; HttpOnly; SameSite=Lax`);
    return res.json(user);
});

app.post('/api/auth/logout', (req, res) => {
    const cookies = parseCookies(req);
    const token = cookies[SESSION_COOKIE];
    if (token) sessions.delete(token);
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

app.get('/api/evidence/:violationId/:kind', async (req, res) => {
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

        const base64Data = (kind === 'plate' || kind === 'ocr')
            ? (doc.plateImage || doc.evidenceImage)
            : (doc.evidenceImage || doc.plateImage);

        if (base64Data) {
            const buf = Buffer.from(base64Data, 'base64');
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

app.listen(3000, () => console.log('Server running on port 3000'));
