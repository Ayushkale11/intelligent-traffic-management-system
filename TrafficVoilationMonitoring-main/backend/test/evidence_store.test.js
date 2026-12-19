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
        capture_ts_ms: 1700000000000,
    });
    const tampered = { ...bundle.payload, numberplate: 'FAKE0000' };
    assert.equal(store.verifyEvidenceBundle(tampered, bundle.bundleHash, bundle.bundleSig).ok, false);
});
