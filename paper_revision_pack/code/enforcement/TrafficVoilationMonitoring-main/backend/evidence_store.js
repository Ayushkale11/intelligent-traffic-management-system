const crypto = require('crypto');
const fs = require('fs');
const path = require('path');

const EVIDENCE_DIR = path.resolve(
    process.env.EVIDENCE_DIR || path.join(__dirname, 'evidence')
);
// Evidence signatures must survive process restarts. Never silently generate an
// ephemeral key: doing so makes previously issued evidence unverifiable.
const EVIDENCE_SIGN_SECRET = process.env.EVIDENCE_SIGN_SECRET || '';
if (!/^[a-fA-F0-9]{64}$/.test(EVIDENCE_SIGN_SECRET)) {
    throw new Error(
        'EVIDENCE_SIGN_SECRET must be set to exactly 64 hexadecimal characters (32 random bytes). ' +
        'Generate one with: node -e "console.log(require(\'crypto\').randomBytes(32).toString(\'hex\'))"'
    );
}

fs.mkdirSync(EVIDENCE_DIR, { recursive: true });

function safeId(value) {
    return String(value || '').replace(/[^A-Za-z0-9_-]/g, '').slice(0, 64);
}

function sha256Hex(buffer) {
    return crypto.createHash('sha256').update(buffer).digest('hex');
}

function normalizeKind(kind) {
    return kind === 'plate' || kind === 'ocr' ? 'plate' : 'frame';
}

function resolveEvidencePath(violationId, kind) {
    const id = safeId(violationId);
    if (!id) return null;
    const normalized = normalizeKind(kind);
    const dir = path.join(EVIDENCE_DIR, id);
    const full = path.resolve(dir, `${normalized}.jpg`);
    if (!full.startsWith(EVIDENCE_DIR + path.sep)) return null;
    return { dir, full, rel: path.join(id, `${normalized}.jpg`).replace(/\\/g, '/') };
}

function saveBase64Evidence(violationId, kind, base64Data) {
    if (!base64Data) return { path: '', hash: '' };
    const target = resolveEvidencePath(violationId, kind);
    if (!target) return { path: '', hash: '' };
    const cleaned = String(base64Data).replace(/^data:image\/[a-z]+;base64,/i, '');
    const buffer = Buffer.from(cleaned, 'base64');
    if (!buffer.length) return { path: '', hash: '' };
    fs.mkdirSync(target.dir, { recursive: true });
    fs.writeFileSync(target.full, buffer, { flag: 'wx' });
    return {
        path: target.rel,
        hash: sha256Hex(buffer),
    };
}

function readEvidenceFile(relPath, expectedHash = '') {
    if (!relPath) return null;
    const full = path.resolve(EVIDENCE_DIR, relPath);
    if (!full.startsWith(EVIDENCE_DIR + path.sep) || !fs.existsSync(full)) {
        return null;
    }
    const buffer = fs.readFileSync(full);
    const hash = sha256Hex(buffer);
    const verified = Boolean(expectedHash) && hash === expectedHash;
    return { buffer, sha256: hash, verified, storage: 'file' };
}

function signEvidenceToken(violationId, kind, ttlSeconds = 300) {
    const exp = Math.floor(Date.now() / 1000) + ttlSeconds;
    const payload = JSON.stringify([violationId, kind, exp]);
    const sig = crypto.createHmac('sha256', EVIDENCE_SIGN_SECRET).update(payload).digest('hex');
    return { exp, sig };
}

function verifyEvidenceToken(violationId, kind, expStr, sig) {
    if (typeof expStr !== 'string' || !/^\d+$/.test(expStr) ||
        typeof sig !== 'string' || !/^[a-f0-9]{64}$/.test(sig)) return false;
    const exp = parseInt(expStr, 10);
    if (!Number.isFinite(exp) || Math.floor(Date.now() / 1000) >= exp) return false;
    const payload = JSON.stringify([violationId, kind, exp]);
    const expected = crypto.createHmac('sha256', EVIDENCE_SIGN_SECRET).update(payload).digest('hex');
    const a = Buffer.from(String(sig), 'utf8');
    const b = Buffer.from(expected, 'utf8');
    return a.length === b.length && crypto.timingSafeEqual(a, b);
}

function canonicalStringify(value) {
    if (value === null || typeof value !== 'object') {
        return JSON.stringify(value);
    }
    if (Array.isArray(value)) {
        return `[${value.map(canonicalStringify).join(',')}]`;
    }
    const keys = Object.keys(value).sort();
    return `{${keys.map((k) => `${JSON.stringify(k)}:${canonicalStringify(value[k])}`).join(',')}}`;
}

