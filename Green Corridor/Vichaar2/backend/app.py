import os
import re
import json
import hmac
import hashlib
import secrets
from functools import lru_cache
import copy
import threading
import sys
import math
import time
from flask import Flask, request, jsonify
import requests
from flask_cors import CORS
import numpy as np

if __name__ == "__main__":
    # The benchmark imports app. Reuse the running server and loaded models.
    sys.modules["app"] = sys.modules[__name__]

app = Flask(__name__)
CORS(
    app,
    supports_credentials=True,
    origins=[
        "http://127.0.0.1:5500",
        "http://localhost:5500",
        "http://127.0.0.1:5173",
        "http://localhost:5173",
        "http://127.0.0.1:5174",
        "http://localhost:5174",
    ],
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ENFORCEMENT_API_URL = os.environ.get("ENFORCEMENT_API_URL", "http://127.0.0.1:3000")
OSRM_BASE_URL = os.environ.get("OSRM_BASE_URL", "https://router.project-osrm.org").rstrip("/")
ROUTE_CACHE_TTL_S = 1800.0
CAMERA_DEMAND_TTL_S = 120.0
SIGNAL_TTL_S = 5.0

# ── Driver Auth & Signed Emergency Dispatch Tokens ─────────────────────────
DRIVER_ID = os.environ.get("DRIVER_ID", "driver1")
_RAW_DRIVER_PASSWORD = os.environ.get("DRIVER_PASSWORD")
if not _RAW_DRIVER_PASSWORD:
    if os.environ.get("FLASK_ENV") == "production":
        raise RuntimeError("DRIVER_PASSWORD environment variable is required in production.")
    _RAW_DRIVER_PASSWORD = "1234"
    print("[app] WARNING: Using dev default DRIVER_PASSWORD. Set DRIVER_PASSWORD env var for production.", file=sys.stderr)

_DRIVER_PW_SALT = secrets.token_bytes(16)
_DRIVER_PW_HASH = hashlib.pbkdf2_hmac("sha256", _RAW_DRIVER_PASSWORD.encode("utf-8"), _DRIVER_PW_SALT, 100000)
del _RAW_DRIVER_PASSWORD

DISPATCH_SECRET = (os.environ.get("DISPATCH_SECRET") or secrets.token_hex(32)).encode("utf-8")
DISPATCH_TOKEN_TTL_S = int(os.environ.get("DISPATCH_TOKEN_TTL_S", "900"))
DISPATCH_AUTH_REQUIRED = os.environ.get("FLASK_ENV") == "production" or os.environ.get("DISPATCH_AUTH_REQUIRED", "0").strip().lower() in ("1", "true", "yes")
REQUIRE_DISPATCH_NONCE = os.environ.get("FLASK_ENV") == "production" or os.environ.get("REQUIRE_DISPATCH_NONCE", "0").strip().lower() in ("1", "true", "yes")
DISPATCH_COOKIE = "gc_dispatch_session"
REVOKED_DISPATCH_TOKENS = set()
REPLAY_WINDOW_S = int(os.environ.get("REPLAY_WINDOW_S", "60"))
REPLAY_CACHE_MAX = int(os.environ.get("REPLAY_CACHE_MAX", "10000"))
# Bounded in-memory replay cache: nonce -> seen_at_epoch_s.
# Eviction: expired entries (> REPLAY_WINDOW_S old) are pruned before each check;
# if still at REPLAY_CACHE_MAX, the oldest inserted key (FIFO) is evicted.
# Limitation: in-memory only — lost on process restart (mitigated by REPLAY_WINDOW_S).
REPLAY_CACHE = {}


def _verify_driver_password(candidate):
    candidate_hash = hashlib.pbkdf2_hmac("sha256", str(candidate or "").encode("utf-8"), _DRIVER_PW_SALT, 100000)
    return hmac.compare_digest(candidate_hash, _DRIVER_PW_HASH)


def issue_dispatch_token(driver_id, role="driver", ttl_s=DISPATCH_TOKEN_TTL_S):
    """Create an HMAC-SHA256 signed emergency dispatch token."""
    exp = int(time.time()) + int(ttl_s)
    jti = secrets.token_hex(8)
    payload = f"{driver_id}|{role}|{exp}|{jti}"
    sig = hmac.new(DISPATCH_SECRET, payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}|{sig}", exp


def verify_dispatch_token(token):
    """Verify HMAC signature, expiry, and revocation. Return claims dict or None."""
    if not token or token in REVOKED_DISPATCH_TOKENS:
        return None
    parts = str(token).split("|")
    if len(parts) != 5:
        return None
    driver_id, role, exp_str, jti, sig = parts
    payload = f"{driver_id}|{role}|{exp_str}|{jti}"
    expected = hmac.new(DISPATCH_SECRET, payload.encode("utf-8"), hashlib.sha256).hexdigest()
    if not sig.isascii() or not hmac.compare_digest(sig, expected):
        return None
    try:
        exp = int(exp_str)
    except ValueError:
        return None
    if time.time() >= exp:
        return None
    return {"driver_id": driver_id, "role": role, "exp": exp, "jti": jti}


def _extract_request_dispatch_token(data=None):
    auth = request.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    if isinstance(data, dict) and data.get("dispatch_token"):
        return str(data["dispatch_token"]).strip()
    cookie = request.cookies.get(DISPATCH_COOKIE)
    if cookie:
        return cookie.strip()
    return None
PPO_MODEL_PATH = os.path.join(BASE_DIR, "models", "ppo_v2.zip")
PPO_V3_MODEL_PATH = (
    os.path.join(BASE_DIR, "models", "ppo_v3.zip")
    if os.path.exists(os.path.join(BASE_DIR, "models", "ppo_v3.zip"))
    else os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(BASE_DIR))), "sumo_ppo", "sumo_v3_multi_junction", "results", "models", "ppo_v3.zip")
)
POLICY_MODES = ("density_fair", "actuated", "max_pressure", "ppo", "ppo_v3", "fixed_time")
FIXED_TIME_GREEN_S = 15.0

# ── Fair, Density-Based 4-Approach Signal Timing Configuration ─────────────
APPROACHES = ("N", "S", "E", "W")
APPROACH_LABELS = {
    "N": "North",
    "S": "South",
    "E": "East",
    "W": "West",
}
APPROACH_TO_ACTION = {
    "N": 0,
    "S": 1,
    "E": 2,
    "W": 3,
}

# Configurable timing and fairness parameters (durations in seconds)
SIGNAL_CONFIG = {
    "min_green_s": 6.0,            # minimum green turn duration
    "max_green_s": 30.0,           # maximum green turn duration
    "max_wait_s": 45.0,            # max red wait before starvation fairness priority triggers
    "queue_weight": 1.0,           # demand rank weight per queued vehicle
    "wait_weight": 0.15,           # demand rank weight per second waited
    "saturation_queue": 25.0,      # queue size that scales up to max_green_s
    "low_demand_queue": 1.0,       # nearly empty threshold capped at min_green_s
    "skip_empty_approaches": True, # skip 0-queue approaches when others have traffic
    "early_gap_out": True,         # end active phase early after min_green_s once queue empties
    "default_dt_s": 1.0,           # fallback tick interval when dt_s is not supplied
    "yellow_s": 3.0,               # mandatory yellow clearance duration before switching off green
    "all_red_s": 2.0,              # mandatory all-red clearance before energizing a conflicting green
    "enable_clearance": True,      # enforce yellow -> all-red safety interlock on phase changes
    "recovery_duration_s": 12.0,   # post-corridor recovery window favoring starved cross-streets
    "spillback_threshold": 0.90,   # downstream occupancy (0..1) above which an approach is gated red
    "failsafe_fixed_green_s": 15.0,# local fallback cycle when a live camera feed expires/fails
}

# Route cache & safety audit log
ROUTE_CACHE = {}
SAFETY_EVENTS = []
MMU_FAULT_COUNT = 0

# Per-junction live controller state (keyed by junction id)
JUNCTION_CONTROLLERS = {}
NORMAL_CONTROLLERS = {}
CORRIDOR_QUEUES = {}
TICK_LOCK = threading.RLock()

# Live camera-derived demand per junction (pushed by VD/camera_demand.py or /analyze_demand)
CAMERA_DEMAND_STORE = {}

# Latest signal decisions per junction (queried by TrafficVoilationMonitoring for signal-aware enforcement)
LATEST_JUNCTION_SIGNALS = {}

# Tamper-evident HMAC-SHA256 hash-chained signal-phase audit log per junction
_HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_RAW_SIGNAL_AUDIT_SECRET = os.environ.get("SIGNAL_AUDIT_SECRET", "")
if _RAW_SIGNAL_AUDIT_SECRET:
    if not _HEX64_RE.fullmatch(_RAW_SIGNAL_AUDIT_SECRET):
        raise RuntimeError(
            "SIGNAL_AUDIT_SECRET must be exactly 64 hexadecimal characters (32 random bytes)."
        )
    SIGNAL_AUDIT_SECRET = bytes.fromhex(_RAW_SIGNAL_AUDIT_SECRET)
elif os.environ.get("FLASK_ENV") == "production":
    raise RuntimeError(
        "SIGNAL_AUDIT_SECRET (64 hexadecimal characters) is required in production."
    )
else:
    print("[app] WARNING: Using dev fallback SIGNAL_AUDIT_SECRET. Set a persistent 64-hex SIGNAL_AUDIT_SECRET for production.", file=sys.stderr)
    SIGNAL_AUDIT_SECRET = DISPATCH_SECRET
del _RAW_SIGNAL_AUDIT_SECRET
SIGNAL_AUDIT_MAX_ENTRIES = max(50, int(os.environ.get("SIGNAL_AUDIT_MAX_ENTRIES", "5000")))
SIGNAL_AUDIT_DB_PATH = os.environ.get("SIGNAL_AUDIT_DB_PATH") or os.path.join(BASE_DIR, "data", "signal_audit.db")
SIGNAL_AUDIT_CHECKPOINT_PATH = os.environ.get("SIGNAL_AUDIT_CHECKPOINT_PATH") or None
GENESIS_HASH = "0" * 64
SIGNAL_AUDIT_LOGS = {}

from signal_audit_store import SQLiteSignalAuditStore  # noqa: E402


