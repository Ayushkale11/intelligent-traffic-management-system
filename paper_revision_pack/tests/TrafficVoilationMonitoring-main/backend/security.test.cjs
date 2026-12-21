// Requires local MongoDB. Only uses an isolated disposable database and directory.
const assert = require('node:assert/strict');
const { randomUUID } = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const mongoose = require('mongoose');
const db = 'edi_test_' + randomUUID().replaceAll('-', '');
const dir = fs.mkdtempSync(path.join(require('node:os').tmpdir(), 'edi-test-'));
Object.assign(process.env, {
    MONGO_URI: 'mongodb://127.0.0.1:27017/' + db,
    EVIDENCE_SIGN_SECRET: require('node:crypto').randomBytes(32).toString('hex'),
    EVIDENCE_DIR: dir, REQUIRE_API_AUTH: 'true', OPERATOR_API_KEY: randomUUID(),
    ADMIN_EMAIL: 'test@example.org', ADMIN_PASSWORD: randomUUID(),
    TWILIO_ACCOUNT_SID: '', TWILIO_AUTH_TOKEN: ''
});
const app = require('./index');
const { Session, User } = require('./db');
const server = app.listen(0, '127.0.0.1');

async function run() {
    await mongoose.connection.asPromise();
    const base = 'http://127.0.0.1:' + server.address().port;
    async function check(url, status, headers = {}, body) {
        const res = await fetch(base + url, {
            method: body ? 'POST' : 'GET', headers: { 'Content-Type': 'application/json', ...headers },
            body: JSON.stringify(body)
        });
        assert.equal(res.status, status, url + ' returned ' + res.status);
        assert.equal(res.headers.get('x-content-type-options'), 'nosniff');
        return res;
    }
    await check('/challans', 401, { cookie: 'itms_admin_session=%' });
    await check('/predict', 401, {}, {});
    await check('/addBatchChallans', 401, {}, {});
    await check('/addNumberPlate', 401, {}, {});
    await check('/api/auth/login', 401, {}, { email: process.env.ADMIN_EMAIL, password: 'bad' });
    const login = await check('/api/auth/login', 200, {}, {
        email: process.env.ADMIN_EMAIL, password: process.env.ADMIN_PASSWORD
    });
    const admin = { cookie: login.headers.get('set-cookie').split(';')[0] };
    const session = await Session.findOne().lean();
    assert.equal(session.tokenHash, require('node:crypto').createHash('sha256')
        .update(admin.cookie.split('=')[1]).digest('hex'));
    await check('/challans', 200, admin);
    const result = await check('/addNumberPlate', 200, { 'x-api-key': process.env.OPERATOR_API_KEY }, {
        numberplate: 'MH12AB1234', evidenceImage: Buffer.from('test-frame').toString('base64')
    });
    const { violation_id } = await result.json();
    const doc = await User.findOne({ violation_id });
    assert.ok(!doc.evidenceImage && doc.evidenceImageHash);
    const route = '/api/evidence/' + violation_id + '/frame';
    await check(route, 401);
    await check(route + '/sign', 401);
    await check(route + '/verify', 401);
    const { url } = await (await check(route + '/sign', 200, admin)).json();
    assert.equal(await (await check(url, 200)).text(), 'test-frame');
    await check(url.replace('/frame?', '/video?'), 401);
    await check(url.replace('/frame?', '/plate?'), 401);
    assert.equal((await (await check(route + '/verify', 200, admin)).json()).integrity_ok, true);
    const file = path.join(dir, doc.evidenceImagePath);
    fs.writeFileSync(file, 'changed');
    await check(url, 409);
    assert.equal((await (await check(route + '/verify', 200, admin)).json()).integrity_ok, false);
    fs.unlinkSync(file);
    await check(url, 404);
    await check('/api/auth/logout', 200, admin, {});
    await check('/challans', 401, admin);
    console.log('Session, operator and evidence HTTP checks passed');
}

run().finally(async () => {
    server.close();
    if (mongoose.connection.readyState === 1 && mongoose.connection.name === db) {
        await mongoose.connection.dropDatabase();
    }
    await mongoose.disconnect();
    fs.rmSync(dir, { recursive: true, force: true });
}).catch(error => { console.error(error); process.exitCode = 1; });
