'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { spawnSync } = require('node:child_process');
const path = require('node:path');

const KEY = 'ab'.repeat(32);
process.env.EVIDENCE_SIGN_SECRET = KEY;

test('evidence signatures verify with the same persistent key', () => {
    const store = require('../evidence_store');
    const bundle = store.buildEvidenceBundle({
        violation_id: 'test-1',
        numberplate: 'TEST1234',
        violation_type: 'red_light',
        junction_id: 'J0',
        capture_ts_ms: 1700000000000,
    });
    assert.equal(store.verifyEvidenceBundle(bundle.payload, bundle.bundleHash, bundle.bundleSig).ok, true);
});

test('module refuses to start without a persistent signing key', () => {
    const child = spawnSync(process.execPath, ['-e', "require('./evidence_store')"], {
        cwd: path.resolve(__dirname, '..'),
        env: { ...process.env, EVIDENCE_SIGN_SECRET: '' },
        encoding: 'utf8',
    });
    assert.notEqual(child.status, 0);
    assert.match(child.stderr, /EVIDENCE_SIGN_SECRET must be set/);
});

test('tampered evidence bundle is rejected', () => {
    const store = require('../evidence_store');
    const bundle = store.buildEvidenceBundle({
        violation_id: 'test-2',
        numberplate: 'TEST5678',
        violation_type: 'red_light',
        junction_id: 'J1',
        approach: 'S',
        capture_ts_ms: 1700000000000,
    });
    const tampered = { ...bundle.payload, numberplate: 'FAKE0000' };
    assert.equal(store.verifyEvidenceBundle(tampered, bundle.bundleHash, bundle.bundleSig).ok, false);
});

test('module refuses invalid key format', () => {
    for (const badKey of ['short', 'z'.repeat(64), 'ab'.repeat(31)]) {
        const child = spawnSync(process.execPath, ['-e', "require('./evidence_store')"], {
            cwd: path.resolve(__dirname, '..'),
            env: { ...process.env, EVIDENCE_SIGN_SECRET: badKey },
            encoding: 'utf8',
        });
        assert.notEqual(child.status, 0);
        assert.match(child.stderr, /EVIDENCE_SIGN_SECRET must be set/);
        assert.ok(!child.stderr.includes(badKey), 'must never leak invalid key');
    }
});

test('signatures survive restart with same key and fail with different key', () => {
    const script = (cmd) => spawnSync(process.execPath, ['-e', cmd], {
        cwd: path.resolve(__dirname, '..'),
        env: { ...process.env, EVIDENCE_SIGN_SECRET: cmd.includes('ALT') ? 'cd'.repeat(32) : KEY },
        encoding: 'utf8',
    });
    const issued = script("const s=require('./evidence_store'); console.log(JSON.stringify(s.buildEvidenceBundle({violation_id:'r1',numberplate:'MH12ZZ0001',violation_type:'Red Light Violation',junction_id:'J0',approach:'N',capture_ts_ms:1700000001000})))");
    assert.equal(issued.status, 0, issued.stderr);
    const data = JSON.parse(issued.stdout.trim());

    const verifySame = script(`const s=require('./evidence_store'); const d=${JSON.stringify(data)}; console.log(s.verifyEvidenceBundle(d.payload,d.bundleHash,d.bundleSig).ok);`);
    assert.equal(verifySame.status, 0);
    assert.equal(verifySame.stdout.trim(), 'true');

    const verifyDiff = spawnSync(process.execPath, ['-e', `const s=require('./evidence_store'); const d=${JSON.stringify(data)}; console.log(JSON.stringify(s.verifyEvidenceBundle(d.payload,d.bundleHash,d.bundleSig)));`], {
        cwd: path.resolve(__dirname, '..'),
        env: { ...process.env, EVIDENCE_SIGN_SECRET: 'cd'.repeat(32) },
        encoding: 'utf8',
    });
    assert.equal(verifyDiff.status, 0);
    const diffRes = JSON.parse(verifyDiff.stdout.trim());
    assert.equal(diffRes.ok, false);
    assert.equal(diffRes.sig_ok, false);
});

test('malformed and invalid-signature bundles are rejected cleanly', () => {
    const store = require('../evidence_store');
    assert.equal(store.verifyEvidenceBundle(null, 'a'.repeat(64), 'b'.repeat(64)).ok, false);
    assert.equal(store.verifyEvidenceBundle({}, 'bad', 'bad').ok, false);
    const b = store.buildEvidenceBundle({ violation_id: 'm1', numberplate: 'MH12AA1111', violation_type: 'Red Light Violation', junction_id: 'J0', capture_ts_ms: 1700000000000 });
    assert.equal(store.verifyEvidenceBundle(b.payload, b.bundleHash, '0'.repeat(64)).ok, false);
    assert.equal(store.readEvidenceFile('nonexistent/frame.jpg', 'a'.repeat(64)), null);
});