def _sign_audit_meta(junction_id, next_seq, anchor_seq, anchor_hash, head_entry_hash):
    payload = {
        "anchor_hash": str(anchor_hash),
        "anchor_seq": int(anchor_seq),
        "head_entry_hash": str(head_entry_hash),
        "junction_id": str(junction_id),
        "next_seq": int(next_seq),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hmac.new(SIGNAL_AUDIT_SECRET, raw, hashlib.sha256).hexdigest()


SIGNAL_AUDIT_STORE = SQLiteSignalAuditStore(
    SIGNAL_AUDIT_DB_PATH,
    max_entries=SIGNAL_AUDIT_MAX_ENTRIES,
    sign_meta_fn=_sign_audit_meta,
    checkpoint_path=SIGNAL_AUDIT_CHECKPOINT_PATH,
)


def _restore_signal_audit_logs():
    global SIGNAL_AUDIT_LOGS
    chains, err = SIGNAL_AUDIT_STORE.load_all()
    if err:
        print(f"[app] ERROR: Persistent signal audit store failed integrity check: {err}", file=sys.stderr)
        SIGNAL_AUDIT_LOGS = {}
        return
    SIGNAL_AUDIT_LOGS = chains or {}


_restore_signal_audit_logs()


def _reinit_signal_audit_store(db_path, max_entries=None, checkpoint_path=None):
    """Switch active persistent audit store (used by isolated tests and restarts)."""
    global SIGNAL_AUDIT_DB_PATH, SIGNAL_AUDIT_CHECKPOINT_PATH, SIGNAL_AUDIT_STORE
    if "SIGNAL_AUDIT_STORE" in globals() and hasattr(SIGNAL_AUDIT_STORE, "close"):
        SIGNAL_AUDIT_STORE.close()
    SIGNAL_AUDIT_DB_PATH = db_path
    SIGNAL_AUDIT_CHECKPOINT_PATH = checkpoint_path
    _VERIFIED_CHAIN_CACHE.clear()
    SIGNAL_AUDIT_STORE = SQLiteSignalAuditStore(
        db_path,
        max_entries=SIGNAL_AUDIT_MAX_ENTRIES if max_entries is None else max_entries,
        sign_meta_fn=_sign_audit_meta,
        checkpoint_path=checkpoint_path,
    )
    _restore_signal_audit_logs()
    return SIGNAL_AUDIT_STORE


# Cache of verified persistent SQLite chains:
#   (db_path, junction_id) -> (file_sig, verified_at_monotonic_s, result_dict)
# What invalidates the cache:
#   1. Any in-process append_signal_audit() or _reinit_signal_audit_store().
#   2. Any change in (st_size, st_mtime_ns) of db, db-wal, or checkpoint_path
#      (catches out-of-process SQLite writes, row deletions, DB snapshot swaps).
#   3. Any mismatch in head_hash against in-memory SIGNAL_AUDIT_LOGS.
#   4. Expiry after VERIFY_CACHE_TTL_S (5.0 s) as defense-in-depth against
#      out-of-process same-size overwrites on coarse-timestamp filesystems.
# Direct verify_signal_chain() calls default to use_cache=False (always full walk).
VERIFY_CACHE_TTL_S = float(os.environ.get("VERIFY_CACHE_TTL_S", "5.0"))
_VERIFIED_CHAIN_CACHE = {}


def _audit_files_sig(db_path, checkpoint_path=None):
    """
    Lightweight cross-process invalidation signature (zero persistent handles):
    - stat (st_size, st_mtime_ns) of db, db-wal, and optional external checkpoint
    - SIGNAL_AUDIT_STORE.read_change_token(): SHA-256 hash of the 128-byte
      SQLite DB header (including file change counter) and the head/tail of
      the WAL file (128 B head + last 4,096 B tail), catching same-size or
      preserved-mtime out-of-process updates immediately.
    Note: This is a cache-invalidation heuristic, NOT a security boundary;
    violation approval and evidence-bundle lookups pass use_cache=False.
    """
    paths = [db_path, f"{db_path}-wal"]
    if checkpoint_path:
        paths.append(checkpoint_path)
    out = []
    for p in paths:
        try:
            st = os.stat(p)
            out.append((p, st.st_size, st.st_mtime_ns))
        except OSError:
            out.append((p, None, None))
    if "SIGNAL_AUDIT_STORE" in globals() and hasattr(SIGNAL_AUDIT_STORE, "read_change_token"):
        out.append(("sqlite_token", SIGNAL_AUDIT_STORE.read_change_token()))
    return tuple(out)


def _canonical_audit_bytes(payload):
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _sign_audit_hash(entry_hash):
    return hmac.new(SIGNAL_AUDIT_SECRET, str(entry_hash).encode("utf-8"), hashlib.sha256).hexdigest()


def _signal_color_for_approach(entry, approach):
    green_set = set(entry.get("green_approaches") or [])
    yellow_set = set(entry.get("yellow_approaches") or [])
    phase_color = entry.get("phase_color", "GREEN")
    if approach in green_set:
        return "GREEN"
    if approach in yellow_set:
        return "YELLOW"
    if phase_color == "ALL_RED":
        return "ALL_RED"
    return "RED"


def append_signal_audit(
    junction_id,
    phase_color,
    green_approaches,
    yellow_approaches,
    mode,
    mmu_ok=True,
    ts_ms=None,
    audit_store=None,
):
    """Append a hash-chained, HMAC-signed entry when a junction's displayed phase changes."""
    j_key = str(junction_id)
    now_ms = int(time.time() * 1000) if ts_ms is None else int(ts_ms)
    green_sorted = sorted(str(a) for a in (green_approaches or []))
    yellow_sorted = sorted(str(a) for a in (yellow_approaches or []))
    state_sig = (str(phase_color), tuple(green_sorted), tuple(yellow_sorted), str(mode), bool(mmu_ok))

    def _build_entry(seq, prev_hash, last_ts_ms=None):
        # Sample wall-clock time INSIDE the atomic write lock so concurrent
        # appends always produce strictly non-decreasing timestamps.
        if ts_ms is None:
            entry_ts_ms = int(time.time() * 1000)
            if last_ts_ms is not None and entry_ts_ms < int(last_ts_ms):
                entry_ts_ms = int(last_ts_ms)
        else:
            entry_ts_ms = int(ts_ms)
        payload = {
            "junction_id": j_key,
            "seq": seq,
            "ts_ms": entry_ts_ms,
            "phase_color": str(phase_color),
            "green_approaches": green_sorted,
            "yellow_approaches": yellow_sorted,
            "mode": str(mode),
            "mmu_ok": bool(mmu_ok),
            "prev_hash": prev_hash,
        }
        entry_hash = hashlib.sha256(_canonical_audit_bytes(payload)).hexdigest()
        return {**payload, "entry_hash": entry_hash, "sig": _sign_audit_hash(entry_hash)}

    # Live server path: persist atomically to append-only SQLite store.
    if audit_store is None:
        entry = SIGNAL_AUDIT_STORE.append_atomic(
            j_key, state_sig, _build_entry, max_entries=SIGNAL_AUDIT_MAX_ENTRIES
        )
        _VERIFIED_CHAIN_CACHE.pop((SIGNAL_AUDIT_STORE.db_path, j_key), None)
        chain, err = SIGNAL_AUDIT_STORE.load_junction(j_key)
        if not err and chain is not None:
            SIGNAL_AUDIT_LOGS[j_key] = chain
        return entry

    # Explicit dict path (pure in-memory unit tests / benchmarks).
    chain = audit_store.get(j_key)
    if chain is None:
        chain = {"anchor_hash": GENESIS_HASH, "anchor_seq": 0, "next_seq": 0, "entries": [], "last_state_sig": None}
        audit_store[j_key] = chain

    if chain["entries"] and chain["last_state_sig"] == state_sig:
        return chain["entries"][-1]

    prev_hash = chain["entries"][-1]["entry_hash"] if chain["entries"] else chain["anchor_hash"]
    last_ts = int(chain["entries"][-1]["ts_ms"]) if chain["entries"] else None
    seq = chain["next_seq"]
    entry = _build_entry(seq, prev_hash, last_ts)

    chain["entries"].append(entry)
    chain["next_seq"] = seq + 1
    chain["last_state_sig"] = state_sig
    if len(chain["entries"]) > SIGNAL_AUDIT_MAX_ENTRIES:
        dropped = chain["entries"].pop(0)
        chain["anchor_hash"] = dropped["entry_hash"]
        chain["anchor_seq"] = int(dropped["seq"]) + 1
    return entry


def verify_signal_entry(entry, expected_junction_id=None):
    """Verify schema, junction binding, hash, and HMAC-SHA256 signature of a single audit entry."""
    if not isinstance(entry, dict):
        return False, "Entry must be an object"
    required = ("junction_id", "seq", "ts_ms", "phase_color", "green_approaches", "yellow_approaches", "mode", "mmu_ok", "prev_hash", "entry_hash", "sig")
    if any(k not in entry for k in required):
        return False, "Missing required audit entry field"
    if not isinstance(entry["green_approaches"], list) or not isinstance(entry["yellow_approaches"], list):
        return False, "Approach lists must be arrays"
    try:
        seq = int(entry["seq"])
        ts_ms = int(entry["ts_ms"])
    except (TypeError, ValueError):
        return False, "Invalid seq or ts_ms"
    if seq < 0 or ts_ms < 0:
        return False, "Negative seq or ts_ms"
    if expected_junction_id is not None and str(entry["junction_id"]) != str(expected_junction_id):
        return False, "Junction ID mismatch"
    payload = {
        "junction_id": str(entry["junction_id"]),
        "seq": seq,
        "ts_ms": ts_ms,
        "phase_color": str(entry["phase_color"]),
        "green_approaches": sorted(str(a) for a in entry["green_approaches"]),
        "yellow_approaches": sorted(str(a) for a in entry["yellow_approaches"]),
        "mode": str(entry["mode"]),
        "mmu_ok": bool(entry["mmu_ok"]),
        "prev_hash": str(entry["prev_hash"]),
    }
    expected_hash = hashlib.sha256(_canonical_audit_bytes(payload)).hexdigest()
    if not hmac.compare_digest(str(entry["entry_hash"]), expected_hash):
        return False, "Entry hash mismatch"
    expected_sig = _sign_audit_hash(expected_hash)
    if not hmac.compare_digest(str(entry["sig"]), expected_sig):
        return False, "Entry HMAC signature mismatch"
    return True, "OK"


def _get_chain_for_read(junction_id, audit_store=None):
    """Fetch chain from explicit dict (tests) or persistent SQLite (cached when DB files unchanged)."""
    j_key = str(junction_id)
    if audit_store is not None:
        return audit_store.get(j_key), None
    if SIGNAL_AUDIT_STORE.corrupt:
        return None, SIGNAL_AUDIT_STORE.corrupt_reason
    cache_key = (SIGNAL_AUDIT_STORE.db_path, j_key)
    cur_sig = _audit_files_sig(SIGNAL_AUDIT_STORE.db_path, SIGNAL_AUDIT_STORE.checkpoint_path)
    cached = _VERIFIED_CHAIN_CACHE.get(cache_key)
    mem = SIGNAL_AUDIT_LOGS.get(j_key)
    if cached is not None and cached[0] == cur_sig and (time.monotonic() - cached[1]) <= VERIFY_CACHE_TTL_S and mem is not None:
        # Ensure in-memory copy was not tampered with directly since verification
        if mem.get("entries") and mem["entries"][-1].get("entry_hash") == cached[2].get("head_hash"):
            return mem, None
    # Full reload from SQLite whenever file stat changed or cache missed
    persisted, err = SIGNAL_AUDIT_STORE.load_junction(j_key)
    if err:
        _VERIFIED_CHAIN_CACHE.pop(cache_key, None)
        return None, err
    if (
        mem is not None
        and persisted is not None
        and len(mem.get("entries", [])) == len(persisted.get("entries", []))
        and mem.get("entries") != persisted.get("entries")
    ):
        _VERIFIED_CHAIN_CACHE.pop(cache_key, None)
        # If SQLite itself changed since last verified sig, ALWAYS verify `persisted`
        # so an out-of-process DB tamper can never be masked by an older valid `mem` copy.
        if cached is not None and cached[0] != cur_sig:
            SIGNAL_AUDIT_LOGS[j_key] = persisted
            return persisted, None
        return mem, None
    if persisted is not None:
        SIGNAL_AUDIT_LOGS[j_key] = persisted
        return persisted, None
    return mem, None


def verify_signal_chain(junction_id, audit_store=None, use_cache=False):
    """Walk a junction's audit log verifying storage integrity, seq continuity, timestamp monotonicity, prev_hash, hashes, and HMACs."""
    j_key = str(junction_id)
    if use_cache and audit_store is None and not SIGNAL_AUDIT_STORE.corrupt:
        cache_key = (SIGNAL_AUDIT_STORE.db_path, j_key)
        cur_sig = _audit_files_sig(SIGNAL_AUDIT_STORE.db_path, SIGNAL_AUDIT_STORE.checkpoint_path)
        cached = _VERIFIED_CHAIN_CACHE.get(cache_key)
        mem = SIGNAL_AUDIT_LOGS.get(j_key)
        if cached is not None and cached[0] == cur_sig and (time.monotonic() - cached[1]) <= VERIFY_CACHE_TTL_S and cached[2].get("chain_valid"):
            if mem is not None and mem.get("entries") and mem["entries"][-1].get("entry_hash") == cached[2].get("head_hash"):
                # Fast path: DB/WAL/checkpoint files unchanged, TTL unexpired, memory intact.
                return dict(cached[2])
    chain, storage_err = _get_chain_for_read(j_key, audit_store=audit_store)
    if storage_err:
        return {
            "junction_id": j_key,
            "chain_valid": False,
            "entry_count": 0,
            "anchor_seq": 0,
            "head_hash": None,
            "broken_seq": None,
            "reason": f"storage_corrupted: {storage_err}",
        }
    if not chain or not chain["entries"]:
        return {"junction_id": j_key, "chain_valid": True, "entry_count": 0, "anchor_seq": int(chain.get("anchor_seq", 0)) if chain else 0, "head_hash": GENESIS_HASH, "broken_seq": None, "reason": "empty"}

    expected_prev = chain["anchor_hash"]
    expected_seq = int(chain.get("anchor_seq", 0))
    prev_ts_ms = None
    seen_seqs = set()
    for entry in chain["entries"]:
        seq = entry.get("seq")
        if not isinstance(seq, int) or isinstance(seq, bool):
            return {"junction_id": j_key, "chain_valid": False, "entry_count": len(chain["entries"]),
                    "head_hash": chain["entries"][-1].get("entry_hash"), "broken_seq": seq, "reason": "invalid sequence type"}
        if seq in seen_seqs:
            return {"junction_id": j_key, "chain_valid": False, "entry_count": len(chain["entries"]),
                    "head_hash": chain["entries"][-1].get("entry_hash"), "broken_seq": seq, "reason": "duplicate sequence number"}
        if seq != expected_seq:
            return {"junction_id": j_key, "chain_valid": False, "entry_count": len(chain["entries"]),
                    "head_hash": chain["entries"][-1].get("entry_hash"), "broken_seq": seq, "reason": "sequence discontinuity"}
        if entry.get("prev_hash") != expected_prev:
            return {
                "junction_id": j_key,
                "chain_valid": False,
                "entry_count": len(chain["entries"]),
                "head_hash": chain["entries"][-1]["entry_hash"],
                "broken_seq": seq,
                "reason": "prev_hash linkage mismatch",
            }
        ok, reason = verify_signal_entry(entry, expected_junction_id=j_key)
        if not ok:
            return {
                "junction_id": j_key,
                "chain_valid": False,
                "entry_count": len(chain["entries"]),
                "head_hash": chain["entries"][-1]["entry_hash"],
                "broken_seq": seq,
                "reason": reason,
            }
        if prev_ts_ms is not None and int(entry["ts_ms"]) < prev_ts_ms:
            return {
                "junction_id": j_key,
                "chain_valid": False,
                "entry_count": len(chain["entries"]),
                "head_hash": chain["entries"][-1]["entry_hash"],
                "broken_seq": seq,
                "reason": "timestamp regression",
            }
        seen_seqs.add(seq)
        expected_seq += 1
        prev_ts_ms = int(entry["ts_ms"])
        expected_prev = entry["entry_hash"]

    # Tail-truncation detection: verify last retained entry matches meta.next_seq - 1
    head_entry = chain["entries"][-1]
    head_seq = int(head_entry["seq"])
    head_hash = head_entry["entry_hash"]
    if "next_seq" in chain and head_seq != int(chain["next_seq"]) - 1:
        return {
            "junction_id": j_key,
            "chain_valid": False,
            "entry_count": len(chain["entries"]),
            "anchor_seq": int(chain.get("anchor_seq", 0)),
            "head_hash": head_hash,
            "broken_seq": int(chain["next_seq"]) - 1,
            "reason": "tail truncation detected",
        }

    # Tamper-evident metadata HMAC check (persistent SQLite path)
    if audit_store is None and "meta_sig" in chain:
        expected_meta_sig = _sign_audit_meta(
            j_key,
            int(chain["next_seq"]),
            int(chain.get("anchor_seq", 0)),
            str(chain.get("anchor_hash", GENESIS_HASH)),
            str(head_hash),
        )
        meta_sig = chain.get("meta_sig")
        if not meta_sig or not hmac.compare_digest(str(meta_sig), expected_meta_sig):
            return {
                "junction_id": j_key,
                "chain_valid": False,
                "entry_count": len(chain["entries"]),
                "anchor_seq": int(chain.get("anchor_seq", 0)),
                "head_hash": head_hash,
                "broken_seq": head_seq,
                "reason": "meta signature mismatch",
            }

    # Optional external signed checkpoint check (detects full SQLite rollback)
    if audit_store is None and SIGNAL_AUDIT_STORE.checkpoint_path:
        cp = SIGNAL_AUDIT_STORE.read_external_checkpoint(j_key)
        if cp is not None:
            if cp.get("_corrupt"):
                return {
                    "junction_id": j_key,
                    "chain_valid": False,
                    "entry_count": len(chain["entries"]),
                    "anchor_seq": int(chain.get("anchor_seq", 0)),
                    "head_hash": head_hash,
                    "broken_seq": head_seq,
                    "reason": "external checkpoint corrupted",
                }
            expected_cp_sig = _sign_audit_meta(
                cp.get("junction_id"),
                cp.get("next_seq", -1),
                cp.get("anchor_seq", -1),
                cp.get("anchor_hash", ""),
                cp.get("entry_hash", ""),
            )
            if not cp.get("sig") or not hmac.compare_digest(str(cp.get("sig")), expected_cp_sig):
                return {
                    "junction_id": j_key,
                    "chain_valid": False,
                    "entry_count": len(chain["entries"]),
                    "anchor_seq": int(chain.get("anchor_seq", 0)),
                    "head_hash": head_hash,
                    "broken_seq": head_seq,
                    "reason": "external checkpoint signature mismatch",
                }
            if head_seq < int(cp.get("seq", 0)) or (
                head_seq == int(cp.get("seq", 0)) and head_hash != cp.get("entry_hash")
            ):
                return {
                    "junction_id": j_key,
                    "chain_valid": False,
                    "entry_count": len(chain["entries"]),
                    "anchor_seq": int(chain.get("anchor_seq", 0)),
                    "head_hash": head_hash,
                    "broken_seq": head_seq,
                    "reason": "rollback detected against external checkpoint",
                }

    result = {
        "junction_id": j_key,
        "chain_valid": True,
        "entry_count": len(chain["entries"]),
        "anchor_seq": int(chain.get("anchor_seq", 0)),
        "head_hash": head_hash,
        "broken_seq": None,
        "reason": "OK",
    }
    if audit_store is None and not SIGNAL_AUDIT_STORE.corrupt:
        cache_key = (SIGNAL_AUDIT_STORE.db_path, j_key)
        cur_sig = _audit_files_sig(SIGNAL_AUDIT_STORE.db_path, SIGNAL_AUDIT_STORE.checkpoint_path)
        _VERIFIED_CHAIN_CACHE[cache_key] = (cur_sig, time.monotonic(), dict(result))
    return result


def lookup_signal_at_time(junction_id, at_ts_ms, approach="N", skew_ms=250, max_stale_ms=None, audit_store=None, use_cache=True):
    """Resolve the signed signal entry active at `at_ts_ms`, failing closed on missing, stale, tampered, or ambiguous history."""
    j_key = str(junction_id)
    target_ms = int(at_ts_ms)
    skew = max(0, int(skew_ms))
    chain, storage_err = _get_chain_for_read(j_key, audit_store=audit_store)
    if storage_err:
        return {
            "junction_id": j_key,
            "approach": approach,
            "at_ts_ms": target_ms,
            "skew_ms": skew,
            "raw_signal_state": "UNKNOWN",
            "signal_state": "UNKNOWN",
            "verification_status": "INVALID",
            "reason": f"storage_corrupted: {storage_err}",
            "ambiguous_transition": False,
            "proof": None,
        }
    if not chain or not chain["entries"]:
        return None

    # Never trust a corrupted, truncated, duplicated, or reordered chain for historical enforcement.
    chain_check = verify_signal_chain(j_key, audit_store=audit_store, use_cache=use_cache)
    if not chain_check["chain_valid"]:
        return {
            "junction_id": j_key,
            "approach": approach,
            "at_ts_ms": target_ms,
            "skew_ms": skew,
            "raw_signal_state": "UNKNOWN",
            "signal_state": "UNKNOWN",
            "verification_status": "INVALID",
            "reason": f"chain_invalid: {chain_check['reason']}",
            "ambiguous_transition": False,
            "proof": None,
        }

    entries = chain["entries"]
    first_entry = entries[0]
    if target_ms < int(first_entry["ts_ms"]):
        return {
            "junction_id": j_key,
            "approach": approach,
            "at_ts_ms": target_ms,
            "skew_ms": skew,
            "raw_signal_state": "UNKNOWN",
            "signal_state": "UNKNOWN",
            "verification_status": "UNKNOWN",
            "reason": "before_retained_history",
            "ambiguous_transition": False,
            "proof": None,
        }

    if max_stale_ms is not None and target_ms > int(entries[-1]["ts_ms"]) + max(0, int(max_stale_ms)):
        return {
            "junction_id": j_key,
            "approach": approach,
            "at_ts_ms": target_ms,
            "skew_ms": skew,
            "raw_signal_state": "UNKNOWN",
            "signal_state": "UNKNOWN",
            "verification_status": "UNKNOWN",
            "reason": "after_retained_history_stale",
            "ambiguous_transition": False,
            "proof": None,
        }

    active_entry = None
    for entry in entries:
        if entry["ts_ms"] <= target_ms:
            active_entry = entry
        else:
            break
    if active_entry is None:
        return None

    # If transition entry e_i occurred inside [target-skew, target+skew], true capture
    # time could fall on either side of e_i (predecessor e_{i-1} or e_i).
    colors_in_window = {_signal_color_for_approach(active_entry, approach)}
    for idx, entry in enumerate(entries):
        if abs(entry["ts_ms"] - target_ms) <= skew:
            colors_in_window.add(_signal_color_for_approach(entry, approach))
            if idx > 0:
                colors_in_window.add(_signal_color_for_approach(entries[idx - 1], approach))
    raw_color = _signal_color_for_approach(active_entry, approach)
    ambiguous = len(colors_in_window) > 1
    return {
        "junction_id": j_key,
        "approach": approach,
        "at_ts_ms": target_ms,
        "skew_ms": skew,
        "raw_signal_state": raw_color,
        "signal_state": "AMBIGUOUS_TRANSITION" if ambiguous else raw_color,
        "verification_status": "AMBIGUOUS" if ambiguous else "VERIFIED",
        "reason": "transition_within_clock_skew" if ambiguous else "OK",
        "ambiguous_transition": ambiguous,
        "proof": active_entry,
    }

# Active normal-mode signal controller ("density_fair", "ppo", "ppo_v3", or "fixed_time")
ACTIVE_POLICY_MODE = "density_fair"
_PPO_MODEL = None
_PPO_LOAD_ATTEMPTED = False
_PPO_V3_MODEL = None
_PPO_V3_LOAD_ATTEMPTED = False


def _load_sb3_ppo(path):
    if not os.path.exists(path):
        return None
    try:
        from stable_baselines3 import PPO
        return PPO.load(path, device="cpu")
    except Exception as exc:
        print(f"[app] PPO model unavailable at {path} ({exc}); falling back when requested.", file=sys.stderr)
        return None


def get_ppo_model():
    """Lazily load ppo_v2.zip if stable_baselines3 is available."""
    global _PPO_MODEL, _PPO_LOAD_ATTEMPTED
    if not _PPO_LOAD_ATTEMPTED:
        _PPO_LOAD_ATTEMPTED = True
        _PPO_MODEL = _load_sb3_ppo(PPO_MODEL_PATH)
    return _PPO_MODEL


def get_ppo_v3_model():
    """Lazily load multi-junction ppo_v3.zip if stable_baselines3 is available."""
    global _PPO_V3_MODEL, _PPO_V3_LOAD_ATTEMPTED
    if not _PPO_V3_LOAD_ATTEMPTED:
        _PPO_V3_LOAD_ATTEMPTED = True
        _PPO_V3_MODEL = _load_sb3_ppo(PPO_V3_MODEL_PATH)
    return _PPO_V3_MODEL

# ── Green Corridor proximity thresholds (metres) ──────────────────────────
AMBULANCE_WAVE_M  = 450   # green-wave pre-emption zone ahead of ambulance
AMBULANCE_CLOSE_M = 180   # flush queue ahead of ambulance (rule override)
AMBULANCE_AT_M    = 50    # hard green lock at junction
PASSED_RELEASE_M  = 25    # release junction to normal scheduling once >25m behind ambulance
ROUTE_CORRIDOR_M = 40.0   # junctions must sit within this distance of the remaining route
PREEMPT_ETA_S = 14.0      # request a green override about 12–15 seconds before arrival

ACTION_NAMES = {
    0: "NS_STRAIGHT",
    1: "NS_LEFT",
    2: "EW_STRAIGHT",
    3: "EW_LEFT",
}


def haversine(lat1, lng1, lat2, lng2):
    """Great-circle distance in metres."""
    R = 6371000.0
    phi1, phi2 = np.radians(lat1), np.radians(lat2)
    dphi = np.radians(lat2 - lat1)
    dlambda = np.radians(lng2 - lng1)
    a = np.sin(dphi / 2) ** 2 + np.cos(phi1) * np.cos(phi2) * np.sin(dlambda / 2) ** 2
    return float(R * 2 * np.arctan2(np.sqrt(a), np.sqrt(1 - a)))


def route_junction_position(route, lat, lng):
    """Return (cross-track metres, remaining route metres, segment heading) for a junction."""
    if len(route) < 2:
        return None
    cumulative = 0.0
    best = None
    for start, end in zip(route, route[1:]):
        seg_len = haversine(start[0], start[1], end[0], end[1])
        if seg_len <= 0.01:
            continue
        # Local tangent-plane projection is accurate for these short route segments.
        scale_x = np.cos(np.radians((start[0] + end[0] + lat) / 3.0))
        dx = (end[1] - start[1]) * scale_x
        dy = end[0] - start[0]
        px = (lng - start[1]) * scale_x
        py = lat - start[0]
        denom = dx * dx + dy * dy
        fraction = min(1.0, max(0.0, (px * dx + py * dy) / denom)) if denom else 0.0
        projected_lat = start[0] + fraction * (end[0] - start[0])
        projected_lng = start[1] + fraction * (end[1] - start[1])
        cross_track = haversine(lat, lng, projected_lat, projected_lng)
        along = cumulative + fraction * seg_len
        seg_heading = (float(np.degrees(np.arctan2(dx, dy))) + 360.0) % 360.0
        if best is None or cross_track < best[0]:
            best = (cross_track, along, seg_heading)
        cumulative += seg_len
    return best


@lru_cache(maxsize=512)
def _junction_projection(route, lat, lng):
    # Full dashboard routes repeat across ticks, only vehicle progress changes.
    return route_junction_position(route, lat, lng)


def is_junction_ahead(amb_lat, amb_lng, amb_heading, j_lat, j_lng, distance_m):
    """
    Returns True if the junction is ahead of (or very close to) the ambulance,
    False if the ambulance has already passed it.
    """
    if distance_m <= PASSED_RELEASE_M:
        return True
    rad = np.radians(amb_heading % 360.0)
    # Heading: 0=North (+lat), 90=East (+lng)
    h_north = np.cos(rad)
    h_east = np.sin(rad)
    d_north = j_lat - amb_lat
    d_east = (j_lng - amb_lng) * np.cos(np.radians(amb_lat))
    return (h_north * d_north + h_east * d_east) >= 0.0


def ambulance_direction(amb_heading):
    """Return dashboard action (0=NS_STRAIGHT, 2=EW_STRAIGHT) for ambulance heading."""
    heading = amb_heading % 360.0
    if (45.0 <= heading < 135.0) or (225.0 <= heading < 315.0):
        return 2  # EW_STRAIGHT
    return 0      # NS_STRAIGHT


def ambulance_incoming_approach(amb_heading):
    """Return the approach ('N','S','E','W') from which the ambulance enters the junction."""
    heading = amb_heading % 360.0
    if 45.0 <= heading < 135.0:
        return "W"  # moving East, entering from West
    if 135.0 <= heading < 225.0:
        return "N"  # moving South, entering from North
    if 225.0 <= heading < 315.0:
        return "E"  # moving West, entering from East
    return "S"      # moving North, entering from South


def corridor_green_approaches(direction_action):
    """Return approaches cleared for emergency corridor override."""
    return ["N", "S"] if int(direction_action) in (0, 1) else ["E", "W"]


def resolve_signal_config(overrides=None):
    """Return validated signal timing config, optionally merged with overrides."""
    cfg = dict(SIGNAL_CONFIG)
    if isinstance(overrides, dict):
        for key in cfg:
            if key in overrides and overrides[key] is not None:
                if isinstance(cfg[key], bool):
                    cfg[key] = bool(overrides[key])
                else:
                    try:
                        value = float(overrides[key])
                        if math.isfinite(value):
                            cfg[key] = value
                    except (TypeError, ValueError):
                        pass
    cfg["min_green_s"] = max(1.0, float(cfg["min_green_s"]))
    cfg["max_green_s"] = max(cfg["min_green_s"], float(cfg["max_green_s"]))
    cfg["max_wait_s"] = max(1.0, float(cfg["max_wait_s"]))
    cfg["low_demand_queue"] = max(0.0, float(cfg["low_demand_queue"]))
    cfg["saturation_queue"] = max(cfg["low_demand_queue"] + 1.0, float(cfg["saturation_queue"]))
    cfg["queue_weight"] = max(0.0, float(cfg["queue_weight"]))
    cfg["wait_weight"] = max(0.0, float(cfg["wait_weight"]))
    cfg["default_dt_s"] = max(0.1, float(cfg["default_dt_s"]))
    cfg["enable_clearance"] = True
    cfg["yellow_s"] = max(3.0, min(10.0, float(cfg["yellow_s"])))
    cfg["all_red_s"] = max(2.0, min(10.0, float(cfg["all_red_s"])))
    cfg["recovery_duration_s"] = max(0.0, min(60.0, float(cfg["recovery_duration_s"])))
    cfg["spillback_threshold"] = max(0.5, min(1.0, float(cfg["spillback_threshold"])))
    cfg["failsafe_fixed_green_s"] = max(5.0, min(60.0, float(cfg["failsafe_fixed_green_s"])))
    return cfg


# ── Safety Interlock: MMU Conflict Monitor, Yellow/All-Red, Recovery & Spillback ─

LEGAL_GREEN_SETS = (
    frozenset(),
    frozenset(("N",)),
    frozenset(("S",)),
    frozenset(("E",)),
    frozenset(("W",)),
    frozenset(("N", "S")),
    frozenset(("E", "W")),
)


def _record_safety_event(event_type, junction_id, detail):
    SAFETY_EVENTS.append({
        "type": event_type,
        "junction_id": junction_id,
        "detail": detail,
        "timestamp": round(time.time(), 2),
    })
    if len(SAFETY_EVENTS) > 100:
        del SAFETY_EVENTS[:-100]


def verify_no_conflict(green_approaches):
    """MMU-style conflict monitor: allow only empty, single-approach, or opposite-axis greens."""
    gs = frozenset(str(a).upper() for a in (green_approaches or ()))
    if gs in LEGAL_GREEN_SETS:
        return True, None
    return False, f"Illegal conflicting green set requested: {sorted(gs)}"


def _new_safety_state():
    return {
        "phase_color": "GREEN",
        "active_green": None,       # None before first tick; frozenset thereafter
        "yellow_approaches": [],
        "pending_green": [],
        "clearance_remaining_s": 0.0,
        "recovery_remaining_s": 0.0,
        "preempt_active_prev": False,
        "last_fault": None,
    }


def apply_safety_interlock(junction_id, state, requested_green, dt_s, cfg, *, audit=True):
    """
    Enforce MMU conflict checks and mandatory YELLOW -> ALL_RED clearance intervals
    whenever a junction transitions from an active green set to a different green set.
    """
    global MMU_FAULT_COUNT
    safety = state.setdefault("safety", _new_safety_state())
    req_list = sorted(set(str(a).upper() for a in (requested_green or ())))
    ok, conflict_reason = verify_no_conflict(req_list)
    if not ok:
        if audit:
            MMU_FAULT_COUNT += 1
        safety["phase_color"] = "ALL_RED"
        safety["active_green"] = frozenset()
        safety["yellow_approaches"] = []
        safety["pending_green"] = []
        safety["clearance_remaining_s"] = cfg["all_red_s"]
        safety["last_fault"] = conflict_reason
        if audit:
            _record_safety_event("MMU_CONFLICT_FAULT", junction_id, conflict_reason)
        return {
            "phase_color": "ALL_RED",
            "green_approaches": [],
            "yellow_approaches": [],
            "pending_green": [],
            "clearance_remaining_s": round(safety["clearance_remaining_s"], 1),
            "mmu_ok": False,
            "conflict_reason": conflict_reason,
        }

    req_set = frozenset(req_list)
    yellow_s = cfg["yellow_s"]
    all_red_s = cfg["all_red_s"]
    clearance_enabled = bool(cfg.get("enable_clearance", True)) and (yellow_s > 0.0 or all_red_s > 0.0)

    # Cold start: energize the validated green set directly
    if safety["active_green"] is None:
        safety["active_green"] = req_set
        safety["phase_color"] = "GREEN" if req_set else "ALL_RED"
        safety["yellow_approaches"] = []
        safety["pending_green"] = []
        safety["clearance_remaining_s"] = 0.0
    elif safety["phase_color"] == "YELLOW":
        safety["pending_green"] = req_list
        safety["clearance_remaining_s"] = max(0.0, safety["clearance_remaining_s"] - dt_s)
        if safety["clearance_remaining_s"] <= 0.0:
            if all_red_s > 0.0:
                safety["phase_color"] = "ALL_RED"
                safety["yellow_approaches"] = []
                safety["active_green"] = frozenset()
                safety["clearance_remaining_s"] = all_red_s
            else:
                safety["phase_color"] = "GREEN" if req_set else "ALL_RED"
                safety["yellow_approaches"] = []
                safety["active_green"] = req_set
                safety["pending_green"] = []
                safety["clearance_remaining_s"] = 0.0
    elif safety["phase_color"] == "ALL_RED" and safety["clearance_remaining_s"] > 0:
        safety["pending_green"] = req_list
        safety["clearance_remaining_s"] = max(0.0, safety["clearance_remaining_s"] - dt_s)
        if safety["clearance_remaining_s"] <= 0.0:
            safety["phase_color"] = "GREEN" if req_set else "ALL_RED"
            safety["active_green"] = req_set
            safety["pending_green"] = []
            safety["clearance_remaining_s"] = 0.0
    elif not safety["active_green"] or req_set == safety["active_green"]:
        safety["active_green"] = req_set
        safety["phase_color"] = "GREEN" if req_set else "ALL_RED"
        safety["yellow_approaches"] = []
        safety["pending_green"] = []
        safety["clearance_remaining_s"] = 0.0
    elif not clearance_enabled:
        safety["phase_color"] = "GREEN" if req_set else "ALL_RED"
        safety["active_green"] = req_set
        safety["yellow_approaches"] = []
        safety["pending_green"] = []
        safety["clearance_remaining_s"] = 0.0
    else:
        # Transitioning away from an active green set -> enter YELLOW (or ALL_RED if yellow_s == 0)
        exiting = sorted(safety["active_green"])
        if exiting and yellow_s > 0.0:
            safety["phase_color"] = "YELLOW"
            safety["yellow_approaches"] = exiting
            safety["active_green"] = frozenset()
            safety["pending_green"] = req_list
            safety["clearance_remaining_s"] = yellow_s
            if audit:
                _record_safety_event(
                    "CLEARANCE_YELLOW",
                    junction_id,
                    f"{exiting} -> {req_list} (yellow {yellow_s:.1f}s + all-red {all_red_s:.1f}s)",
                )
        elif all_red_s > 0.0:
            safety["phase_color"] = "ALL_RED"
            safety["yellow_approaches"] = []
            safety["active_green"] = frozenset()
            safety["pending_green"] = req_list
            safety["clearance_remaining_s"] = all_red_s
        else:
            safety["phase_color"] = "GREEN" if req_set else "ALL_RED"
            safety["active_green"] = req_set
            safety["pending_green"] = []
            safety["clearance_remaining_s"] = 0.0

    return {
        "phase_color": safety["phase_color"],
        "green_approaches": sorted(safety["active_green"]),
        "yellow_approaches": list(safety["yellow_approaches"]),
        "pending_green": list(safety["pending_green"]),
        "clearance_remaining_s": round(safety["clearance_remaining_s"], 1),
        "mmu_ok": True,
        "conflict_reason": None,
    }


def extract_spillback_blocked(j, cfg):
    """Return set of approaches whose downstream exit is congested beyond spillback_threshold."""
    blocked = set()
    raw_blocked = j.get("downstream_blocked") or []
    for a in raw_blocked:
        key = str(a).strip().upper()
        if key in APPROACHES:
            blocked.add(key)
    occ = j.get("downstream_occupancy") or {}
    if isinstance(occ, dict):
        threshold = cfg["spillback_threshold"]
        for a in APPROACHES:
            val = occ.get(a, occ.get(a.lower()))
            if val is None:
                continue
            try:
                if float(val) >= threshold:
                    blocked.add(a)
            except (TypeError, ValueError):
                pass
    return sorted(blocked)


def _interpolate_linear_route(start, end, steps=12):
    """Generate a deterministic linear fallback GeoJSON route when OSRM is unreachable."""
    s_lat, s_lng = float(start["lat"]), float(start["lng"])
    e_lat, e_lng = float(end["lat"]), float(end["lng"])
    coords = []
    for i in range(steps + 1):
        frac = i / float(steps)
        coords.append([s_lng + (e_lng - s_lng) * frac, s_lat + (e_lat - s_lat) * frac])
    dist_m = haversine(s_lat, s_lng, e_lat, e_lng)
    return {
        "code": "Ok",
        "routes": [{
            "geometry": {"type": "LineString", "coordinates": coords},
            "distance": round(dist_m, 1),
            "duration": round(dist_m / 11.1, 1),
        }],
    }


def extract_approach_inputs(j):
    """Extract N/S/E/W queue counts and wait seconds from a junction payload."""
    queues = {}
    waits = {}
    for a in APPROACHES:
        key = a.lower()
        try:
            queues[a] = max(0.0, float(j.get(f"{key}_queue", 0.0)))
        except (TypeError, ValueError):
            queues[a] = 0.0
        try:
            waits[a] = max(0.0, float(j.get(f"{key}_wait", 0.0)))
        except (TypeError, ValueError):
            waits[a] = 0.0
    return queues, waits


def compute_green_duration(queue, cfg, all_empty=False):
    """
    Compute density-based green duration clamped to [min_green_s, max_green_s].
    Empty approaches are skipped (0s) unless all approaches are empty; nearly empty
    approaches (<= low_demand_queue) always receive only min_green_s.
    """
    min_g = cfg["min_green_s"]
    max_g = cfg["max_green_s"]
    low_q = cfg["low_demand_queue"]
    sat_q = cfg["saturation_queue"]

    if queue <= 0.0:
        if all_empty or not cfg.get("skip_empty_approaches", True):
            return round(min_g, 1)
        return 0.0

    if queue <= low_q:
        return round(min_g, 1)

    ratio = min(1.0, max(0.0, (queue - low_q) / (sat_q - low_q)))
    return round(min_g + (max_g - min_g) * ratio, 1)


def build_approach_schedule(queues, waits, cfg, last_approach=None):
    """
    Rank N/S/E/W approaches by traffic demand (queue + wait) with max-wait starvation
    protection and compute bounded density-based green durations.
    """
    all_empty = all(queues[a] <= 0.0 for a in APPROACHES)
    last_idx = APPROACHES.index(last_approach) if last_approach in APPROACHES else -1

    entries = []
    for idx, a in enumerate(APPROACHES):
        q = queues[a]
        w = waits[a] if q > 0.0 else 0.0
        is_empty = q <= 0.0
        starving = (not is_empty) and (w >= cfg["max_wait_s"])
        demand_score = 0.0 if is_empty else round(
            q * cfg["queue_weight"] + w * cfg["wait_weight"], 3
        )
        duration_s = compute_green_duration(q, cfg, all_empty=all_empty)
        rr_offset = (idx - (last_idx + 1)) % len(APPROACHES)

        entries.append({
            "approach": a,
            "label": APPROACH_LABELS[a],
            "queue": round(q, 1),
            "wait_s": round(w, 1),
            "demand_score": demand_score,
            "green_duration_s": duration_s,
            "starvation_boosted": starving,
            "skipped": duration_s <= 0.0,
            "_sort_key": (
                0 if is_empty else 1,
                1 if starving else 0,
                w if starving else 0.0,
                demand_score,
                -rr_offset,
            ),
        })

    entries.sort(key=lambda item: item["_sort_key"], reverse=True)
    for rank, item in enumerate(entries, start=1):
        item["rank"] = rank
        item.pop("_sort_key", None)
    return entries


def _new_junction_state():
    return {
        "active_approach": None,
        "last_approach": None,
        "phase_duration_s": 0.0,
        "elapsed_in_phase_s": 0.0,
        "wait_s": {a: 0.0 for a in APPROACHES},
        "max_wait_triggered": False,
        "was_emergency": False,
        "ppo_axis": 0,
        "ppo_elapsed_s": 0.0,
        "fixed_axis": 0,
        "fixed_elapsed_s": 0.0,
        "safety": _new_safety_state(),
    }


def _build_axis_result(active_axis, queues, waits, cfg, phase_dur, elapsed_s, mode_tag, controllers_note=False):
    """Build standardized controller payload for 2-axis policies (PPO / Fixed-Time)."""
    green_approaches = ["N", "S"] if active_axis == 0 else ["E", "W"]
    active_label = "NS" if active_axis == 0 else "EW"
    action = 0 if active_axis == 0 else 2
    schedule = build_approach_schedule(queues, waits, cfg)
    green_set = set(green_approaches)
    for item in schedule:
        item["is_active"] = item["approach"] in green_set
    remaining = max(0.0, phase_dur - elapsed_s)
    return {
        "active_approach": active_label,
        "green_approaches": green_approaches,
        "action": action,
        "phase_duration_s": round(phase_dur, 1),
        "elapsed_green_s": round(elapsed_s, 1),
        "remaining_green_s": round(remaining, 1),
        "max_wait_triggered": any(waits[a] >= cfg["max_wait_s"] and queues[a] > 0.0 for a in APPROACHES),
        "approach_queues": {a: round(queues[a], 1) for a in APPROACHES},
        "approach_waits": {a: round(waits[a], 1) for a in APPROACHES},
        "schedule": schedule,
        "policy_tag": mode_tag,
    }


def _advance_waits(state, active_approaches, queues, payload_waits, dt_s):
    active_set = set(active_approaches)
    for a in APPROACHES:
        if a in active_set:
            state["wait_s"][a] = 0.0
        elif queues[a] > 0.0:
            state["wait_s"][a] = max(state["wait_s"][a] + dt_s, payload_waits[a])
        else:
            state["wait_s"][a] = 0.0


def step_fixed_time_controller(
    junction_id, queues, payload_waits, dt_s, cfg, stateful=True, controllers=None, fixed_green_s=FIXED_TIME_GREEN_S
):
    """Deterministic 2-phase Fixed-Time baseline cycling NS and EW every `fixed_green_s`."""
    store = JUNCTION_CONTROLLERS if controllers is None else controllers
    if not stateful:
        return _build_axis_result(0, queues, payload_waits, cfg, fixed_green_s, 0.0, "FIXED_TIME")

    state = store.get(junction_id)
    if state is None:
        state = _new_junction_state()
        store[junction_id] = state
        for a in APPROACHES:
            state["wait_s"][a] = payload_waits[a] if queues[a] > 0.0 else 0.0
    else:
        if state["was_emergency"] or state.pop("new_policy", False):
            state["was_emergency"] = False
            state["fixed_elapsed_s"] = 0.0
        else:
            state["fixed_elapsed_s"] += dt_s if state["safety"]["phase_color"] == "GREEN" else 0.0
            cycles, remainder = divmod(state["fixed_elapsed_s"], fixed_green_s)
            state["fixed_axis"] ^= int(cycles) % 2
            state["fixed_elapsed_s"] = remainder

    green_apps = ["N", "S"] if state["fixed_axis"] == 0 else ["E", "W"]
    _advance_waits(state, green_apps, queues, payload_waits, dt_s)
    return _build_axis_result(
        state["fixed_axis"], queues, state["wait_s"], cfg, fixed_green_s, state["fixed_elapsed_s"], "FIXED_TIME"
    )


def step_ppo_controller(junction_id, queues, payload_waits, dt_s, cfg, stateful=True, controllers=None):
    """
    Advance or evaluate the trained SUMO PPO policy (`ppo_v2.zip`) using its 10-element
    normalized observation vector and Discrete(2) NS/EW action space.
    """
    model = get_ppo_model()
    if model is None:
        res = step_density_controller(junction_id, queues, payload_waits, dt_s, cfg, stateful=stateful, controllers=controllers)
        res["policy_tag"] = "DENSITY_FAIR"
        res["ppo_fallback"] = True
        return res

    store = JUNCTION_CONTROLLERS if controllers is None else controllers
    if not stateful:
        axis = 0
        elapsed_s = 0.0
        waits_now = {a: (payload_waits[a] if queues[a] > 0 else 0.0) for a in APPROACHES}
    else:
        state = store.get(junction_id)
        if state is None:
            state = _new_junction_state()
            store[junction_id] = state
            for a in APPROACHES:
                state["wait_s"][a] = payload_waits[a] if queues[a] > 0.0 else 0.0
        else:
            if state["was_emergency"] or state.pop("new_policy", False):
                state["was_emergency"] = False
                state["ppo_elapsed_s"] = 0.0
            else:
                state["ppo_elapsed_s"] += dt_s if state["safety"]["phase_color"] == "GREEN" else 0.0
        axis = state["ppo_axis"]
        elapsed_s = state["ppo_elapsed_s"]
        waits_now = state["wait_s"]

    obs = np.array([
        min(queues["N"] / 50.0, 1.0),
        min(queues["S"] / 50.0, 1.0),
        min(queues["E"] / 50.0, 1.0),
        min(queues["W"] / 50.0, 1.0),
        # SUMO uses halting vehicle counts here, not seconds spent waiting.
        *[min(queues[a] / 30.0, 1.0) for a in APPROACHES],
        float(axis),
        min(elapsed_s / 60.0, 1.0),
    ], dtype=np.float32)
    pred_action, _ = model.predict(obs, deterministic=True)
    target_axis = int(pred_action) % 2

    if stateful:
        opp_apps = ("E", "W") if axis == 0 else ("N", "S")
        opp_has_traffic = any(queues[a] > 0.0 for a in opp_apps)
        if elapsed_s >= cfg["min_green_s"] and (target_axis != axis or (elapsed_s >= cfg["max_green_s"] and opp_has_traffic)):
            if target_axis != axis or elapsed_s >= cfg["max_green_s"]:
                axis = target_axis if target_axis != axis else (1 - axis)
                elapsed_s = 0.0
        state["ppo_axis"] = axis
        state["ppo_elapsed_s"] = elapsed_s
        green_apps = ["N", "S"] if axis == 0 else ["E", "W"]
        _advance_waits(state, green_apps, queues, payload_waits, dt_s)
        waits_out = state["wait_s"]
    else:
        axis = target_axis
        waits_out = waits_now

    return _build_axis_result(axis, queues, waits_out, cfg, cfg["max_green_s"], elapsed_s, "PPO")


def step_ppo_v3_batch(junction_inputs, dt_s, cfg, stateful=True, controllers=None, overridden=()):
    """
    Evaluate the 4-junction coordinated SUMO PPO v3 policy (`ppo_v3.zip`) over
    `junction_inputs = [(junction_id, queues, waits), ...]`, chunked in groups of 4.
    """
    model = get_ppo_v3_model()
    if model is None:
        out = {}
        for j_id, queues, waits in junction_inputs:
            if j_id in overridden:
                continue
            res = step_density_controller(j_id, queues, waits, dt_s, cfg, stateful=stateful, controllers=controllers)
            res["policy_tag"] = "DENSITY_FAIR"
            res["ppo_fallback"] = True
            out[j_id] = res
        return out

    store = JUNCTION_CONTROLLERS if controllers is None else controllers
    out = {}
    for start in range(0, len(junction_inputs), 4):
        chunk = junction_inputs[start:start + 4]
        obs_vec = []
        for j_id, queues, _ in chunk:
            q_vals = [float(queues[a]) for a in APPROACHES]
            obs_vec.extend(q_vals + q_vals)  # queues are the available lower bound on vehicle counts
        while len(obs_vec) < 32:
            obs_vec.append(0.0)

        pred_actions, _ = model.predict(np.array(obs_vec[:32], dtype=np.float32), deterministic=True)
        for offset, (j_id, queues, payload_waits) in enumerate(chunk):
            if j_id in overridden:
                continue
            target_axis = int(pred_actions[offset]) % 2
            if not stateful:
                waits_now = {a: (payload_waits[a] if queues[a] > 0 else 0.0) for a in APPROACHES}
                out[j_id] = _build_axis_result(target_axis, queues, waits_now, cfg, cfg["max_green_s"], 0.0, "PPO_V3")
                continue

            state = store.get(j_id)
            if state is None:
                state = _new_junction_state()
                store[j_id] = state
                for a in APPROACHES:
                    state["wait_s"][a] = payload_waits[a] if queues[a] > 0.0 else 0.0
            else:
                if state["was_emergency"] or state.pop("new_policy", False):
                    state["was_emergency"] = False
                    state["ppo_elapsed_s"] = 0.0
                else:
                    state["ppo_elapsed_s"] += dt_s if state["safety"]["phase_color"] == "GREEN" else 0.0

            axis = state["ppo_axis"]
            elapsed_s = state["ppo_elapsed_s"]
            opp_apps = ("E", "W") if axis == 0 else ("N", "S")
            opp_has_traffic = any(queues[a] > 0.0 for a in opp_apps)
            if elapsed_s >= cfg["min_green_s"] and (target_axis != axis or (elapsed_s >= cfg["max_green_s"] and opp_has_traffic)):
                axis = target_axis if target_axis != axis else (1 - axis)
                elapsed_s = 0.0
            state["ppo_axis"] = axis
            state["ppo_elapsed_s"] = elapsed_s
            green_apps = ["N", "S"] if axis == 0 else ["E", "W"]
            _advance_waits(state, green_apps, queues, payload_waits, dt_s)
            out[j_id] = _build_axis_result(axis, queues, state["wait_s"], cfg, cfg["max_green_s"], elapsed_s, "PPO_V3")
    return out


def step_density_controller(junction_id, queues, payload_waits, dt_s, cfg, stateful=True, controllers=None):
    """
    Advance or initialize the fair 4-approach density-based scheduler for a junction.
    Recalculates the schedule after each phase using updated queue and wait data.
    """
    store = JUNCTION_CONTROLLERS if controllers is None else controllers
    if not stateful:
        schedule = build_approach_schedule(queues, payload_waits, cfg)
        winner = schedule[0]
        active = winner["approach"]
        phase_dur = max(cfg["min_green_s"], winner["green_duration_s"])
        return {
            "active_approach": active,
            "green_approaches": [active],
            "action": APPROACH_TO_ACTION[active],
            "phase_duration_s": round(phase_dur, 1),
            "elapsed_green_s": 0.0,
            "remaining_green_s": round(phase_dur, 1),
            "max_wait_triggered": bool(winner["starvation_boosted"]),
            "approach_queues": {a: round(queues[a], 1) for a in APPROACHES},
            "approach_waits": {a: round(0.0 if a == active else (payload_waits[a] if queues[a] > 0 else 0.0), 1) for a in APPROACHES},
            "schedule": schedule,
        }

    state = store.get(junction_id)
    is_new = state is None
    if is_new:
        state = _new_junction_state()
        store[junction_id] = state
        for a in APPROACHES:
            state["wait_s"][a] = payload_waits[a] if queues[a] > 0.0 else 0.0

    need_recalculate = is_new or state["was_emergency"] or (state["active_approach"] is None)

    if not need_recalculate:
        active = state["active_approach"]
        state["elapsed_in_phase_s"] += dt_s if state["safety"]["phase_color"] == "GREEN" else 0.0
        for a in APPROACHES:
            if a == active:
                state["wait_s"][a] = 0.0
            elif queues[a] > 0.0:
                state["wait_s"][a] = max(state["wait_s"][a] + dt_s, payload_waits[a])
            else:
                state["wait_s"][a] = 0.0

        active_emptied = (
            cfg.get("early_gap_out", True)
            and state["elapsed_in_phase_s"] >= cfg["min_green_s"]
            and queues[active] <= 0.0
            and any(queues[a] > 0.0 for a in APPROACHES if a != active)
        )
        if state["elapsed_in_phase_s"] >= state["phase_duration_s"] or active_emptied:
            need_recalculate = True

    if need_recalculate:
        if state["was_emergency"] or state.pop("new_policy", False):
            for a in APPROACHES:
                if queues[a] <= 0.0:
                    state["wait_s"][a] = 0.0
                else:
                    state["wait_s"][a] = max(state["wait_s"][a], payload_waits[a])
        schedule = build_approach_schedule(
            queues, state["wait_s"], cfg, last_approach=state["active_approach"]
        )
        winner = schedule[0]
        active = winner["approach"]
        state["last_approach"] = state["active_approach"]
        state["active_approach"] = active
        state["phase_duration_s"] = max(cfg["min_green_s"], winner["green_duration_s"])
        state["elapsed_in_phase_s"] = 0.0
        state["wait_s"][active] = 0.0
        state["max_wait_triggered"] = bool(winner["starvation_boosted"])
        state["was_emergency"] = False
    else:
        active = state["active_approach"]
        schedule = build_approach_schedule(
            queues, state["wait_s"], cfg, last_approach=state["active_approach"]
        )

    remaining = max(0.0, state["phase_duration_s"] - state["elapsed_in_phase_s"])
    for item in schedule:
        item["is_active"] = item["approach"] == active

    return {
        "active_approach": active,
        "green_approaches": [active],
        "action": APPROACH_TO_ACTION[active],
        "phase_duration_s": round(state["phase_duration_s"], 1),
        "elapsed_green_s": round(state["elapsed_in_phase_s"], 1),
        "remaining_green_s": round(remaining, 1),
        "max_wait_triggered": state["max_wait_triggered"],
        "approach_queues": {a: round(queues[a], 1) for a in APPROACHES},
        "approach_waits": {a: round(state["wait_s"][a], 1) for a in APPROACHES},
        "schedule": schedule,
    }


def record_emergency_override(junction_id, green_approaches, dt_s, queues, payload_waits, cfg, controllers=None):
    """Track red-wait times during ambulance override so normal scheduling resumes fairly."""
    store = JUNCTION_CONTROLLERS if controllers is None else controllers
    state = store.get(junction_id)
    if state is None:
        state = _new_junction_state()
        store[junction_id] = state
    state["was_emergency"] = True
    green_set = set(green_approaches)
    for a in APPROACHES:
        if a in green_set:
            state["wait_s"][a] = 0.0
        elif queues[a] > 0.0:
            state["wait_s"][a] = max(state["wait_s"][a] + dt_s, payload_waits[a])
        else:
            state["wait_s"][a] = 0.0

    schedule = build_approach_schedule(queues, state["wait_s"], cfg)
    for item in schedule:
        item["is_active"] = item["approach"] in green_set

    return {
        "approach_queues": {a: round(queues[a], 1) for a in APPROACHES},
        "approach_waits": {a: round(state["wait_s"][a], 1) for a in APPROACHES},
        "schedule": schedule,
    }


def step_actuated_controller(junction_id, queues, payload_waits, dt_s, cfg, stateful=True, controllers=None):
    """Classic 2-phase (NS/EW) demand-actuated baseline with gap-out and min/max green bounds."""
    store = JUNCTION_CONTROLLERS if controllers is None else controllers
    if not stateful:
        ns_q = queues["N"] + queues["S"]
        ew_q = queues["E"] + queues["W"]
        axis = 0 if ns_q >= ew_q else 1
        return _build_axis_result(axis, queues, payload_waits, cfg, cfg["max_green_s"], 0.0, "ACTUATED")

    state = store.get(junction_id)
    if state is None:
        state = _new_junction_state()
        store[junction_id] = state
        for a in APPROACHES:
            state["wait_s"][a] = payload_waits[a] if queues[a] > 0.0 else 0.0
    else:
        if state["was_emergency"] or state.pop("new_policy", False):
            state["was_emergency"] = False
            state["ppo_elapsed_s"] = 0.0
        else:
            state["ppo_elapsed_s"] += dt_s if state["safety"]["phase_color"] == "GREEN" else 0.0

    axis = state["ppo_axis"]
    elapsed = state["ppo_elapsed_s"]
    cur_apps = ("N", "S") if axis == 0 else ("E", "W")
    opp_apps = ("E", "W") if axis == 0 else ("N", "S")
    cur_q = sum(queues[a] for a in cur_apps)
    opp_q = sum(queues[a] for a in opp_apps)
    opp_max_wait = max((state["wait_s"][a] for a in opp_apps if queues[a] > 0.0), default=0.0)

    should_switch = False
    if elapsed >= cfg["min_green_s"] and opp_q > 0.0:
        if cur_q <= 0.5 or elapsed >= cfg["max_green_s"] or opp_max_wait >= cfg["max_wait_s"]:
            should_switch = True
    if should_switch:
        axis = 1 - axis
        elapsed = 0.0
    state["ppo_axis"] = axis
    state["ppo_elapsed_s"] = elapsed
    green_apps = ["N", "S"] if axis == 0 else ["E", "W"]
    _advance_waits(state, green_apps, queues, payload_waits, dt_s)
    return _build_axis_result(axis, queues, state["wait_s"], cfg, cfg["max_green_s"], elapsed, "ACTUATED")


def step_max_pressure_controller(
    junction_id, queues, payload_waits, dt_s, cfg, stateful=True, controllers=None, downstream_queues=None
):
    """Classic Max-Pressure (backpressure) 2-phase baseline minimizing queue imbalance."""
    store = JUNCTION_CONTROLLERS if controllers is None else controllers
    down = downstream_queues or {}

    def _axis_pressure(apps):
        return sum(float(queues[a]) - 0.5 * float(down.get(a, 0.0)) for a in apps)

    ns_p = _axis_pressure(("N", "S"))
    ew_p = _axis_pressure(("E", "W"))
    target_axis = 0 if ns_p >= ew_p else 1

    if not stateful:
        return _build_axis_result(target_axis, queues, payload_waits, cfg, cfg["max_green_s"], 0.0, "MAX_PRESSURE")

    state = store.get(junction_id)
    if state is None:
        state = _new_junction_state()
        store[junction_id] = state
        for a in APPROACHES:
            state["wait_s"][a] = payload_waits[a] if queues[a] > 0.0 else 0.0
    else:
        if state["was_emergency"] or state.pop("new_policy", False):
            state["was_emergency"] = False
            state["ppo_elapsed_s"] = 0.0
        else:
            state["ppo_elapsed_s"] += dt_s if state["safety"]["phase_color"] == "GREEN" else 0.0

    axis = state["ppo_axis"]
    elapsed = state["ppo_elapsed_s"]
    opp_apps = ("E", "W") if axis == 0 else ("N", "S")
    opp_max_wait = max((state["wait_s"][a] for a in opp_apps if queues[a] > 0.0), default=0.0)
    if elapsed >= cfg["min_green_s"] and (
        target_axis != axis
        or (elapsed >= cfg["max_green_s"] and any(queues[a] > 0.0 for a in opp_apps))
        or opp_max_wait >= cfg["max_wait_s"]
    ):
        axis = target_axis if target_axis != axis else (1 - axis)
        elapsed = 0.0
    state["ppo_axis"] = axis
    state["ppo_elapsed_s"] = elapsed
    green_apps = ["N", "S"] if axis == 0 else ["E", "W"]
    _advance_waits(state, green_apps, queues, payload_waits, dt_s)
    return _build_axis_result(axis, queues, state["wait_s"], cfg, cfg["max_green_s"], elapsed, "MAX_PRESSURE")


def normal_mode_and_reason(density_state, prefix=""):
    """Format mode string and human-readable reason for normal scheduling."""
    policy_tag = density_state.get("policy_tag")
    raw_active = density_state["active_approach"]
    active_label = APPROACH_LABELS.get(raw_active, raw_active)
    rem = density_state["remaining_green_s"]
    dur = density_state["phase_duration_s"]
    if policy_tag == "PPO":
        mode = "PPO"
        detail = f"PPO v2 RL Agent: {active_label} green ({density_state['elapsed_green_s']:.0f}s elapsed)"
    elif policy_tag == "PPO_V3":
        mode = "PPO_V3"
        detail = f"PPO v3 Multi-Junction RL: {active_label} green ({density_state['elapsed_green_s']:.0f}s elapsed)"
    elif policy_tag == "ACTUATED":
        mode = "ACTUATED"
        detail = f"Actuated baseline: {active_label} green ({density_state['elapsed_green_s']:.0f}s elapsed)"
    elif policy_tag == "MAX_PRESSURE":
        mode = "MAX_PRESSURE"
        detail = f"Max-Pressure baseline: {active_label} green ({density_state['elapsed_green_s']:.0f}s elapsed)"
    elif policy_tag == "FIXED_TIME":
        mode = "FIXED_TIME"
        detail = f"Fixed-Time baseline: {active_label} green ({rem:.1f}s/{dur:.1f}s)"
    elif density_state["max_wait_triggered"]:
        mode = "DENSITY_MAX_WAIT"
        detail = f"Max-wait fairness priority: {active_label} green ({rem:.1f}s/{dur:.1f}s)"
    else:
        mode = "DENSITY_FAIR"
        detail = f"Density schedule: {active_label} green ({rem:.1f}s/{dur:.1f}s)"
    return mode, f"{prefix}{detail}" if prefix else detail


def resolve_policy_mode(requested=None):
    mode = str(requested or ACTIVE_POLICY_MODE).strip().lower()
    if mode not in POLICY_MODES:
        return "density_fair"
    return mode


def step_active_policy(policy_mode, junction_id, queues, payload_waits, dt_s, cfg, stateful=True, controllers=None, downstream_queues=None):
    if policy_mode == "ppo":
        return step_ppo_controller(junction_id, queues, payload_waits, dt_s, cfg, stateful=stateful, controllers=controllers)
    if policy_mode == "ppo_v3":
        return step_ppo_v3_batch([(junction_id, queues, payload_waits)], dt_s, cfg, stateful=stateful, controllers=controllers)[junction_id]
    if policy_mode == "actuated":
        return step_actuated_controller(junction_id, queues, payload_waits, dt_s, cfg, stateful=stateful, controllers=controllers)
    if policy_mode == "max_pressure":
        return step_max_pressure_controller(
            junction_id, queues, payload_waits, dt_s, cfg, stateful=stateful, controllers=controllers, downstream_queues=downstream_queues
        )
    if policy_mode == "fixed_time":
        return step_fixed_time_controller(junction_id, queues, payload_waits, dt_s, cfg, stateful=stateful, controllers=controllers)
    res = step_density_controller(junction_id, queues, payload_waits, dt_s, cfg, stateful=stateful, controllers=controllers)
    res["policy_tag"] = "DENSITY_FAIR"
    return res


def decide_junction_signal(j_lat, j_lng, amb_lat, amb_lng, amb_heading, amb_active, density_state):
    """Apply green-corridor wave logic on top of the fair 4-approach density schedule."""
    distance = haversine(amb_lat, amb_lng, j_lat, j_lng)
    ahead = is_junction_ahead(amb_lat, amb_lng, amb_heading, j_lat, j_lng, distance) if amb_active else False
    normal_action = density_state["action"]
    normal_mode, normal_reason = normal_mode_and_reason(density_state)

    if not amb_active:
        return normal_action, normal_mode, normal_reason, distance, False, density_state["green_approaches"], density_state["active_approach"]

    if not ahead:
        return normal_action, normal_mode, f"Ambulance passed ({distance:.0f}m behind) — {normal_reason}", distance, False, density_state["green_approaches"], density_state["active_approach"]

    if distance > AMBULANCE_WAVE_M:
        return normal_action, normal_mode, f"Ambulance {distance:.0f}m ahead — {normal_reason}", distance, True, density_state["green_approaches"], density_state["active_approach"]

    rule_action = ambulance_direction(amb_heading)
    rule_approaches = corridor_green_approaches(rule_action)
    rule_axis = "NS" if rule_action == 0 else "EW"

    if distance <= AMBULANCE_AT_M:
        return rule_action, "RULE_HARD_LOCK", f"Ambulance {distance:.0f}m ahead — HARD GREEN LOCK", distance, True, rule_approaches, rule_axis

    if distance <= AMBULANCE_CLOSE_M:
        return rule_action, "RULE_OVERRIDE", f"Ambulance {distance:.0f}m ahead — flushing queue for green corridor", distance, True, rule_approaches, rule_axis

    # Zone 2: Green-wave pre-emption (180m - 450m ahead)
    needed_approach = ambulance_incoming_approach(amb_heading)
    if needed_approach in density_state["green_approaches"]:
        return normal_action, "DENSITY_AMBULANCE_AWARE", f"Ambulance {distance:.0f}m ahead — {APPROACH_LABELS[needed_approach]} green aligns with wave", distance, True, density_state["green_approaches"], density_state["active_approach"]

    return rule_action, "RULE_OVERRIDE", f"Ambulance {distance:.0f}m ahead — green-wave pre-emption", distance, True, rule_approaches, rule_axis


def recovery_target(safety, emergency_axis, queues, waits, blocked, dt_s, cfg):
    """Keep the most delayed eligible cross street stable throughout recovery."""
    if emergency_axis is not None:
        safety["cross_streets"] = ("E", "W") if emergency_axis == 0 else ("N", "S")
        safety["preempt_active_prev"] = True
        safety["recovery_remaining_s"] = 0.0
    elif safety["preempt_active_prev"]:
        safety["preempt_active_prev"] = False
        candidates = [a for a in safety["cross_streets"] if queues[a] and a not in blocked]
        safety["recovery_target"] = max(candidates, default=None, key=lambda a: (waits[a], queues[a]))
        safety["recovery_remaining_s"] = cfg["recovery_duration_s"]
    else:
        safety["recovery_remaining_s"] = max(0.0, safety["recovery_remaining_s"] - dt_s)
    target = safety.get("recovery_target")
    if safety["recovery_remaining_s"] and target and queues[target] and target not in blocked:
        return target
    return None


def _junction_id(value):
    if type(value) is int:
        return value
    if not isinstance(value, str) or not value.strip():
        raise ValueError
    value = value.strip()
    numeric = value.upper().removeprefix("JUNCTION").removeprefix("J").strip()
    return int(numeric) if numeric.isdecimal() else value


@app.before_request
def validate_payload():
    if request.method != "POST" or request.path == "/auth/driver-logout":
        return
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Expected a JSON object"), 400
    if request.path not in ("/get-signal", "/get-corridor-signals"):
        return
    try:
        junctions = data.get("junctions", [])
        ambulances = data.get("ambulances", [])
        if not isinstance(junctions, list) or not isinstance(ambulances, list):
            raise ValueError
        for row in [data, *junctions, *ambulances]:
            if not isinstance(row, dict):
                raise ValueError
            for key in ("lat", "lng", "junction_lat", "junction_lng", "amb_lat", "amb_lng",
                        "heading", "amb_heading", "speed_mps", "dt_s",
                        *(a.lower() + suffix for a in APPROACHES for suffix in ("_wait", "_queue"))):
                if key in row and not math.isfinite(float(row[key])):
                    raise ValueError
            if "downstream_blocked" in row and not isinstance(row["downstream_blocked"], list):
                raise ValueError
            for field in ("downstream_occupancy", "normal_queues"):
                values = row.get(field, {})
                if not isinstance(values, dict) or not all(math.isfinite(float(v)) for v in values.values()):
                    raise ValueError
        for row in ([data] if request.path == "/get-signal" else junctions):
            if "id" in row:
                row["id"] = _junction_id(row["id"])
    except (ValueError, TypeError, OverflowError):
        return jsonify(error="Invalid junction, ambulance or numeric input"), 400


@app.route("/signal-config", methods=["GET", "POST"])
def signal_config():
    """Inspect or update density-based signal timing parameters."""
    if request.method == "POST":
        updated = resolve_signal_config(request.json or {})
        SIGNAL_CONFIG.update(updated)
    return jsonify({"config": dict(SIGNAL_CONFIG)})


@app.route("/get-route", methods=["POST"])
def get_route():
    data = request.json or {}
    start = data.get("start") or {}
    end = data.get("end") or {}
    try:
        s_lat, s_lng = float(start["lat"]), float(start["lng"])
        e_lat, e_lng = float(end["lat"]), float(end["lng"])
    except (KeyError, TypeError, ValueError):
        return jsonify(error="Invalid start or end coordinates"), 400

    if not (abs(s_lat) <= 90 and abs(e_lat) <= 90 and abs(s_lng) <= 180 and abs(e_lng) <= 180):
        return jsonify(error="Coordinates out of range"), 400
    cache_key = (round(s_lat, 4), round(s_lng, 4), round(e_lat, 4), round(e_lng, 4))
    url = (
        f"{OSRM_BASE_URL}/route/v1/driving/"
        f"{s_lng},{s_lat};{e_lng},{e_lat}"
        f"?overview=full&geometries=geojson"
    )
    try:
        response = requests.get(url, timeout=8)
        if response.status_code == 200:
            payload = response.json()
            if payload.get("routes"):
                payload["route_source"] = "osrm"
                with TICK_LOCK:
                    if len(ROUTE_CACHE) >= 256:
                        ROUTE_CACHE.pop(next(iter(ROUTE_CACHE)))
                    ROUTE_CACHE[cache_key] = (time.time(), payload)
                return jsonify(payload)
    except Exception as exc:
        print(f"[app] Routing server unavailable ({exc}); checking cache/fallback.", file=sys.stderr)

    cached = ROUTE_CACHE.get(cache_key)
    if cached and (time.time() - cached[0]) <= ROUTE_CACHE_TTL_S:
        payload = dict(cached[1])
        payload["route_source"] = "cache"
        return jsonify(payload)

    fallback = _interpolate_linear_route({"lat": s_lat, "lng": s_lng}, {"lat": e_lat, "lng": e_lng})
    fallback["route_source"] = "fallback_linear"
    fallback["route_warning"] = "Routing server unreachable; using linear fallback route."
    _record_safety_event("ROUTE_FALLBACK", "network", f"OSRM unreachable for {cache_key}")
    return jsonify(fallback)


def _check_replay_nonce(data):
    """
    Minimal bounded replay protection.
    - When REQUIRE_DISPATCH_NONCE is True (default True in FLASK_ENV=production),
      both `request_nonce` (JSON or X-Request-Nonce header) and `request_ts`
      (epoch seconds within +-REPLAY_WINDOW_S) are mandatory (missing -> 400).
    - In dev mode (REQUIRE_DISPATCH_NONCE=False), nonce/ts are optional for
      backward compatibility, but whenever supplied they are strictly validated.
    """
    nonce = (data.get("request_nonce") if isinstance(data, dict) else None) or request.headers.get("X-Request-Nonce")
    req_ts = data.get("request_ts") if isinstance(data, dict) else None
    if not nonce:
        if REQUIRE_DISPATCH_NONCE:
            _record_safety_event("REPLAY_REJECTED", "network", "Missing required request_nonce")
            return jsonify(error="request_nonce is required for emergency preemption"), 400
        return None
    nonce = str(nonce).strip()
    if not nonce or len(nonce) > 128:
        return jsonify(error="Invalid request_nonce"), 400
    now = time.time()
    if req_ts is None:
        if REQUIRE_DISPATCH_NONCE:
            _record_safety_event("REPLAY_REJECTED", "network", "Missing required request_ts")
            return jsonify(error="request_ts is required for emergency preemption"), 400
    else:
        try:
            req_ts_f = float(req_ts)
        except (TypeError, ValueError):
            return jsonify(error="Invalid request_ts"), 400
        if abs(now - req_ts_f) > REPLAY_WINDOW_S:
            _record_safety_event("REPLAY_REJECTED", "network", f"Stale request_ts outside {REPLAY_WINDOW_S}s window")
            return jsonify(error="Request timestamp outside replay window"), 409
    # Prune expired nonces before checking
    cutoff = now - REPLAY_WINDOW_S
    expired = [k for k, ts in REPLAY_CACHE.items() if ts < cutoff]
    for k in expired:
        REPLAY_CACHE.pop(k, None)
    if nonce in REPLAY_CACHE:
        _record_safety_event("REPLAY_REJECTED", "network", f"Duplicate request_nonce rejected")
        return jsonify(error="Replayed emergency request rejected"), 409
    if len(REPLAY_CACHE) >= REPLAY_CACHE_MAX:
        REPLAY_CACHE.pop(next(iter(REPLAY_CACHE)))
    REPLAY_CACHE[nonce] = now
    return None


def dispatch_error(data):
    provided_token = _extract_request_dispatch_token(data)
    if provided_token:
        claims = verify_dispatch_token(provided_token)
        if not claims:
            _record_safety_event("UNAUTHORIZED_DISPATCH", "network", "Invalid or expired dispatch token")
            return jsonify(error="Invalid or expired dispatch token"), 401
    elif DISPATCH_AUTH_REQUIRED:
        _record_safety_event("UNAUTHORIZED_DISPATCH", "network", "Missing required dispatch token")
        return jsonify(error="Signed dispatch token required for emergency preemption"), 401
    return _check_replay_nonce(data)

@app.route("/get-signal", methods=["POST"])
def get_signal():
    with TICK_LOCK:
        return _single_tick()


def _single_tick():
    data = request.json or {}
    if data.get("amb_active"):
        error = dispatch_error(data)
        if error:
            return error
    j_lat = float(data.get("junction_lat", 0))
    j_lng = float(data.get("junction_lng", 0))
    amb_lat = float(data.get("amb_lat", 0))
    amb_lng = float(data.get("amb_lng", 0))
    amb_heading = float(data.get("amb_heading", 0))
    amb_active = bool(data.get("amb_active", False))

    cfg = resolve_signal_config(data.get("config"))
    try:
        dt_s = max(0.1, float(data.get("dt_s", cfg["default_dt_s"])))
    except (TypeError, ValueError):
        dt_s = cfg["default_dt_s"]

    queues, waits = extract_approach_inputs(data)
    has_id = "id" in data and data["id"] is not None
    junction_id = data["id"] if has_id else f"single_{j_lat:.5f}_{j_lng:.5f}"

    previous_waits = JUNCTION_CONTROLLERS.get(junction_id, {}).get("wait_s", waits).copy()
    policy_mode = resolve_policy_mode(data.get("policy_mode"))
    # Allow stateless single-shot evaluation when neither id nor dt_s is passed
    stateful = has_id or ("dt_s" in data)
    density_state = step_active_policy(
        policy_mode, junction_id, queues, waits, dt_s, cfg, stateful=stateful
    )

    action, mode, reason, distance, ahead, green_approaches, active_approach = decide_junction_signal(
        j_lat, j_lng, amb_lat, amb_lng, amb_heading, amb_active, density_state
    )

    is_override = mode in ("RULE_HARD_LOCK", "RULE_OVERRIDE")
    if is_override and stateful:
        override_info = record_emergency_override(
            junction_id, green_approaches, dt_s, queues, waits, cfg
        )
        approach_waits = override_info["approach_waits"]
        schedule = override_info["schedule"]
        phase_duration_s = None
        elapsed_green_s = None
        remaining_green_s = None
        max_wait_triggered = False
    else:
        approach_waits = density_state["approach_waits"]
        schedule = density_state["schedule"]
        phase_duration_s = density_state["phase_duration_s"]
        elapsed_green_s = density_state["elapsed_green_s"]
        remaining_green_s = density_state["remaining_green_s"]
        max_wait_triggered = density_state["max_wait_triggered"]

    state = JUNCTION_CONTROLLERS[junction_id] if stateful else _new_junction_state()
    blocked = extract_spillback_blocked(data, cfg)
    requested = [a for a in green_approaches if a not in blocked]
    interlock = apply_safety_interlock(junction_id, state, requested, dt_s, cfg)
    green_approaches = interlock["green_approaches"]
    if stateful:
        state["wait_s"] = previous_waits
        _advance_waits(state, green_approaches, queues, waits, dt_s)
        approach_waits = {a: round(w, 1) for a, w in state["wait_s"].items()}
        state["policy_mode"] = policy_mode
    for item in schedule:
        item["is_active"] = item["approach"] in green_approaches
    if not green_approaches:
        active_approach = "NONE"
    return jsonify({
        **interlock,
        "action": action,
        "action_name": ACTION_NAMES[action],
        "mode": mode,
        "reason": reason,
        "distance_m": round(distance, 1),
        "ahead": ahead,
        "active_approach": active_approach,
        "green_approaches": green_approaches,
        "phase_duration_s": phase_duration_s,
        "elapsed_green_s": elapsed_green_s,
        "remaining_green_s": remaining_green_s,
        "max_wait_triggered": max_wait_triggered,
        "approach_queues": density_state["approach_queues"],
        "approach_waits": approach_waits,
        "schedule": schedule,
    })


@app.route("/get-corridor-signals", methods=["POST"])
def get_corridor_signals():
    with TICK_LOCK:
        return _corridor_tick()


def _corridor_tick():
    """Batched multi-junction fair density-based scheduling + green-wave ambulance priority."""
    data = request.json or {}
    amb_lat = float(data.get("amb_lat", 0))
    amb_lng = float(data.get("amb_lng", 0))
    amb_heading = float(data.get("amb_heading", 0))
    amb_active = bool(data.get("amb_active", False))
    # A camera publishes observations only. The dashboard advances the controller
    # clock with route context, so a feed cannot cancel emergency priority.
    if "queues" in data and "junctions" not in data:
        return camera_demand()
    junctions = data.get("junctions", [])
    ids = [j.get("id", i) for i, j in enumerate(junctions)]
    if any(type(jid) not in (str, int) for jid in ids) or len(set(map(str, ids))) != len(ids):
        return jsonify(error="Junction IDs must be unique strings or integers"), 400
    route = data.get("route_coordinates", [])
    policy_mode = resolve_policy_mode(data.get("policy_mode"))
    cfg = resolve_signal_config(data.get("config"))
    try:
        dt_s = max(0.1, float(data.get("dt_s", cfg["default_dt_s"])))
    except (TypeError, ValueError):
        dt_s = cfg["default_dt_s"]
    try:
        speed_mps = max(0.5, min(float(data.get("speed_mps", 0)), 40.0))
    except (TypeError, ValueError):
        speed_mps = 0.5

    # Build normalized list of active emergency vehicles (supports single-ambulance payload or `ambulances` array)
    raw_ambulances = data.get("ambulances")
    if isinstance(raw_ambulances, list):
        active_ambulances = [
            {
                "id": a.get("id", f"AMB-{i+1}"),
                "lat": float(a.get("lat", 0)),
                "lng": float(a.get("lng", 0)),
                "heading": float(a.get("heading", 0)),
                "active": bool(a.get("active", True)),
                "speed_mps": max(0.5, min(float(a.get("speed_mps", speed_mps)), 40.0)),
                "route": a.get("route_coordinates", route),
            }
            for i, a in enumerate(raw_ambulances)
            if a.get("active", True)
        ]
    elif amb_active:
        active_ambulances = [{
            "id": "AMB-1",
            "lat": amb_lat,
            "lng": amb_lng,
            "heading": amb_heading,
            "active": True,
            "speed_mps": speed_mps,
            "route": route,
        }]
    else:
        active_ambulances = []

    if active_ambulances:
        error = dispatch_error(data)
        if error:
            return error

    ids = [a["id"] for a in active_ambulances]
    if any(not isinstance(aid, (int, str)) for aid in ids) or len(set(map(str, ids))) != len(ids):
        return jsonify(error="Ambulance IDs must be unique strings or integers"), 400
    # A full route and a remaining route are both valid. Measure relative
    # to the current vehicle, retaining a short clearance zone past the line.
    for amb in active_ambulances:
        try:
            amb["route"] = tuple((float(lat), float(lng)) for lat, lng in amb["route"])
            if any(not (abs(lat) <= 90 and abs(lng) <= 180) for lat, lng in amb["route"]):
                raise ValueError
        except (TypeError, ValueError, OverflowError):
            return jsonify(error="Each route must contain latitude/longitude pairs"), 400
        progress = route_junction_position(amb["route"], amb["lat"], amb["lng"])
        amb["progress"] = progress[1] if progress else 0
    junction_corridor_grants = {}
    corridor_conflicts = []
    vehicle_routes = {}
    if not active_ambulances or data.get("start_trip"):
        CORRIDOR_QUEUES.clear()
    for idx, j in enumerate(junctions):
        jid = j.get("id", idx)
        lat, lng = float(j.get("lat", 0)), float(j.get("lng", 0))
        candidates = {}
        vehicle_routes[idx] = {}
        previous = CORRIDOR_QUEUES.get(jid, [])
        for amb in active_ambulances:
            pos = _junction_projection(amb["route"], lat, lng)
            if not pos or pos[0] > ROUTE_CORRIDOR_M:
                continue
            along = pos[1] - amb["progress"]
            if pos[1] == 0:
                # Projection clamps behind-vehicle points to the first waypoint.
                angle = math.radians(pos[2])
                along = 111195 * ((lat - amb["lat"]) * math.cos(angle)
                    + (lng - amb["lng"]) * math.cos(math.radians(amb["lat"])) * math.sin(angle))
            aid = amb["id"]
            if along < -12 or (along < 0 and aid not in previous):
                continue
            eta = max(0, along) / amb["speed_mps"]
            candidates[aid] = {
                "amb_id": aid, "position": pos, "route_distance": max(0, along),
                "heading": pos[2], "eta_s": eta,
                "distance_m": haversine(amb["lat"], amb["lng"], lat, lng),
                "direction": ambulance_direction(pos[2]),
            }
            vehicle_routes[idx][str(aid)] = {
                "route_distance_m": along, "incoming": ambulance_incoming_approach(pos[2])
            }
        # ETA orders simultaneous arrivals only. Never let a speed update
        # steal a reservation or promote a newcomer ahead of a waiting unit.
        waiting = [aid for aid in previous if aid in candidates]
        ordered = sorted(candidates.values(), key=lambda c: c["eta_s"])
        waiting.extend(c["amb_id"] for c in ordered
                       if c["eta_s"] <= PREEMPT_ETA_S and c["amb_id"] not in previous)
        if waiting:
            CORRIDOR_QUEUES[jid] = waiting
        else:
            CORRIDOR_QUEUES.pop(jid, None)
        if ordered:
            winner = candidates[waiting[0]] if waiting else ordered[0]
            junction_corridor_grants[idx] = winner
            for aid in waiting[1:]:
                other = candidates[aid]
                if other["direction"] != winner["direction"]:
                    corridor_conflicts.append({
                        "junction_id": j.get("id", idx),
                        "winner_ambulance": winner["amb_id"],
                        "deferred_ambulance": other["amb_id"],
                        "winner_axis": "NS" if winner["direction"] == 0 else "EW",
                        "deferred_axis": "NS" if other["direction"] == 0 else "EW",
                        "winner_eta_s": round(winner["eta_s"], 1),
                        "deferred_eta_s": round(other["eta_s"], 1),
                    })

    prepared_inputs = []
    ppo_v3_batch_results = {}
    for idx, j in enumerate(junctions):
        j_id = j.get("id", idx)
        queues, waits = extract_approach_inputs(j)
        cam_entry = CAMERA_DEMAND_STORE.get(str(j_id))
        demand_source = "simulated"
        controller_health = "NOMINAL"
        fallback_reason = None
        cam_queues = {}
        if cam_entry:
            age_s = time.time() - cam_entry.get("updated_at", 0)
            if cam_entry.get("enabled", True) and age_s <= CAMERA_DEMAND_TTL_S:
                cam_queues = cam_entry.get("queues", {})
                for a in APPROACHES:
                    if a in cam_queues:
                        queues[a] = max(0.0, float(cam_queues[a]))
                        waits[a] = cam_entry["waits"].get(a, 0.0)
                demand_source = f"camera:{cam_entry.get('source', 'live')}"
            elif cam_entry.get("enabled", True) and age_s > CAMERA_DEMAND_TTL_S:
                controller_health = "FAILSAFE_LOCAL"
                fallback_reason = "camera_feed_expired"
        controller = JUNCTION_CONTROLLERS.get(j_id)
        prior = LATEST_JUNCTION_SIGNALS.get(str(j_id), {})
        if controller:
            for a in cam_queues.keys() - set(prior.get("camera_approaches", [])):
                controller["wait_s"][a] = 0.0
        prepared_inputs.append((j_id, queues, waits, demand_source, cam_queues, controller_health, fallback_reason))

    for store in (JUNCTION_CONTROLLERS, NORMAL_CONTROLLERS):
        for jid, *_ in prepared_inputs:
            state = store.get(jid)
            if state and state.get("policy_mode", policy_mode) != policy_mode:
                fresh = _new_junction_state()
                fresh["wait_s"] = state["wait_s"]
                fresh["safety"] = state["safety"]
                fresh["new_policy"] = True
                store[jid] = fresh
    # Copy the controller clock before the first override. The dashboard
    # advances independent queues with the same arrivals for the normal trip.
    if data.get("start_trip"):
        NORMAL_CONTROLLERS.clear()
        NORMAL_CONTROLLERS.update(copy.deepcopy(JUNCTION_CONTROLLERS))
    normal = {}
    if data.get("compare_trip"):
        normal_inputs = []
        for idx, (jid, queues, waits, _, camera, *_) in enumerate(prepared_inputs):
            supplied = junctions[idx].get("normal_queues") or {}
            try:
                q = {a: max(0, float(supplied.get(a, queues[a]))) for a in APPROACHES}
            except (AttributeError, ValueError, TypeError):
                return jsonify(error="normal_queues must contain numeric approach counts"), 400
            q.update(camera)
            red = NORMAL_CONTROLLERS.get(jid, {}).get("wait_s", waits).copy()
            normal_inputs.append((jid, q, red))
        if policy_mode == "ppo_v3":
            normal = step_ppo_v3_batch(normal_inputs, dt_s, cfg, controllers=NORMAL_CONTROLLERS)
        else:
            normal = {jid: step_active_policy(policy_mode, jid, q, w, dt_s, cfg,
                                              controllers=NORMAL_CONTROLLERS)
                      for jid, q, w in normal_inputs}
        for jid, result in normal.items():
            actual = apply_safety_interlock(jid, NORMAL_CONTROLLERS[jid],
                result["green_approaches"], dt_s, cfg, audit=False)
            result["green_approaches"] = actual["green_approaches"]
    previous_waits = {jid: JUNCTION_CONTROLLERS.get(jid, {}).get("wait_s", w).copy()
                      for jid, _, w, *_ in prepared_inputs}
    if policy_mode == "ppo_v3":
        # Keep all four observation/action slots stable during pre-emption.
        inputs = [(jid, q, w) for jid, q, w, *_ in prepared_inputs]
        ppo_v3_batch_results = step_ppo_v3_batch(inputs, dt_s, cfg, overridden=(
            set(CORRIDOR_QUEUES) | {row[0] for row in prepared_inputs if row[5] == "FAILSAFE_LOCAL"}
        ))

    signals = []
    active_wave_count = 0
    max_wait_active_count = 0
    clearance_active_count = 0
    failsafe_count = 0
    recovery_active_count = 0
    next_ahead = None

    for idx, j in enumerate(junctions):
        j_id, queues, waits, demand_source, cam_queues, controller_health, fallback_reason = prepared_inputs[idx]
        j_lat = float(j.get("lat", 0))
        j_lng = float(j.get("lng", 0))
        distance = haversine(amb_lat, amb_lng, j_lat, j_lng)
        grant = junction_corridor_grants.get(idx)
        on_route = grant is not None
        position = grant["position"] if on_route else None
        route_distance = grant["route_distance"] if on_route else None
        junction_heading = grant["heading"] if on_route else amb_heading
        eta_s = grant["eta_s"] if on_route else None
        if on_route:
            distance = grant["distance_m"]

        ahead = bool(len(active_ambulances) > 0 and on_route)
        spillback_blocked = extract_spillback_blocked(j, cfg)
        is_preempted = bool(on_route and j_id in CORRIDOR_QUEUES)

        if is_preempted:
            direction = ambulance_direction(junction_heading)
            action = direction
            mode = "RULE_HARD_LOCK" if distance <= AMBULANCE_AT_M else "RULE_OVERRIDE"
            reason = f"Ambulance {grant['amb_id']} ETA {eta_s:.1f}s — route green-wave pre-emption"
            green_approaches = corridor_green_approaches(direction)
            active_approach = "NS" if direction == 0 else "EW"
            override_info = record_emergency_override(
                j_id, green_approaches, dt_s, queues, waits, cfg
            )
            phase_duration_s = None
            elapsed_green_s = None
            remaining_green_s = None
            max_wait_triggered = False
            approach_queues = override_info["approach_queues"]
            approach_waits = override_info["approach_waits"]
            schedule = override_info["schedule"]
            spillback_gated = [a for a in green_approaches if a in spillback_blocked]
            green_approaches = [a for a in green_approaches if a not in spillback_blocked]
            if ambulance_incoming_approach(junction_heading) in spillback_gated:
                mode = "SPILLBACK_HOLD"
                reason = "Emergency approach blocked by downstream occupancy"
        else:
            if controller_health == "FAILSAFE_LOCAL":
                density_state = step_fixed_time_controller(
                    j_id, queues, waits, dt_s, cfg, stateful=True,
                    fixed_green_s=cfg["failsafe_fixed_green_s"],
                )
            else:
                density_state = ppo_v3_batch_results[j_id] if (policy_mode == "ppo_v3" and j_id in ppo_v3_batch_results) else step_active_policy(
                    policy_mode, j_id, queues, waits, dt_s, cfg, stateful=True
                )
            action = density_state["action"]
            active_approach = density_state["active_approach"]
            green_approaches = list(density_state["green_approaches"])
            mode, reason = normal_mode_and_reason(density_state)
            if controller_health == "FAILSAFE_LOCAL":
                mode = "FAILSAFE_LOCAL"
                reason = f"Fail-safe local plan ({fallback_reason}) — {reason}"
            phase_duration_s = density_state["phase_duration_s"]
            elapsed_green_s = density_state["elapsed_green_s"]
            remaining_green_s = density_state["remaining_green_s"]
            max_wait_triggered = density_state["max_wait_triggered"]
            approach_queues = density_state["approach_queues"]
            approach_waits = density_state["approach_waits"]
            schedule = density_state["schedule"]

            # Anti-spillback gating: keep downstream-blocked approaches red
            spillback_gated = [a for a in green_approaches if a in spillback_blocked]
            if spillback_gated:
                green_approaches = [a for a in green_approaches if a not in spillback_blocked]
                if not green_approaches:
                    alt = [a for a in APPROACHES if a not in spillback_blocked and queues[a] > 0]
                    if alt:
                        best_alt = max(alt, key=lambda a: (waits[a], queues[a]))
                        green_approaches = [best_alt]
                        active_approach = best_alt
                        action = APPROACH_TO_ACTION[best_alt]
                        reason = f"Anti-spillback gated {spillback_gated}; serving {best_alt}"
                    else:
                        mode = "SPILLBACK_HOLD"
                        active_approach = "NONE"
                        reason = f"Anti-spillback ALL_RED hold (downstream blocked: {spillback_gated})"

            if controller_health == "NOMINAL" and on_route and eta_s <= 30.0 and green_approaches:
                needed_approach = ambulance_incoming_approach(junction_heading)
                if needed_approach in green_approaches:
                    if policy_mode == "ppo_v3" and not density_state.get("ppo_fallback"):
                        mode = "PPO_V3_AMBULANCE_AWARE"
                    elif policy_mode == "ppo" and not density_state.get("ppo_fallback"):
                        mode = "PPO_AMBULANCE_AWARE"
                    elif policy_mode != "fixed_time" and controller_health != "FAILSAFE_LOCAL":
                        mode = "DENSITY_AMBULANCE_AWARE"
                    reason = (
                        f"On route (ETA {eta_s:.1f}s) — "
                        f"{APPROACH_LABELS[needed_approach]} green aligns with wave"
                    )
                else:
                    reason = f"On route (ETA {eta_s:.1f}s) — {reason}"

        # Track post-corridor recovery window
        j_state = JUNCTION_CONTROLLERS[j_id]
        safety_st = j_state.setdefault("safety", _new_safety_state())
        if not is_preempted and safety_st["preempt_active_prev"]:
            _record_safety_event("CORRIDOR_RECOVERY_START", j_id, f"Recovery window {cfg['recovery_duration_s']:.1f}s")
        target = recovery_target(safety_st, direction if is_preempted else None, queues,
                                 {a: max(previous_waits[j_id][a], waits[a]) for a in APPROACHES},
                                 spillback_blocked, dt_s, cfg)
        recovery_active = safety_st["recovery_remaining_s"] > 0.0
        recovery_remaining_s = round(safety_st["recovery_remaining_s"], 1)

        if target and controller_health == "NOMINAL":
            green_approaches = [target]
            active_approach = target
            action = APPROACH_TO_ACTION[target]
            mode = "CORRIDOR_RECOVERY"
            reason = f"Post-corridor recovery for {target}"
            remaining_green_s = recovery_remaining_s
            phase_duration_s = cfg["recovery_duration_s"]
            elapsed_green_s = phase_duration_s - remaining_green_s

        # Enforce MMU conflict check & mandatory YELLOW -> ALL_RED clearance interlock
        interlock = apply_safety_interlock(j_id, j_state, green_approaches, dt_s, cfg)
        phase_color = interlock["phase_color"]
        green_approaches = interlock["green_approaches"]
        # Only a displayed green can reset the accumulated red wait.
        j_state["wait_s"] = previous_waits[j_id]
        _advance_waits(j_state, green_approaches, queues, waits, dt_s)
        approach_waits = {a: round(w, 1) for a, w in j_state["wait_s"].items()}
        schedule = build_approach_schedule(queues, j_state["wait_s"], cfg, j_state["last_approach"])
        for item in schedule:
            item["is_active"] = item["approach"] in green_approaches
        if not green_approaches:
            active_approach = "NONE"
        elif len(green_approaches) == 1:
            active_approach = green_approaches[0]
        yellow_approaches = interlock["yellow_approaches"]
        pending_green = interlock["pending_green"]
        clearance_remaining_s = interlock["clearance_remaining_s"]
        if phase_color == "YELLOW":
            reason = f"YELLOW clearance ({clearance_remaining_s:.1f}s) {yellow_approaches} -> {pending_green}"
            clearance_active_count += 1
        elif phase_color == "ALL_RED" and interlock["mmu_ok"] and clearance_remaining_s > 0:
            reason = f"ALL-RED clearance ({clearance_remaining_s:.1f}s) before {pending_green}"
            clearance_active_count += 1
        elif not interlock["mmu_ok"]:
            mode = "MMU_FAULT_ALL_RED"
            reason = interlock["conflict_reason"]
            clearance_active_count += 1

        if controller_health == "FAILSAFE_LOCAL":
            failsafe_count += 1
        if recovery_active:
            recovery_active_count += 1
        if green_approaches and mode in ("RULE_HARD_LOCK", "RULE_OVERRIDE", "DENSITY_AMBULANCE_AWARE", "PPO_AMBULANCE_AWARE", "PPO_V3_AMBULANCE_AWARE"):
            active_wave_count += 1
        if max_wait_triggered:
            max_wait_active_count += 1

        if ahead and (next_ahead is None or route_distance < next_ahead["route_distance_m"]):
            next_ahead = {
                "id": j_id,
                "distance_m": round(distance, 1),
                "route_distance_m": round(route_distance, 1),
                "eta_s": round(eta_s, 1),
                "mode": mode,
                "action_name": ACTION_NAMES[action],
                "active_approach": active_approach,
                "phase_color": phase_color,
                "green_approaches": green_approaches,
                "yellow_approaches": yellow_approaches,
                "clearance_remaining_s": clearance_remaining_s,
                "phase_duration_s": phase_duration_s,
                "remaining_green_s": remaining_green_s,
            }

        sig_payload = {
            "id": j_id,
            "action": action,
            "action_name": ACTION_NAMES[action],
            "mode": mode,
            "reason": reason,
            "distance_m": round(distance, 1),
            "route_distance_m": round(route_distance, 1) if route_distance is not None else None,
            "eta_s": round(eta_s, 1) if eta_s is not None else None,
            "route_distance_from_path_m": round(position[0], 1) if position else None,
            "ahead": ahead,
            "active_approach": active_approach,
            "phase_color": phase_color,
            "green_approaches": green_approaches,
            "yellow_approaches": yellow_approaches,
            "pending_green": pending_green,
            "clearance_remaining_s": clearance_remaining_s,
            "mmu_ok": interlock["mmu_ok"],
            "recovery_active": recovery_active,
            "recovery_remaining_s": recovery_remaining_s,
            "spillback_gated": spillback_gated,
            "controller_health": controller_health,
            "fallback_reason": fallback_reason,
            "phase_duration_s": phase_duration_s,
            "elapsed_green_s": elapsed_green_s,
            "remaining_green_s": remaining_green_s,
            "max_wait_triggered": max_wait_triggered,
            "approach_queues": approach_queues,
            "approach_waits": approach_waits,
            "schedule": schedule,
            "demand_source": demand_source,
            "camera_approaches": list(cam_queues),
        }
        sig_payload["ambulance_routes"] = vehicle_routes[idx]
        sig_payload["granted_ambulance"] = grant["amb_id"] if is_preempted and mode != "SPILLBACK_HOLD" else None
        if j_id in normal:
            sig_payload["normal"] = {key: normal[j_id][key] for key in ("green_approaches", "approach_queues")}
        JUNCTION_CONTROLLERS[j_id]["policy_mode"] = policy_mode
        if j_id in normal:
            NORMAL_CONTROLLERS[j_id]["policy_mode"] = policy_mode
        signals.append(sig_payload)
        audit_entry = append_signal_audit(
            j_id,
            phase_color=phase_color,
            green_approaches=green_approaches,
            yellow_approaches=yellow_approaches,
            mode=mode,
            mmu_ok=interlock["mmu_ok"],
        )
        sig_payload["signal_proof"] = audit_entry
        LATEST_JUNCTION_SIGNALS[str(j_id)] = {
            "junction_id": j_id,
            "mode": mode,
            "active_approach": active_approach,
            "phase_color": phase_color,
            "green_approaches": green_approaches,
            "yellow_approaches": yellow_approaches,
            "clearance_remaining_s": clearance_remaining_s,
            "recovery_active": recovery_active,
            "spillback_gated": spillback_gated,
            "controller_health": controller_health,
            "mmu_ok": interlock["mmu_ok"],
            "action_name": ACTION_NAMES[action],
            "demand_source": demand_source,
            "camera_approaches": list(cam_queues),
            "signal_proof": audit_entry,
            "updated_at": time.time(),
        }

    fallback = ((policy_mode == "ppo" and get_ppo_model() is None)
                or (policy_mode == "ppo_v3" and get_ppo_v3_model() is None))
    return jsonify({
        "signals": signals,
        "corridor_summary": {
            "active_wave_count": active_wave_count,
            "max_wait_active_count": max_wait_active_count,
            "clearance_active_count": clearance_active_count,
            "recovery_active_count": recovery_active_count,
            "failsafe_count": failsafe_count,
            "mmu_fault_count": MMU_FAULT_COUNT,
            "route_junction_count": len(junction_corridor_grants),
            "next_junction": next_ahead,
            "model": "density_fair_4phase" if fallback or policy_mode == "density_fair" else policy_mode,
            "policy_mode": policy_mode,
            "ppo_available": get_ppo_model() is not None,
            "ppo_v3_available": get_ppo_v3_model() is not None,
            "conflicts": corridor_conflicts,
            "config": cfg,
            "camera_feed_count": sum(v["active"] for v in _serialize_camera_feeds().values()),
        },
    })


def _serialize_camera_feeds():
    now = time.time()
    feeds = {}
    for j_key, entry in CAMERA_DEMAND_STORE.copy().items():
        age_s = round(max(0.0, now - entry.get("updated_at", now)), 1)
        feeds[j_key] = {
            **entry,
            "age_s": age_s,
            "active": bool(entry.get("enabled", True) and age_s <= CAMERA_DEMAND_TTL_S),
        }
    return feeds


@app.route("/camera-demand", methods=["GET", "POST"])
def camera_demand():
    """Receive or inspect camera-derived N/S/E/W vehicle queue counts per junction."""
    if request.method == "GET":
        return jsonify({"feeds": _serialize_camera_feeds()})

    data = request.json or {}
    j_id = str(data.get("junction_id", 0)).upper().removeprefix("J")
    raw_queues = data.get("queues", {})
    raw_waits = data.get("waits", {})
    if not j_id.isdecimal() or not isinstance(raw_queues, dict) or not isinstance(raw_waits, dict):
        return jsonify(error="Invalid junction, queues or waits"), 400
    j_id = int(j_id)
    queues, waits = {}, {}
    for a in APPROACHES:
        key = a.lower()
        value = raw_queues.get(a, raw_queues.get(key, data.get(f"{key}_queue")))
        if value is None:
            continue
        try:
            q = float(value)
            wait = float(raw_waits.get(a, raw_waits.get(key, data.get(f"{key}_wait", 0))))
            if not (math.isfinite(q) and math.isfinite(wait) and min(q, wait) >= 0):
                raise ValueError
            queues[a] = round(q)
            waits[a] = wait if queues[a] else 0
        except (TypeError, ValueError, OverflowError):
            return jsonify(error=f"Invalid demand for {a}"), 400
    if not queues:
        return jsonify(error="Missing approach counts"), 400
    previous = CAMERA_DEMAND_STORE.get(str(j_id), {})
    entry = {
        "junction_id": j_id,
        "queues": queues,
        "waits": waits,
        "entries": data.get("entries", {}),
        "frames_analyzed": data.get("frames_analyzed", 0),
        "source": str(data.get("source", "camera")),
        "timestamp": data.get("timestamp", ""),
        "enabled": previous.get("enabled", True),
        "updated_at": time.time(),
    }
    CAMERA_DEMAND_STORE[str(j_id)] = entry
    return jsonify({"status": "ok", "feed": _serialize_camera_feeds()[str(j_id)]})


@app.route("/camera-demand/toggle", methods=["POST"])
def toggle_camera_demand():
    """Enable or disable live camera queue override for a junction."""
    data = request.json or {}
    j_key = str(data.get("junction_id", 0)).upper().removeprefix("J")
    if j_key not in CAMERA_DEMAND_STORE:
        return jsonify({"error": f"No camera demand recorded for junction {j_key}"}), 404
    enabled = bool(data.get("enabled", not CAMERA_DEMAND_STORE[j_key].get("enabled", True)))
    CAMERA_DEMAND_STORE[j_key]["enabled"] = enabled
    return jsonify({"status": "ok", "feed": _serialize_camera_feeds()[j_key]})


@app.route("/signal-state", methods=["GET"])
@app.route("/signal-state/<junction_id>", methods=["GET"])
def signal_state(junction_id=None):
    """Expose latest junction signal state for signal-aware violation monitoring."""
    approach = (request.args.get("approach") or "N").strip().upper()
    if junction_id is None:
        return jsonify({"junctions": LATEST_JUNCTION_SIGNALS})

    if approach not in APPROACHES:
        return jsonify(error="Invalid approach"), 400
    try:
        normalized_id = str(_junction_id(junction_id))
    except ValueError:
        return jsonify(error="Invalid junction ID"), 400

    at_ts_ms = request.args.get("at_ts_ms")
    if at_ts_ms is not None:
        try:
            skew_ms = int(request.args.get("skew_ms", 250))
            max_stale_raw = request.args.get("max_stale_ms")
            max_stale_ms = int(max_stale_raw) if max_stale_raw is not None else None
            resolved = lookup_signal_at_time(normalized_id, int(at_ts_ms), approach=approach, skew_ms=skew_ms, max_stale_ms=max_stale_ms, use_cache=False)
        except ValueError:
            return jsonify(error="at_ts_ms, skew_ms and max_stale_ms must be integers"), 400
        if not resolved:
            return jsonify(junction_id=junction_id, approach=approach, signal_state="UNKNOWN",
                           verification_status="UNKNOWN", reason="no_history",
                           mode="UNTRACKED", green_approaches=[], signal_proof=None)
        proof = resolved["proof"]
        return jsonify({
            **resolved,
            "mode": proof["mode"] if proof else "UNVERIFIED",
            "phase_color": proof["phase_color"] if proof else "UNKNOWN",
            "green_approaches": proof["green_approaches"] if proof else [],
            "yellow_approaches": proof["yellow_approaches"] if proof else [],
            "signal_proof": proof,
        })

    state = LATEST_JUNCTION_SIGNALS.get(normalized_id)
    if not state or time.time() - state["updated_at"] > SIGNAL_TTL_S:
        return jsonify(junction_id=junction_id, approach=approach, signal_state="UNKNOWN",
                       mode="STALE" if state else "UNTRACKED", green_approaches=[])

    green_set = set(state.get("green_approaches") or [])
    yellow_set = set(state.get("yellow_approaches") or [])
    phase_color = state.get("phase_color", "GREEN")
    if approach in green_set:
        signal_color = "GREEN"
    elif approach in yellow_set:
        signal_color = "YELLOW"
    elif phase_color == "ALL_RED":
        signal_color = "ALL_RED"
    else:
        signal_color = "RED"
    return jsonify({
        **state,
        "approach": approach,
        "signal_state": signal_color,
    })


@app.route("/signal-audit/<junction_id>", methods=["GET"])
def signal_audit_endpoint(junction_id):
    """Return tamper-evident hash-chained signal-phase audit log (or timestamp lookup)."""
    try:
        j_key = str(_junction_id(junction_id))
    except ValueError:
        return jsonify(error="Invalid junction ID"), 400
    at_ts_ms = request.args.get("at_ts_ms")
    if at_ts_ms is not None:
        approach = (request.args.get("approach") or "N").strip().upper()
        if approach not in APPROACHES:
            return jsonify(error="Invalid approach"), 400
        try:
            skew_ms = int(request.args.get("skew_ms", 250))
            resolved = lookup_signal_at_time(j_key, int(at_ts_ms), approach=approach, skew_ms=skew_ms, use_cache=False)
        except ValueError:
            return jsonify(error="at_ts_ms and skew_ms must be integers"), 400
        if not resolved:
            return jsonify(error="No audit entries for junction"), 404
        return jsonify(resolved)
    try:
        limit = max(1, min(500, int(request.args.get("limit", 100))))
    except ValueError:
        return jsonify(error="limit must be an integer"), 400
    chain = SIGNAL_AUDIT_LOGS.get(j_key, {"entries": [], "anchor_hash": GENESIS_HASH})
    verification = verify_signal_chain(j_key)
    return jsonify({
        **verification,
        "anchor_hash": chain["anchor_hash"],
        "entries": chain["entries"][-limit:],
    })


@app.route("/signal-audit/<junction_id>/verify", methods=["GET"])
def signal_audit_verify_endpoint(junction_id):
    """Verify hash linkage and HMAC-SHA256 signatures across a junction's signal audit chain."""
    try:
        j_key = str(_junction_id(junction_id))
    except ValueError:
        return jsonify(error="Invalid junction ID"), 400
    return jsonify(verify_signal_chain(j_key))


@app.route("/signal-audit/verify-entry", methods=["POST"])
def signal_audit_verify_entry_endpoint():
    """Verify a single signed signal-phase audit entry (used by enforcement bundle verification)."""
    entry = request.json or {}
    ok, reason = verify_signal_entry(entry)
    return jsonify({"valid": ok, "reason": reason, "entry_hash": entry.get("entry_hash")}), (200 if ok else 409)


_DRIVER_LOGIN_ATTEMPTS = {}
_DRIVER_LOGIN_LOCK = threading.Lock()


@app.route("/auth/driver-login", methods=["POST"])
def driver_login():
    """Authenticate an emergency vehicle driver and issue a signed dispatch token (rate limited)."""
    client_ip = request.remote_addr or "unknown"
    now = time.time()
    with _DRIVER_LOGIN_LOCK:
        hits = [t for t in _DRIVER_LOGIN_ATTEMPTS.get(client_ip, []) if now - t < 60.0]
        if len(hits) >= 20:
            _DRIVER_LOGIN_ATTEMPTS[client_ip] = hits
            return jsonify(error="Too many login attempts; retry shortly"), 429
        hits.append(now)
        _DRIVER_LOGIN_ATTEMPTS[client_ip] = hits
    data = request.json or {}
    driver_id = str(data.get("driver_id", "")).strip()
    password = str(data.get("password", ""))
    if not (hmac.compare_digest(driver_id.encode(), DRIVER_ID.encode()) and _verify_driver_password(password)):
        return jsonify(error="Invalid credentials"), 401
    token, exp = issue_dispatch_token(driver_id, role="driver")
    resp = jsonify({
        "driver_id": driver_id,
        "role": "driver",
        "dispatch_token": token,
        "expires_at": exp,
        "dispatch_auth_required": DISPATCH_AUTH_REQUIRED,
    })
    resp.set_cookie(
        DISPATCH_COOKIE,
        token,
        httponly=True,
        samesite="Lax",
        max_age=DISPATCH_TOKEN_TTL_S,
        secure=os.environ.get("FLASK_ENV") == "production",
    )
    return resp


@app.route("/auth/driver-logout", methods=["POST"])
def driver_logout():
    token = _extract_request_dispatch_token(request.get_json(silent=True))
    if verify_dispatch_token(token):
        REVOKED_DISPATCH_TOKENS.add(token)
    resp = jsonify({"ok": True})
    resp.delete_cookie(DISPATCH_COOKIE)
    return resp


@app.route("/auth/driver-me", methods=["GET"])
def driver_me():
    token = _extract_request_dispatch_token()
    claims = verify_dispatch_token(token)
    if not claims:
        return jsonify(error="Sign in required"), 401
    return jsonify({
        "driver_id": claims["driver_id"],
        "role": claims["role"],
        "expires_at": claims["exp"],
        "dispatch_auth_required": DISPATCH_AUTH_REQUIRED,
    })


@app.route("/safety-status", methods=["GET"])
def safety_status():
    """Return MMU conflict monitor health, clearance intervals, and recent safety events."""
    return jsonify({
        "mmu_fault_count": MMU_FAULT_COUNT,
        "clearance_config": {
            "enable_clearance": SIGNAL_CONFIG["enable_clearance"],
            "yellow_s": SIGNAL_CONFIG["yellow_s"],
            "all_red_s": SIGNAL_CONFIG["all_red_s"],
            "recovery_duration_s": SIGNAL_CONFIG["recovery_duration_s"],
            "spillback_threshold": SIGNAL_CONFIG["spillback_threshold"],
            "failsafe_fixed_green_s": SIGNAL_CONFIG["failsafe_fixed_green_s"],
        },
        "route_cache_size": len(ROUTE_CACHE),
        "recent_events": SAFETY_EVENTS[-20:],
    })


@app.route("/integration/overview", methods=["GET"])
def integration_overview():
    """Unified control-center summary combining camera feeds, signals, and e-challans."""
    enforcement = {"available": False, "summary": None, "recent": []}
    try:
        resp = requests.get(f"{ENFORCEMENT_API_URL}/api/public-summary", timeout=2.5)
        if resp.status_code == 200:
            payload = resp.json()
            enforcement = {
                "available": True,
                "summary": payload.get("summary"),
                "recent": payload.get("recent", []),
            }
    except Exception as exc:
        enforcement["error"] = str(exc)

    return jsonify({
        "camera_feeds": _serialize_camera_feeds(),
        "junction_signals": LATEST_JUNCTION_SIGNALS,
        "enforcement": enforcement,
        "policy_mode": ACTIVE_POLICY_MODE,
        "ppo_available": get_ppo_model() is not None,
        "ppo_v3_available": get_ppo_v3_model() is not None,
    })


@app.route("/policy-mode", methods=["GET", "POST"])
def policy_mode_endpoint():
    """Inspect or switch the active normal-mode signal controller."""
    global ACTIVE_POLICY_MODE
    if request.method == "POST":
        data = request.json or {}
        requested = str(data.get("policy_mode", "")).strip().lower()
        if requested not in POLICY_MODES:
            return jsonify({"error": f"Invalid policy_mode. Choose from {POLICY_MODES}"}), 400
        ACTIVE_POLICY_MODE = requested
    return jsonify({
        "policy_mode": ACTIVE_POLICY_MODE,
        "available_modes": list(POLICY_MODES),
        "ppo_available": get_ppo_model() is not None,
        "ppo_v3_available": get_ppo_v3_model() is not None,
        "ppo_model_path": os.path.basename(PPO_MODEL_PATH),
        "ppo_v3_model_path": os.path.basename(PPO_V3_MODEL_PATH),
    })


@app.route("/benchmark-policies", methods=["GET"])
def benchmark_policies_endpoint():
    """Run deterministic 4-junction corridor benchmark (pass ?mode=multiseed for 5-seed paper table)."""
    from benchmark_policies import run_policy_benchmark, run_multiseed_benchmark
    mode = (request.args.get("mode") or "single").strip().lower()
    try:
        seed = int(request.args.get("seed", 42))
        steps = max(60, min(360, int(request.args.get("steps", 180))))
    except ValueError:
        return jsonify(error="steps and seed must be integers"), 400
    if mode == "multiseed":
        return jsonify(run_multiseed_benchmark(steps=steps))
    return jsonify(run_policy_benchmark(steps=steps, seed=seed))


if __name__ == "__main__":
    get_ppo_model()
    get_ppo_v3_model()
    app.run(debug=False, use_reloader=False)
