"""
Persistent, append-only SQLite store for Green Corridor signal-phase audit logs.

Guarantees:
- WAL mode + FULL synchronous durability across restarts.
- Atomic `BEGIN IMMEDIATE` transactions + RLock + `PRIMARY KEY (junction_id, seq)`
  preventing duplicate sequence numbers or broken hash links under concurrency.
- Append-only UPDATE guard trigger on `signal_audit_entries`.
- Rotation preserves `anchor_seq`, `anchor_hash`, and contiguous sequence numbering.
- Never silently resets or regenerates a corrupted database: fails closed with
  explicit `corrupt=True` state so callers return `INVALID` / `UNKNOWN`.
"""

import json
import os
import sqlite3
import threading

GENESIS_HASH = "0" * 64


class SQLiteSignalAuditStore:
    def __init__(self, db_path, max_entries=5000, sign_meta_fn=None, checkpoint_path=None):
        self.db_path = os.path.abspath(db_path)
        self.max_entries = max(1, int(max_entries))
        self._sign_meta_fn = sign_meta_fn
        self.checkpoint_path = os.path.abspath(checkpoint_path) if checkpoint_path else None
        self._lock = threading.RLock()
        self.corrupt = False
        self.corrupt_reason = None
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        if self.checkpoint_path:
            os.makedirs(os.path.dirname(self.checkpoint_path), exist_ok=True)
        self._init_schema()

    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=10.0, isolation_level=None)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=FULL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            return conn
        except Exception:
            conn.close()
            raise

    def _init_schema(self):
        with self._lock:
            conn = None
            try:
                conn = self._connect()
                check = conn.execute("PRAGMA integrity_check;").fetchone()
                if not check or check[0] != "ok":
                    self.corrupt = True
                    self.corrupt_reason = f"SQLite integrity_check failed: {check[0] if check else 'unknown'}"
                    return
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS signal_audit_meta (
                        junction_id TEXT PRIMARY KEY,
                        anchor_hash TEXT NOT NULL,
                        anchor_seq INTEGER NOT NULL,
                        next_seq INTEGER NOT NULL,
                        last_state_sig TEXT,
                        meta_sig TEXT
                    );
                    """
                )
                # Seamless migration for pre-Phase-3 databases lacking meta_sig
                cols = {r[1] for r in conn.execute("PRAGMA table_info(signal_audit_meta);").fetchall()}
                if "meta_sig" not in cols:
                    conn.execute("ALTER TABLE signal_audit_meta ADD COLUMN meta_sig TEXT;")
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS signal_audit_entries (
                        junction_id TEXT NOT NULL,
                        seq INTEGER NOT NULL,
                        ts_ms INTEGER NOT NULL,
                        phase_color TEXT NOT NULL,
                        green_approaches TEXT NOT NULL,
                        yellow_approaches TEXT NOT NULL,
                        mode TEXT NOT NULL,
                        mmu_ok INTEGER NOT NULL,
                        prev_hash TEXT NOT NULL,
                        entry_hash TEXT NOT NULL,
                        sig TEXT NOT NULL,
                        PRIMARY KEY (junction_id, seq)
                    );
                    """
                )
                conn.execute(
                    """
                    CREATE TRIGGER IF NOT EXISTS trg_signal_audit_no_update
                    BEFORE UPDATE ON signal_audit_entries
                    BEGIN
                        SELECT RAISE(ABORT, 'signal_audit_entries is append-only');
                    END;
                    """
                )
                self.corrupt = False
                self.corrupt_reason = None
            except sqlite3.DatabaseError as exc:
                self.corrupt = True
                self.corrupt_reason = f"SQLite error: {exc}"
            finally:
                if conn is not None:
                    conn.close()

    def _write_external_checkpoint(self, junction_id, seq, entry_hash, next_seq, anchor_seq, anchor_hash):
        """Atomically persist a signed external checkpoint JSON outside SQLite."""
        data = {}
        if os.path.exists(self.checkpoint_path):
            try:
                with open(self.checkpoint_path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    data = loaded
            except (OSError, ValueError):
                data = {}
        sig = (
            self._sign_meta_fn(str(junction_id), int(next_seq), int(anchor_seq), str(anchor_hash), str(entry_hash))
            if self._sign_meta_fn is not None
            else None
        )
        data[str(junction_id)] = {
            "junction_id": str(junction_id),
            "seq": int(seq),
            "entry_hash": str(entry_hash),
            "next_seq": int(next_seq),
            "anchor_seq": int(anchor_seq),
            "anchor_hash": str(anchor_hash),
            "sig": sig,
        }
        tmp_path = self.checkpoint_path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, sort_keys=True, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, self.checkpoint_path)

    def read_external_checkpoint(self, junction_id):
        """Return signed external checkpoint dict for `junction_id`, or None if absent."""
        if not self.checkpoint_path or not os.path.exists(self.checkpoint_path):
            return None
        try:
            with open(self.checkpoint_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return {"_corrupt": True}
            return data.get(str(junction_id))
        except (OSError, ValueError):
            return {"_corrupt": True}

    @staticmethod
    def _row_to_entry(row):
        return {
            "junction_id": str(row["junction_id"]),
            "seq": int(row["seq"]),
            "ts_ms": int(row["ts_ms"]),
            "phase_color": str(row["phase_color"]),
            "green_approaches": json.loads(row["green_approaches"]),
            "yellow_approaches": json.loads(row["yellow_approaches"]),
            "mode": str(row["mode"]),
            "mmu_ok": bool(row["mmu_ok"]),
            "prev_hash": str(row["prev_hash"]),
            "entry_hash": str(row["entry_hash"]),
            "sig": str(row["sig"]),
        }

    def load_all(self):
        """Load all junction chains into the in-memory dict shape used by verify/lookup."""
        with self._lock:
            if self.corrupt:
                return None, self.corrupt_reason
            conn = None
            try:
                conn = self._connect()
                check = conn.execute("PRAGMA integrity_check;").fetchone()
                if not check or check[0] != "ok":
                    self.corrupt = True
                    self.corrupt_reason = f"SQLite integrity_check failed: {check[0] if check else 'unknown'}"
                    return None, self.corrupt_reason
                chains = {}
                meta_rows = conn.execute(
                    "SELECT junction_id, anchor_hash, anchor_seq, next_seq, last_state_sig, meta_sig FROM signal_audit_meta"
                ).fetchall()
                for mr in meta_rows:
                    j_key = str(mr["junction_id"])
                    raw_sig = json.loads(mr["last_state_sig"]) if mr["last_state_sig"] else None
                    if raw_sig is not None:
                        last_sig = (
                            str(raw_sig[0]),
                            tuple(raw_sig[1]),
                            tuple(raw_sig[2]),
                            str(raw_sig[3]),
                            bool(raw_sig[4]),
                        )
                    else:
                        last_sig = None
                    chains[j_key] = {
                        "anchor_hash": str(mr["anchor_hash"]),
                        "anchor_seq": int(mr["anchor_seq"]),
                        "next_seq": int(mr["next_seq"]),
                        "last_state_sig": last_sig,
                        "meta_sig": str(mr["meta_sig"]) if mr["meta_sig"] is not None else None,
                        "entries": [],
                    }
                entry_rows = conn.execute(
                    """
                    SELECT junction_id, seq, ts_ms, phase_color, green_approaches, yellow_approaches,
                           mode, mmu_ok, prev_hash, entry_hash, sig
                    FROM signal_audit_entries
                    ORDER BY junction_id ASC, seq ASC
                    """
                ).fetchall()
                for er in entry_rows:
                    j_key = str(er["junction_id"])
                    if j_key not in chains:
                        chains[j_key] = {
                            "anchor_hash": GENESIS_HASH,
                            "anchor_seq": 0,
                            "next_seq": int(er["seq"]) + 1,
                            "last_state_sig": None,
                            "entries": [],
                        }
                    chains[j_key]["entries"].append(self._row_to_entry(er))
                return chains, None
            except (sqlite3.DatabaseError, ValueError, TypeError) as exc:
                self.corrupt = True
                self.corrupt_reason = f"SQLite read error: {exc}"
                return None, self.corrupt_reason
            finally:
                if conn is not None:
                    conn.close()

    def _write_external_checkpoint(self, junction_id, seq, entry_hash, next_seq, anchor_seq, anchor_hash):
        """Atomically persist a signed external checkpoint JSON outside SQLite."""
        data = {}
        if os.path.exists(self.checkpoint_path):
            try:
                with open(self.checkpoint_path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    data = loaded
            except (OSError, ValueError):
                data = {}
        sig = (
            self._sign_meta_fn(str(junction_id), int(next_seq), int(anchor_seq), str(anchor_hash), str(entry_hash))
            if self._sign_meta_fn is not None
            else None
        )
        data[str(junction_id)] = {
            "junction_id": str(junction_id),
            "seq": int(seq),
            "entry_hash": str(entry_hash),
            "next_seq": int(next_seq),
            "anchor_seq": int(anchor_seq),
            "anchor_hash": str(anchor_hash),
            "sig": sig,
        }
        tmp_path = self.checkpoint_path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, sort_keys=True, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, self.checkpoint_path)

    def read_external_checkpoint(self, junction_id):
        """Return signed external checkpoint dict for `junction_id`, or None if absent."""
        if not self.checkpoint_path or not os.path.exists(self.checkpoint_path):
            return None
        try:
            with open(self.checkpoint_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return {"_corrupt": True}
            return data.get(str(junction_id))
        except (OSError, ValueError):
            return {"_corrupt": True}

    def load_junction(self, junction_id):
        """Load one junction chain directly from SQLite (detecting external tampering/missing rows)."""
        with self._lock:
            if self.corrupt:
                return None, self.corrupt_reason
            j_key = str(junction_id)
            conn = None
            try:
                conn = self._connect()
                mr = conn.execute(
                    "SELECT junction_id, anchor_hash, anchor_seq, next_seq, last_state_sig, meta_sig FROM signal_audit_meta WHERE junction_id = ?",
                    (j_key,),
                ).fetchone()
                entry_rows = conn.execute(
                    """
                    SELECT junction_id, seq, ts_ms, phase_color, green_approaches, yellow_approaches,
                           mode, mmu_ok, prev_hash, entry_hash, sig
                    FROM signal_audit_entries
                    WHERE junction_id = ?
                    ORDER BY seq ASC
                    """,
                    (j_key,),
                ).fetchall()
                if mr is None and not entry_rows:
                    return None, None
                raw_sig = json.loads(mr["last_state_sig"]) if (mr and mr["last_state_sig"]) else None
                last_sig = (
                    (str(raw_sig[0]), tuple(raw_sig[1]), tuple(raw_sig[2]), str(raw_sig[3]), bool(raw_sig[4]))
                    if raw_sig is not None
                    else None
                )
                chain = {
                    "anchor_hash": str(mr["anchor_hash"]) if mr else GENESIS_HASH,
                    "anchor_seq": int(mr["anchor_seq"]) if mr else 0,
                    "next_seq": int(mr["next_seq"]) if mr else (int(entry_rows[-1]["seq"]) + 1 if entry_rows else 0),
                    "last_state_sig": last_sig,
                    "meta_sig": str(mr["meta_sig"]) if (mr and mr["meta_sig"] is not None) else None,
                    "entries": [self._row_to_entry(er) for er in entry_rows],
                }
                return chain, None
            except (sqlite3.DatabaseError, ValueError, TypeError) as exc:
                self.corrupt = True
                self.corrupt_reason = f"SQLite read error: {exc}"
                return None, self.corrupt_reason
            finally:
                if conn is not None:
                    conn.close()

    def _write_external_checkpoint(self, junction_id, seq, entry_hash, next_seq, anchor_seq, anchor_hash):
        """Atomically persist a signed external checkpoint JSON outside SQLite."""
        data = {}
        if os.path.exists(self.checkpoint_path):
            try:
                with open(self.checkpoint_path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    data = loaded
            except (OSError, ValueError):
                data = {}
        sig = (
            self._sign_meta_fn(str(junction_id), int(next_seq), int(anchor_seq), str(anchor_hash), str(entry_hash))
            if self._sign_meta_fn is not None
            else None
        )
        data[str(junction_id)] = {
            "junction_id": str(junction_id),
            "seq": int(seq),
            "entry_hash": str(entry_hash),
            "next_seq": int(next_seq),
            "anchor_seq": int(anchor_seq),
            "anchor_hash": str(anchor_hash),
            "sig": sig,
        }
        tmp_path = self.checkpoint_path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, sort_keys=True, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, self.checkpoint_path)

    def read_external_checkpoint(self, junction_id):
        """Return signed external checkpoint dict for `junction_id`, or None if absent."""
        if not self.checkpoint_path or not os.path.exists(self.checkpoint_path):
            return None
        try:
            with open(self.checkpoint_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return {"_corrupt": True}
            return data.get(str(junction_id))
        except (OSError, ValueError):
            return {"_corrupt": True}

    def append_atomic(self, junction_id, state_sig, build_entry_fn, max_entries=None):
        """
        Atomically append a new chained audit entry inside BEGIN IMMEDIATE.
        `build_entry_fn(seq, prev_hash)` returns the full signed entry dict.
        Returns (entry, chain_after_append) or raises RuntimeError if DB is corrupt.
        """
        limit = max(1, int(max_entries if max_entries is not None else self.max_entries))
        j_key = str(junction_id)
        with self._lock:
            if self.corrupt:
                raise RuntimeError(f"Signal audit store is corrupted: {self.corrupt_reason}")
            conn = None
            try:
                conn = self._connect()
                conn.execute("BEGIN IMMEDIATE;")
                mr = conn.execute(
                    "SELECT anchor_hash, anchor_seq, next_seq, last_state_sig FROM signal_audit_meta WHERE junction_id = ?",
                    (j_key,),
                ).fetchone()
                if mr is None:
                    anchor_hash = GENESIS_HASH
                    anchor_seq = 0
                    next_seq = 0
                    last_sig = None
                else:
                    anchor_hash = str(mr["anchor_hash"])
                    anchor_seq = int(mr["anchor_seq"])
                    next_seq = int(mr["next_seq"])
                    raw_sig = json.loads(mr["last_state_sig"]) if mr["last_state_sig"] else None
                    last_sig = (
                        (str(raw_sig[0]), tuple(raw_sig[1]), tuple(raw_sig[2]), str(raw_sig[3]), bool(raw_sig[4]))
                        if raw_sig is not None
                        else None
                    )

                last_row = conn.execute(
                    """
                    SELECT junction_id, seq, ts_ms, phase_color, green_approaches, yellow_approaches,
                           mode, mmu_ok, prev_hash, entry_hash, sig
                    FROM signal_audit_entries
                    WHERE junction_id = ?
                    ORDER BY seq DESC
                    LIMIT 1
                    """,
                    (j_key,),
                ).fetchone()

                if last_row is not None and last_sig == state_sig:
                    entry = self._row_to_entry(last_row)
                    conn.execute("COMMIT;")
                    return entry

                prev_hash = str(last_row["entry_hash"]) if last_row is not None else anchor_hash
                last_ts_ms = int(last_row["ts_ms"]) if last_row is not None else None
                entry = build_entry_fn(next_seq, prev_hash, last_ts_ms)
                conn.execute(
                    """
                    INSERT INTO signal_audit_entries (
                        junction_id, seq, ts_ms, phase_color, green_approaches, yellow_approaches,
                        mode, mmu_ok, prev_hash, entry_hash, sig
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        j_key,
                        int(entry["seq"]),
                        int(entry["ts_ms"]),
                        str(entry["phase_color"]),
                        json.dumps(entry["green_approaches"]),
                        json.dumps(entry["yellow_approaches"]),
                        str(entry["mode"]),
                        1 if entry["mmu_ok"] else 0,
                        str(entry["prev_hash"]),
                        str(entry["entry_hash"]),
                        str(entry["sig"]),
                    ),
                )
                next_seq += 1

                # Rotate oldest retained entries while advancing anchor_hash & anchor_seq atomically.
                count = conn.execute(
                    "SELECT COUNT(*) FROM signal_audit_entries WHERE junction_id = ?",
                    (j_key,),
                ).fetchone()[0]
                while count > limit:
                    oldest = conn.execute(
                        "SELECT seq, entry_hash FROM signal_audit_entries WHERE junction_id = ? ORDER BY seq ASC LIMIT 1",
                        (j_key,),
                    ).fetchone()
                    conn.execute(
                        "DELETE FROM signal_audit_entries WHERE junction_id = ? AND seq = ?",
                        (j_key, int(oldest["seq"])),
                    )
                    anchor_hash = str(oldest["entry_hash"])
                    anchor_seq = int(oldest["seq"]) + 1
                    count -= 1

                sig_json = json.dumps([state_sig[0], list(state_sig[1]), list(state_sig[2]), state_sig[3], bool(state_sig[4])])
                head_hash = str(entry["entry_hash"])
                meta_sig = None
                if self._sign_meta_fn is not None:
                    meta_sig = self._sign_meta_fn(j_key, next_seq, anchor_seq, anchor_hash, head_hash)
                conn.execute(
                    """
                    INSERT INTO signal_audit_meta (junction_id, anchor_hash, anchor_seq, next_seq, last_state_sig, meta_sig)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(junction_id) DO UPDATE SET
                        anchor_hash = excluded.anchor_hash,
                        anchor_seq = excluded.anchor_seq,
                        next_seq = excluded.next_seq,
                        last_state_sig = excluded.last_state_sig,
                        meta_sig = excluded.meta_sig
                    """,
                    (j_key, anchor_hash, anchor_seq, next_seq, sig_json, meta_sig),
                )
                conn.execute("COMMIT;")
                if self.checkpoint_path:
                    self._write_external_checkpoint(j_key, int(entry["seq"]), head_hash, next_seq, anchor_seq, anchor_hash)
                return entry
            except sqlite3.DatabaseError as exc:
                if conn is not None:
                    try:
                        conn.execute("ROLLBACK;")
                    except sqlite3.Error:
                        pass
                self.corrupt = True
                self.corrupt_reason = f"SQLite write error: {exc}"
                raise RuntimeError(self.corrupt_reason) from exc
            finally:
                if conn is not None:
                    conn.close()

    def _write_external_checkpoint(self, junction_id, seq, entry_hash, next_seq, anchor_seq, anchor_hash):
        """Atomically persist a signed external checkpoint JSON outside SQLite."""
        data = {}
        if os.path.exists(self.checkpoint_path):
            try:
                with open(self.checkpoint_path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    data = loaded
            except (OSError, ValueError):
                data = {}
        sig = (
            self._sign_meta_fn(str(junction_id), int(next_seq), int(anchor_seq), str(anchor_hash), str(entry_hash))
            if self._sign_meta_fn is not None
            else None
        )
        data[str(junction_id)] = {
            "junction_id": str(junction_id),
            "seq": int(seq),
            "entry_hash": str(entry_hash),
            "next_seq": int(next_seq),
            "anchor_seq": int(anchor_seq),
            "anchor_hash": str(anchor_hash),
            "sig": sig,
        }
        tmp_path = self.checkpoint_path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, sort_keys=True, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, self.checkpoint_path)

    def read_external_checkpoint(self, junction_id):
        """Return signed external checkpoint dict for `junction_id`, or None if absent."""
        if not self.checkpoint_path or not os.path.exists(self.checkpoint_path):
            return None
        try:
            with open(self.checkpoint_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return {"_corrupt": True}
            return data.get(str(junction_id))
        except (OSError, ValueError):
            return {"_corrupt": True}
