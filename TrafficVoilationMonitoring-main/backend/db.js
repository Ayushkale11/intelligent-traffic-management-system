const mongoose = require('mongoose');
const MONGO_URI = process.env.MONGO_URI || 'mongodb://localhost:27017/fine';
mongoose.connect(MONGO_URI)
    .then(() => console.log(`Connected to MongoDB (${MONGO_URI.replace(/\/\/[^@]+@/, '//***@')})`))
    .catch((err) => console.error('MongoDB connection error:', err));

const PenaltySchema = new mongoose.Schema({
    reference: { type: String, default: '' },
    fine_amount: { type: Number, default: 500 },
    payment_status: { type: String, default: 'unpaid' },
    auto_generated: { type: Boolean, default: false },
    created_at: { type: Date, default: Date.now }
}, { _id: false });

const ReviewHistorySchema = new mongoose.Schema({
    action: { type: String, required: true },
    actor_email: { type: String, default: '' },
    created_at: { type: Date, default: Date.now },
    details: { type: mongoose.Schema.Types.Mixed, default: {} }
}, { _id: false });

let UserSchema = new mongoose.Schema({
    violation_id: {
        type: String,
        index: true
    },
    numberplate: {
        type: String,
        required: true,
    },
    suggested_registration: {
        type: String,
        default: ''
    },
    normalized_registration: {
        type: String,
        default: ''
    },
    email: {
        type: String,
        default: ''
    },
    phonenumber: {
        type: String,
        default: ''
    },
    violationType: {
        type: String,
        default: 'Without Helmet'
    },
    vehicle_class: {
        type: String,
        default: 'vehicle'
    },
    camera_id: {
        type: String,
        default: 'CAM-01'
    },
    junction_id: {
        type: String,
        default: 'Junction 1'
    },
    approach: {
        type: String,
        default: 'N'
    },
    signal_state: {
        type: String,
        default: 'n/a'
    },
    signalVerificationStatus: {
        type: String,
        default: 'UNVERIFIED'
    },
    detectionConfidence: {
        type: Number,
        default: null
    },
    ocrConfidence: {
        type: Number,
        default: null
    },
    signalConfidence: {
        type: Number,
        default: null
    },
    evidenceIntegrityStatus: {
        type: String,
        default: 'INCOMPLETE'
    },
    approvalReasons: {
        type: [String],
        default: []
    },
    frameOffsetMs: {
        type: Number,
        default: null
    },
    vehicle_tracking_id: {
        type: String,
        default: ''
    },
    timestamp: {
        type: String,
        default: ''
    },
    frame: {
        type: Number,
        default: null
    },
    confidence: {
        type: Number,
        default: null
    },
    source: {
        type: String,
        default: 'manual'
    },
    plateImage: {
        type: String,
        default: ''
    },
    plateImagePath: {
        type: String,
        default: ''
    },
    plateImageHash: {
        type: String,
        default: ''
    },
    evidenceImage: {
        type: String,
        default: ''
    },
    evidenceImagePath: {
        type: String,
        default: ''
    },
    evidenceImageHash: {
        type: String,
        default: ''
    },
    captureTsMs: {
        type: Number,
        default: null
    },
    clockSkewMs: {
        type: Number,
        default: 250
    },
    signalProof: {
        type: mongoose.Schema.Types.Mixed,
        default: null
    },
    evidenceBundleHash: {
        type: String,
        default: ''
    },
    evidenceBundleSig: {
        type: String,
        default: ''
    },
    videoId: {
        type: String,
        default: ''
    },
    review_status: {
        type: String,
        default: 'pending_review'
    },
    payment_status: {
        type: String,
        default: 'unpaid'
    },
    penalty: {
        type: PenaltySchema,
        default: null
    },
    review_history: {
        type: [ReviewHistorySchema],
        default: []
    },
    createdAt: {
        type: Date,
        default: Date.now
    }
});

let SettingsSchema = new mongoose.Schema({
    key: { type: String, unique: true, required: true },
    amount: { type: Number, default: 500 }
});

let SessionSchema = new mongoose.Schema({
    tokenHash: { type: String, unique: true, required: true, index: true },
    email: { type: String, required: true },
    role: { type: String, default: 'admin' },
    expiresAt: { type: Date, required: true, index: { expires: 0 } }
});

let User = mongoose.model('UserTable', UserSchema, 'fine');
let Settings = mongoose.model('DashboardSettings', SettingsSchema, 'settings');
let Session = mongoose.model('AdminSession', SessionSchema, 'sessions');

module.exports = {
    User,
    Settings,
    Session
};