function timingSafeHexEqual(aHex, bHex) {
    if (typeof aHex !== 'string' || typeof bHex !== 'string') return false;
    if (!/^[a-f0-9]{64}$/i.test(aHex) || !/^[a-f0-9]{64}$/i.test(bHex)) return false;
    const a = Buffer.from(aHex.toLowerCase(), 'hex');
    const b = Buffer.from(bHex.toLowerCase(), 'hex');
    return a.length === b.length && crypto.timingSafeEqual(a, b);
}

function buildEvidenceBundle({
    violation_id,
    numberplate,
    violation_type,
    junction_id,
    approach = 'N',
    capture_ts_ms,
    frame_offset_ms = null,
    clock_skew_ms = 250,
    signal_state = 'n/a',
    signal_verification_status = 'UNVERIFIED',
    detection_confidence = null,
    ocr_confidence = null,
    signal_confidence = null,
    plate_hash = '',
    frame_hash = '',
    signal_proof = null,
}) {
    const payload = {
        version: 2,
        violation_id: String(violation_id || ''),
        numberplate: String(numberplate || ''),
        violation_type: String(violation_type || ''),
        junction_id: String(junction_id || ''),
        approach: String(approach || 'N').toUpperCase(),
        capture_ts_ms: Number.isFinite(Number(capture_ts_ms)) ? Number(capture_ts_ms) : null,
        frame_offset_ms: Number.isFinite(Number(frame_offset_ms)) ? Number(frame_offset_ms) : null,
        clock_skew_ms: Number.isFinite(Number(clock_skew_ms)) ? Number(clock_skew_ms) : 250,
        signal_state: String(signal_state || 'n/a'),
        signal_verification_status: String(signal_verification_status || 'UNVERIFIED').toUpperCase(),
        detection_confidence: detection_confidence != null && Number.isFinite(Number(detection_confidence)) ? Number(detection_confidence) : null,
        ocr_confidence: ocr_confidence != null && Number.isFinite(Number(ocr_confidence)) ? Number(ocr_confidence) : null,
        signal_confidence: signal_confidence != null && Number.isFinite(Number(signal_confidence)) ? Number(signal_confidence) : null,
        plate_hash: String(plate_hash || ''),
        frame_hash: String(frame_hash || ''),
        signal_entry_hash: signal_proof?.entry_hash || '',
        signal_seq: typeof signal_proof?.seq === 'number' ? signal_proof.seq : null,
        signal_phase_color: signal_proof?.phase_color || '',
        signal_sig: signal_proof?.sig || '',
    };
    const bundleHash = sha256Hex(Buffer.from(canonicalStringify(payload), 'utf8'));
    const bundleSig = crypto.createHmac('sha256', EVIDENCE_SIGN_SECRET).update(bundleHash).digest('hex');
    return { payload, bundleHash, bundleSig };
}

function verifyEvidenceBundle(payload, expectedHash, expectedSig) {
    if (!payload || typeof payload !== 'object' || Array.isArray(payload) || !expectedHash || !expectedSig) {
        return { ok: false, hash_ok: false, sig_ok: false, reason: 'Missing or malformed bundle fields' };
    }
    if (!/^[a-f0-9]{64}$/i.test(String(expectedHash)) || !/^[a-f0-9]{64}$/i.test(String(expectedSig))) {
        return { ok: false, hash_ok: false, sig_ok: false, reason: 'Invalid hash or signature format' };
    }
    const recomputedHash = sha256Hex(Buffer.from(canonicalStringify(payload), 'utf8'));
    const hashOk = timingSafeHexEqual(recomputedHash, String(expectedHash));
    const recomputedSig = crypto.createHmac('sha256', EVIDENCE_SIGN_SECRET).update(recomputedHash).digest('hex');
    const sigOk = timingSafeHexEqual(String(expectedSig), recomputedSig);
    return {
        ok: hashOk && sigOk,
        hash_ok: hashOk,
        sig_ok: sigOk,
        recomputed_hash: recomputedHash,
        reason: hashOk && sigOk ? 'OK' : (!hashOk ? 'Bundle hash mismatch' : 'Bundle signature mismatch'),
    };
}

module.exports = {
    EVIDENCE_DIR,
    saveBase64Evidence,
    readEvidenceFile,
    sha256Hex,
    timingSafeHexEqual,
    signEvidenceToken,
    verifyEvidenceToken,
    buildEvidenceBundle,
    verifyEvidenceBundle,
};
