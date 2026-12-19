// Run with node test_dashboard.cjs from the repository root. No network or map tiles needed.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const { spawn } = require('node:child_process');
const { createInterface } = require('node:readline');
const base = __dirname + '/Green Corridor/Vichaar2';
const html = fs.readFileSync(base + '/frontend/dashboard.html', 'utf8');
const source = html.split('<script>')[1].split('</script>')[0];
const python = process.env.CORRIDOR_PYTHON || 'python';
const backend = spawn(python, ['-u', '-c', `
import app, sys, json
client = app.app.test_client()
for line in sys.stdin:
    response = client.post("/get-corridor-signals", json=json.loads(line))
    print(json.dumps(response.get_json()))
`], { cwd: base + '/backend', stdio: ['pipe', 'pipe', 'inherit'] });
const lines = createInterface({input: backend.stdout})[Symbol.asyncIterator]();
let tick, now = 0;
const elements = {};
const layer = new Proxy({}, {get: (_, k) => k === 'distance'
    ? (a,b) => 111195 * Math.hypot(a[0]-b[0], (a[1]-b[1])*Math.cos(a[0]*Math.PI/180))
    : () => layer});
const context = vm.createContext({
    console, L: layer, sessionStorage: {getItem: () => null}, localStorage: {getItem: () => null},
    document: {createElement: () => ({}), getElementById(id) {
        return elements[id] ??= {style: {}, classList: layer, value: '0', appendChild() {}};
    }},
    performance: {now: () => now},
    setInterval(fn, ms) {if (ms === 500) tick = fn;}, clearInterval() {},
    async fetch(url, opts) {
        if (!url.endsWith('/get-corridor-signals')) return {ok:false};
        backend.stdin.write(opts.body + '\n');
        const line = await lines.next();
        const data = JSON.parse(line.value);
        return {ok: true, json: () => data};
    }
});
const run = code => vm.runInContext(code, context);
async function test() {
    run('Math.random = () => 0.5;\n' + source);
    run('document.getElementById("crossingDemo").checked = true');
    run(`
        const testTrip = createTrip("a", [[0,0], [0.00001,0], [0.001,0]]);
        const sig = {ambulance_routes:{a:{incoming:"S",route_distance_m:20}},
            approach_queues:{S:20}, green_approaches:["E"]};
        advanceTrip(testTrip,[sig],1);
    `);
    assert.equal(run('testTrip.meters'), 0);
    run('sig.green_approaches = ["S"]; advanceTrip(testTrip,[sig],1)');
    assert.ok(Math.abs(run('testTrip.meters') - 4.9) < 0.001);
    assert.equal(run('testTrip.segment'), 1);
    for (const mode of ['fixed_time','density_fair','ppo','ppo_v3']) {
        run(`activePolicyMode = "${mode}"`);
        await run('toggleEmergency()');
        run('togglePause()');
        now += 500;
        await tick();
        assert.equal(elements.timeSavedText.textContent, '—');
        run('togglePause()');
        const grants = new Set();
        for (let i = 0; i < 250 && run('emergencyActive'); i++) {
            now += 500;
            await tick();
            grants.add(run('latestSignalsById.get(0).granted_ambulance'));
            if (!i) {
                assert.match(elements.impactSubText.textContent, /AMB-2 waiting/);
                assert.equal(elements.timeSavedText.textContent, 'Measuring…');
            }
        }
        assert.deepEqual([...grants].filter(Boolean), ['AMB-1','AMB-2']);
        assert.equal(run('emergencyActive'), false);
        const times = elements.impactValue.textContent.match(/[\d.]+/g).map(Number);
        assert.ok(Math.abs(times[0] - times[1] - parseFloat(elements.timeSavedText.textContent)) < 0.11);
        if (process.env.REQUIRE_PPO) assert.doesNotMatch(elements.modelPill.textContent, /fallback/);
        console.log(mode, elements.impactValue.textContent, elements.timeSavedText.textContent);
    }
}
test().catch(err => { console.error(err); process.exitCode = 1; }).finally(() => backend.stdin.end());
