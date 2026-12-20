"""
Build a crisp IEEEtran-styled two-column PDF (`paper/main.pdf`) directly from
the updated manuscript content, `paper/references.bib`, and `research_results/figures/*.png`
using headless Chrome (no LaTeX installation required).

For venues requiring LaTeX source, upload `paper/main.tex`, `paper/references.bib`,
and `research_results/figures/*.pdf` to Overleaf.
"""

import html
import os
import re
import subprocess
import sys

PAPER_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(PAPER_DIR)
FIG_DIR = os.path.join(ROOT_DIR, "research_results", "figures")
BIB_PATH = os.path.join(PAPER_DIR, "references.bib")
HTML_PATH = os.path.join(PAPER_DIR, "main.html")
PDF_PATH = os.path.join(PAPER_DIR, "main.pdf")


def parse_bib(bib_path):
    """Return dict key -> formatted IEEE-style reference string (preserving BibTeX order)."""
    raw = open(bib_path, encoding="utf-8").read()
    entries = {}
    for m in re.finditer(r"@(\w+)\s*\{\s*([^,\s]+)\s*,(.*?)\n\}", raw, flags=re.S):
        entry_type, key, body = m.group(1).lower(), m.group(2).strip(), m.group(3)
        fields = {}
        for fm in re.finditer(r"(\w+)\s*=\s*\{(.*?)\}\s*,?(?=\n\s*\w+\s*=|\s*$)", body, flags=re.S):
            k = fm.group(1).lower()
            v = re.sub(r"\s+", " ", fm.group(2)).strip()
            v = v.replace("{", "").replace("}", "").replace("---", "—").replace("--", "–")
            v = v.replace("\\url", "").replace("\\&", "&").replace("\\`a", "à").replace("\\'c", "ć").replace("\\v{s}", "š").replace("\\vs", "š").replace('\\\"u', "ü").replace('\\\"o', "ö").replace("\\ss", "ß")
            fields[k] = v

        author = fields.get("author", fields.get("organization", "")).replace(" and ", ", ")
        title = fields.get("title", "")
        year = fields.get("year", "")
        venue_parts = []
        if "journal" in fields:
            venue_parts.append(f"<i>{html.escape(fields['journal'])}</i>")
        elif "booktitle" in fields:
            venue_parts.append(f"in <i>{html.escape(fields['booktitle'])}</i>")
        elif "institution" in fields:
            venue_parts.append(html.escape(fields["institution"]))
            if "number" in fields:
                venue_parts.append(html.escape(fields["number"]))
        elif "howpublished" in fields:
            venue_parts.append(html.escape(fields["howpublished"]))

        if "volume" in fields:
            venue_parts.append(f"vol. {html.escape(fields['volume'])}")
        if "number" in fields and "institution" not in fields:
            venue_parts.append(f"no. {html.escape(fields['number'])}")
        if "pages" in fields:
            p = html.escape(fields["pages"])
            venue_parts.append(p if "Art." in p else f"pp. {p}")
        if year:
            venue_parts.append(html.escape(year))

        ref_html = f"{html.escape(author)}, “{html.escape(title)},” " + ", ".join(venue_parts) + "."
        if "note" in fields and "http" in fields["note"]:
            url = re.search(r"https?://\S+", fields["note"])
            if url:
                u = url.group(0).rstrip(")")
                ref_html += f' Available: <a href="{html.escape(u)}">{html.escape(u)}</a>'
        entries[key] = ref_html
    return entries


def fig_uri(filename):
    path = os.path.join(FIG_DIR, filename).replace("\\", "/")
    return f"file:///{path}"


def build_html(refs):
    order = list(refs.keys())
    num = {k: i + 1 for i, k in enumerate(order)}

    def cite(*keys):
        nums = sorted(num[k] for k in keys)
        return "[" + "], [".join(str(n) for n in nums) + "]"

    refs_html = "\n".join(
        f'<div class="ref-item"><span class="ref-num">[{num[k]}]</span><span class="ref-text">{refs[k]}</span></div>'
        for k in order
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Intelligent Traffic Management System — Updated IEEE Paper</title>
<style>
  @page {{
    size: letter;
    margin: 0.48in 0.50in 0.50in 0.50in;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    font-family: "Times New Roman", Times, Georgia, serif;
    font-size: 8.65pt;
    line-height: 1.20;
    color: #111;
    margin: 0;
    padding: 0;
  }}
  .title-block {{
    text-align: center;
    margin-bottom: 8pt;
  }}
  h1.paper-title {{
    font-size: 17.5pt;
    font-weight: normal;
    line-height: 1.14;
    margin: 0 0 8pt 0;
    letter-spacing: -0.1pt;
  }}
  .authors-grid {{
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    gap: 5pt 16pt;
    margin-bottom: 7pt;
  }}
  .author {{
    width: 28%;
    font-size: 8.1pt;
    line-height: 1.18;
    text-align: center;
  }}
  .author .name {{ font-size: 9.0pt; }}
  .author .affil {{ font-style: italic; }}
  .author .email {{ font-size: 7.7pt; color: #222; }}

  .columns {{
    column-count: 2;
    column-gap: 0.20in;
    text-align: justify;
    hyphens: auto;
  }}
  .abstract {{
    font-size: 8.05pt;
    line-height: 1.19;
    margin-bottom: 5pt;
  }}
  .abstract b {{ font-weight: bold; }}
  .keywords {{
    font-size: 8.05pt;
    line-height: 1.18;
    margin-bottom: 7pt;
  }}
  h2 {{
    font-size: 9.5pt;
    font-weight: normal;
    font-variant: small-caps;
    text-align: center;
    margin: 9pt 0 4pt 0;
    break-after: avoid;
  }}
  h3 {{
    font-size: 9pt;
    font-weight: normal;
    font-style: italic;
    text-align: left;
    margin: 6pt 0 2.5pt 0;
    break-after: avoid;
  }}
  p {{
    margin: 0 0 4.5pt 0;
    text-indent: 10pt;
  }}
  p.noindent {{ text-indent: 0; }}
  ul, ol {{
    margin: 2pt 0 5pt 0;
    padding-left: 14pt;
  }}
  li {{ margin-bottom: 2.5pt; }}
  .eq {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin: 5pt 0;
    font-style: italic;
    font-size: 8.8pt;
    break-inside: avoid;
  }}
  .eq .formula {{ margin: 0 auto; text-align: center; }}
  .eq .eqno {{ font-style: normal; }}

  .table-wrap {{
    margin: 6pt 0 7pt 0;
    break-inside: avoid;
    text-align: center;
  }}
  .table-title {{
    font-size: 7.7pt;
    font-variant: small-caps;
    margin-bottom: 2.5pt;
    line-height: 1.15;
  }}
  table {{
    width: 100%;
    border-collapse: collapse;
    font-size: 7.6pt;
    line-height: 1.18;
    margin: 0 auto;
  }}
  th, td {{
    padding: 2.2pt 3.2pt;
    text-align: center;
  }}
  td.left, th.left {{ text-align: left; }}
  thead tr {{
    border-top: 1.1pt solid #111;
    border-bottom: 0.7pt solid #111;
  }}
  tbody tr:last-child {{
    border-bottom: 1.1pt solid #111;
  }}

  .fig-wrap {{
    margin: 6pt 0 7pt 0;
    break-inside: avoid;
    text-align: center;
  }}
  .fig-wide {{
    column-span: all;
    margin: 8pt 0 9pt 0;
    break-inside: avoid;
    text-align: center;
  }}
  .fig-wide img {{
    width: 94%;
    height: auto;
    display: block;
    margin: 0 auto;
  }}
  .fig-wrap img {{
    width: 98%;
    height: auto;
    display: block;
    margin: 0 auto;
  }}
  .caption {{
    font-size: 7.4pt;
    line-height: 1.15;
    text-align: left;
    margin-top: 2pt;
  }}
  .sc {{ font-variant: small-caps; }}
  code {{
    font-family: "Consolas", "Courier New", monospace;
    font-size: 7.5pt;
  }}
  .ref-item {{
    display: flex;
    align-items: flex-start;
    font-size: 6.75pt;
    line-height: 1.13;
    margin-bottom: 1.6pt;
    text-align: left;
    break-inside: avoid;
  }}
  .ref-num {{
    min-width: 19pt;
    padding-right: 3pt;
  }}
  .ref-text {{ flex: 1; word-break: break-word; }}
  .ref-text a {{ color: #111; text-decoration: none; }}
</style>
</head>
<body>

<div class="title-block">
  <h1 class="paper-title">Intelligent Traffic Management System: Fail-Safe Coordination of Connected Traffic Signals with Multi-Ambulance Green Corridor and Non-Repudiable Violation Enforcement</h1>
  <div class="authors-grid">
    <div class="author"><div class="name">Sonali Deshmukh</div><div class="affil">Vishwakarma Institute of Technology</div><div>Pune, India</div><div class="email">sonali.deshmukh@vit.edu</div></div>
    <div class="author"><div class="name">Aayush P. Kalamkar</div><div class="affil">Vishwakarma Institute of Technology</div><div>Pune, India</div><div class="email">aayush.kalamkar24@vit.edu</div></div>
    <div class="author"><div class="name">Ayush R. Kale</div><div class="affil">Vishwakarma Institute of Technology</div><div>Pune, India</div><div class="email">ayush.kale24@vit.edu</div></div>
    <div class="author"><div class="name">Arya A. Kale</div><div class="affil">Vishwakarma Institute of Technology</div><div>Pune, India</div><div class="email">arya.kale24@vit.edu</div></div>
    <div class="author"><div class="name">Varsha V. Kanakdande</div><div class="affil">Vishwakarma Institute of Technology</div><div>Pune, India</div><div class="email">varsha.kanakdande24@vit.edu</div></div>
  </div>
</div>

<div class="columns">
  <div class="abstract">
    <b><i>Abstract</i>—</b>Urban traffic management combines adaptive signal control, emergency-vehicle priority, and automated rule enforcement, yet these subsystems are typically engineered and evaluated in isolation. This paper extends our simulation-based Intelligent Traffic Management System (ITMS) into a closed-loop, fail-safe cyber-physical prototype connecting camera-derived queue estimation, multi-policy signal control, multi-ambulance green-corridor preemption with conflict resolution, and non-repudiable signal-aware violation enforcement. In our paired 2×2 SUMO evaluation across six demand scenarios and five seeds, mixed-demand PPO lowered mean waiting time from 16.0 s (PPO v2) to 13.6 s but remained statistically indistinguishable from max-pressure (13.2 s), actuated (13.1 s), and 15 s fixed-time control (13.0 s), while single-ambulance priority shortened travel time by 24–34% (30–52 s) at 0.2–1.1 s extra delay for other vehicles. We then close the real-world safety, integration, and evidentiary gaps: (i) a hard-locked <span class="sc">Yellow</span> (3 s) → <span class="sc">All-Red</span> (2 s) clearance interlock, MMU conflict monitor, <span class="sc">Failsafe_Local</span> camera-dropout fallback, post-corridor recovery, and anti-spillback gating; (ii) an HMAC-SHA256 hash-chained signal-phase audit log with ±Δ<sub>skew</sub> boundary abstention (<span class="sc">Ambiguous_Transition</span>) and disk-based SHA-256 evidence bundles; and (iii) extended five-seed corridor, real SUMO 1.29 emissions, and real 4K Mumbai traffic video evaluations. Across extended benchmarks (0 MMU faults), <i>Max-Pressure</i> with Green Corridor cuts rush-hour ambulance travel time by 52.5% (151.2 s → 71.8 s), and in SUMO 1.29 delivers +20.2% throughput and −8.9% CO<sub>2</sub> over fixed-time control. Disabling clearance produces 450 unsafe zero-clearance conflicting switches; disabling spillback raises downstream overflow ticks by 53.8% (13 → 20). Under simulated NTP clock skew up to ±1000 ms (<i>n</i> = 2,000 crossings), our skew-aware guard reduces false red-light citations from 37.2–40.7% (naive) and 0.3–4.0% (yellow-aware only) to <b>0.00%</b>, with <b>100% (120/120)</b> single-field tamper detection at 14.4 μs per transition. On real footage, YOLO11s plate detection reached 94.14% precision and 80.57% mAP@50 (13 images, 21 plates), while YOLOv8+ByteTrack demand counting ran at 149.8 ms/frame (6.68 FPS CPU) with pilot MAE = 2.83 (<i>n</i> = 6 frames). The system remains a research prototype and does not control live city infrastructure.
  </div>
  <div class="keywords">
    <b><i>Index Terms</i>—</b>intelligent transportation systems, traffic signal control, reinforcement learning, proximal policy optimization, max-pressure, emergency vehicle preemption, safety interlock, tamper-evident logging, clock skew, SUMO, license plate detection
  </div>

  <h2>I. Introduction</h2>
  <p class="noindent">Fixed-time signal plans cannot respond to changing demand, and delays at signals affect both everyday traffic and emergency response. Reinforcement learning (RL) has been studied for adaptive signal control for more than two decades {cite('wiering2000marl','arel2010rl','eltantawy2013marlin')}, and deep RL has produced many proposals for single junctions and networks {cite('genders2016drl','wei2018intellilight','wei2019colight','chu2020maddpg')}. Surveys nevertheless point to open problems in coordination, robustness to changing demand, and transfer from simulation to practice {cite('yau2017survey','miletic2022review','noaeen2022review')}, and benchmark studies show that learned controllers are not always better than well-tuned classical ones {cite('ault2021resco')}.</p>
  <p>Beyond signal optimization alone, deploying emergency-vehicle priority alongside automated violation enforcement introduces three practical failure modes rarely addressed together: (i) <i>unsafe phase transitions and downstream spillback</i> when emergency overrides bypass clearance timing or camera feeds drop out; (ii) <i>false red-light citations</i> during <span class="sc">Yellow</span> clearance or under camera–controller NTP clock skew {cite('mills1991ntp')}; and (iii) <i>repudiable violation records</i> lacking cryptographic binding to capture-time signal state and authenticated access control.</p>
  <p>This paper substantially extends our initial ITMS simulation prototype into a connected, fail-safe, cryptographically auditable architecture. Our contributions are:</p>
  <ul>
    <li><b>Multi-policy signal control with an honest RL benchmark:</b> A paired comparison of single-demand PPO (v2), mixed-demand PPO (mixed), multi-junction PPO (v3), fixed-time, SUMO actuated, fair density, and max-pressure control—preserving our negative result that local PPO does not beat the strongest classical baselines.</li>
    <li><b>Safety-interlocked multi-ambulance Green Corridor:</b> Time-to-arrival preemption handling multiple simultaneous emergency vehicles with conflict resolution, hard-locked <span class="sc">Yellow</span> (3 s) → <span class="sc">All-Red</span> (2 s) clearance, an MMU conflict monitor, <span class="sc">Failsafe_Local</span> camera-dropout fallback, post-corridor recovery, and anti-spillback gating, validated by systematic ablation.</li>
    <li><b>Non-repudiable signal-to-citation evidence chain:</b> A per-junction HMAC-SHA256 {cite('rfc2104hmac')} hash-chained signal-phase audit log {cite('crosby2009efficient')} with ±Δ<sub>skew</sub> boundary abstention (<span class="sc">Ambiguous_Transition</span>), PBKDF2/HMAC driver dispatch auth, <code>scrypt</code> admin sessions, and disk-based SHA-256 evidence bundles.</li>
    <li><b>Expanded empirical evaluation:</b> Real SUMO 1.29 multi-junction emissions (CO<sub>2</sub>, NO<sub>x</sub>), NTP clock-skew false-citation experiments, cryptographic tamper/scalability tests, and real-video camera-to-controller profiling alongside the YOLO11s plate detector.</li>
  </ul>

  <h2>II. Related Work</h2>
  <h3>A. Learning-Based Signal Control</h3>
  <p class="noindent">Early work applied tabular and multi-agent Q-learning to traffic lights {cite('wiering2000marl','arel2010rl','eltantawy2013marlin')}. Deep RL then introduced richer state representations and reward designs {cite('genders2016drl','wei2018intellilight')}, pressure-based rewards {cite('wei2019presslight')}, graph attention for neighbor information {cite('wei2019colight')}, and decentralized agents that scale to large networks {cite('chu2020maddpg','chen2020thousand')}. Reviews are provided in {cite('yau2017survey','miletic2022review','noaeen2022review','xiao2026survey')}. RESCO and LibSignal compare learned controllers with baselines under common settings {cite('ault2021resco','mei2022libsignal')}, and SUMO-RL provides a Gym interface to SUMO {cite('alegre2019sumorl')}.</p>

  <h3>B. Classical Control and Signal Safety</h3>
  <p class="noindent">Webster’s method sets fixed timings from measured flows {cite('webster1958traffic')}, and adaptive systems such as SCOOT adjust timings from detectors {cite('hunt1981scoot')}. Max-pressure control selects the phase with the greatest queue-based pressure and offers throughput stability guarantees {cite('varaiya2013maxpressure')}. Practical field controllers further enforce minimum green, yellow/all-red clearance, and conflict monitoring {cite('koonce2008signal','nema2003ts2')}, which simulation-only RL studies frequently omit.</p>

  <h3>C. Emergency Vehicle Priority</h3>
  <p class="noindent">Reviews of route optimization and signal preemption for emergency vehicles {cite('humagain2020evp','hao2024everysecond')} highlight the scarcity of real-world deployments and the delay imposed on cross traffic. EMVLight learns routing and preemption jointly with multi-agent RL {cite('su2023emvlight')}. We instead employ explicit, inspectable time-to-arrival rules layered above a safety interlock so every override and conflict resolution is auditable.</p>

  <h3>D. Automated License Plate Recognition &amp; Tamper-Evident Logging</h3>
  <p class="noindent">ALPR pipelines comprise plate detection, image enhancement, and character recognition {cite('shashirangana2021alpr')}, with YOLO11 {cite('jocher2024yolo11')} and ByteTrack {cite('zhang2022bytetrack')} enabling real-time tracking and queue estimation. Cryptographic hash chaining {cite('crosby2009efficient')} and keyed HMAC signatures {cite('rfc2104hmac')} provide tamper-evident auditability, while NTP synchronization error {cite('mills1991ntp')} governs timestamp uncertainty in distributed sensors.</p>

  <h2>III. System Architecture &amp; Threat Model</h2>
  <p class="noindent">The upgraded ITMS connects three live HTTP microservices backed by MongoDB and disk storage:</p>
  <ol>
    <li><b>Perception &amp; Violation Service</b> (<code>camera_demand.py</code>, <code>forvideo.py</code>, <code>detector.py</code>): Counts N/S/E/W approach queues using YOLOv8+ByteTrack inside normalized ROI polygons and pushes demand to the controller. Violation detection checks bidirectional stop-line crossings against capture-time signal state (preserving <span class="sc">Yellow</span> and mapping <span class="sc">Ambiguous_Transition</span> → <span class="sc">Unknown</span>) alongside YOLO11s plate detection and EasyOCR reading.</li>
    <li><b>Green Corridor &amp; Signal Controller</b> (<code>app.py</code>): Exposes selectable normal-mode policies (<code>density_fair</code>, <code>actuated</code>, <code>max_pressure</code>, <code>ppo</code>, <code>ppo_v3</code>, <code>fixed_time</code>), multi-ambulance route preemption with conflict resolution, hard-locked safety interlocks, and the per-junction signed signal-phase audit chain.</li>
    <li><b>Enforcement &amp; Evidence Backend</b> (<code>index.js</code>, <code>db.js</code>, <code>evidence_store.js</code>): Replaces hardcoded passwords with <code>scrypt</code>-verified admin login, MongoDB TTL sessions, and optional operator API-key gating. Media files are persisted on disk (no inline base64 blobs for new records) with SHA-256 hashes, temporary HMAC-signed viewing URLs, and cryptographic evidence bundles.</li>
  </ol>

  <h3>A. Safety Interlock State Machine</h3>
  <p class="noindent">Every control tick routes the requested green set <i>G</i><sub>req</sub> through an MMU conflict check (<code>verify_no_conflict</code>) and <code>apply_safety_interlock</code>. In the live API, <code>enable_clearance</code> is hard-locked to <code>True</code> so external JSON requests cannot bypass mandatory <span class="sc">Yellow</span> (3 s) → <span class="sc">All-Red</span> (2 s) clearance. Any conflicting request latches <span class="sc">All-Red</span> and records an <code>MMU_CONFLICT_FAULT</code>. Expired camera feeds trigger <span class="sc">Failsafe_Local</span> fixed-green operation; downstream occupancy ≥ 0.90 triggers <span class="sc">Spillback_Hold</span>; and preemption release opens a 12 s <span class="sc">Corridor_Recovery</span> window prioritizing starved cross-streets. Routing requests to OSRM cache prior routes and fall back to linear interpolation if offline.</p>

  <h3>B. Authentication &amp; Cryptographic Evidence Chain</h3>
  <p class="noindent">Emergency drivers authenticate via PBKDF2-SHA256 (<code>/auth/driver-login</code>) to receive revocable HMAC-SHA256 dispatch tokens required for emergency preemption when <code>DISPATCH_AUTH_REQUIRED=1</code>. Each displayed phase change appends a canonicalized entry:</p>
  <div class="eq"><span class="formula"><i>H<sub>i</sub></i> = SHA256(canon(<i>j, i, t<sub>i</sub>, p<sub>i</sub>, G<sub>i</sub>, Y<sub>i</sub>, m<sub>i</sub></i>, mmu<i><sub>i</sub>, H<sub>i−1</sub></i>))</span><span class="eqno">(1)</span></div>
  <p class="noindent">signed as σ<sub><i>i</i></sub> = HMAC<sub><i>K</i></sub>(<i>H<sub>i</sub></i>). For a violation captured at timestamp <i>t<sub>c</sub></i> with NTP uncertainty bound Δ, <code>lookup_signal_at_time</code> inspects every transition entry <i>e<sub>i</sub></i> satisfying |<i>t<sub>i</sub> − t<sub>c</sub></i>| ≤ Δ together with its predecessor <i>e<sub>i−1</sub></i>. If the approach color differs anywhere in that set, the controller returns <span class="sc">Ambiguous_Transition</span> so automated enforcement abstains into human review. Accepted citations persist a canonical SHA-256/HMAC bundle binding <code>violation_id</code>, <code>numberplate</code>, <i>t<sub>c</sub></i>, Δ, <code>plate_hash</code>, <code>frame_hash</code>, and (<i>H<sub>i</sub>, i, p<sub>i</sub></i>, σ<sub><i>i</i></sub>), verifiable end-to-end via <code>/api/evidence/:id/bundle/verify</code> (HTTP 409 on hash mismatch).</p>

  <h2>IV. Method &amp; Experimental Setup</h2>
  <h3>A. Original 2×2 SUMO Network &amp; PPO Formulations</h3>
  <p class="noindent">Initial paired experiments use SUMO 1.29 {cite('lopez2018sumo')} on a 2×2 grid of four-way junctions (A0, A1, B0, B1) with 300 m links, two lanes per approach, and 13.9 m/s speed limit. Six 600 s demand scenarios (Table I) are evaluated with five paired seeds (1–5).</p>

  <div class="table-wrap">
    <div class="table-title">TABLE I<br>Original 2×2 SUMO Evaluation Demand Scenarios (600 s)</div>
    <table>
      <thead><tr><th class="left">Scenario</th><th>Vehicles</th><th>NS Share of Trips</th></tr></thead>
      <tbody>
        <tr><td class="left">Low</td><td>350</td><td>50%</td></tr>
        <tr><td class="left">Medium</td><td>700</td><td>50%</td></tr>
        <tr><td class="left">High</td><td>1000</td><td>50%</td></tr>
        <tr><td class="left">NS-heavy</td><td>800</td><td>80%</td></tr>
        <tr><td class="left">EW-heavy</td><td>800</td><td>20%</td></tr>
        <tr><td class="left">Random</td><td>800</td><td>60%</td></tr>
      </tbody>
    </table>
  </div>

  <p class="noindent">Following the standard MDP formulation {cite('sutton2018rl')}, each junction shares one policy operating on a 10-value local observation (four incoming vehicle counts /50, four halted counts /30, current green axis, elapsed green /60 s), choosing NS or EW green every 5 s (10 s min green, 3 s yellow). The reward is:</p>
  <div class="eq"><span class="formula"><i>r<sub>t</sub></i> = clip((<i>h<sub>t−1</sub> − h<sub>t</sub></i>)/5 − <i>h<sub>t</sub></i>/20 − 0.5·<i>u<sub>t</sub></i>, −10, 10)</span><span class="eqno">(2)</span></div>
  <p class="noindent">where <i>h<sub>t</sub></i> is halted vehicles on incoming edges and <i>u<sub>t</sub></i> ∈ {{0,1}} indicates a switch request, optimized via PPO {cite('schulman2017ppo')}, GAE {cite('schulman2016gae')}, and Adam {cite('kingma2015adam')} (MLP 2×128, lr 3×10<sup>−4</sup>, batch 64, 10 epochs, γ = 0.99, λ = 0.95, ε = 0.2). PPO (v2) was trained via Stable-Baselines3 {cite('raffin2021sb3')} on a single junction for 120,000 steps; PPO (mixed) trained with parameter sharing across all four junctions on randomized demand (300–1100 vehicles, 15–85% NS share) for 600 episodes (288,000 decisions). Max-pressure {cite('varaiya2013maxpressure')} selects the direction maximizing <i>p<sub>d</sub></i> = Σ<sub>(<i>i,o</i>)∈<i>d</i></sub>(<i>q<sub>i</sub> − q<sub>o</sub></i>). Single-ambulance preemption departs at 90 s along a 1,200 m route (A0–B0–B1) using ETA = <i>d<sub>r</sub></i> / max(<i>v</i>, 5 m/s) ≤ 14 s.</p>

  <h3>B. Extended Track B Evaluation Suites</h3>
  <p class="noindent">To evaluate the newly added safety, multi-ambulance, emissions, camera, and cryptographic layers, we run five additional reproducible suites (<code>research_benchmarks.py</code>, <code>sumo_paper_eval.py</code>, <code>evaluate_cv_anpr.py</code>):</p>
  <ol>
    <li><b>Extended Corridor Benchmark:</b> 5 seeds (11–55), 180 s, 4 profiles (<i>low, rush_hour, incident_blockage, multi_ambulance</i>), comparing <i>Fixed-Time, Actuated, Max-Pressure, Fair Density</i>, and real trained <i>PPO v2/v3</i> weights with/without Green Corridor, reporting avg/p95 wait, ambulance trip time, Jain’s fairness index {cite('jain1984quantitative')}, and MMU faults.</li>
    <li><b>Real SUMO 1.29 Emissions Benchmark:</b> 5 seeds × 300 s on <code>v3.sumocfg</code> measuring arrived trips, avg wait, CO<sub>2</sub>, and NO<sub>x</sub>.</li>
    <li><b>Safety-Stack Ablation:</b> Full stack vs. disabling recovery, spillback gating, or clearance interlock (simulator-only override preserving live API lock) under <i>incident_blockage</i>.</li>
    <li><b>Noise/Dropout &amp; Clock-Skew Studies:</b> 0–50% multiplicative count noise plus a 15 s J1 camera dropout, and <i>n</i> = 2,000 simulated boundary crossings under NTP skews ±0 to ±1000 ms.</li>
    <li><b>Tamper, Scalability &amp; Real-Video Profile:</b> 120 single-field audit mutations, append/verify latency (100–5,000 entries), tick scaling (4–32 junctions), and CPU latency + 6-frame visual pilot count audit on 4K Mumbai footage (<code>traffic (1).mp4</code>).</li>
  </ol>

  <h2>V. Results</h2>
  <h3>A. 2×2 SUMO Paired Network &amp; Single-Ambulance Results</h3>
  <p class="noindent">Tables II and III retain our original 30-run paired SUMO evaluation. PPO (mixed) lowered mean waiting time relative to PPO (v2) by 2.4 ± 1.5 s (fixing low-demand from 19.9 s to 9.8 s and EW-heavy from 19.5 s to 15.3 s) and beat 20 s and 30 s fixed plans by 6.0 ± 1.2 s and 15.5 ± 2.0 s. However, it remained statistically indistinguishable from max-pressure (0.4 ± 0.7 s), actuated (0.5 ± 1.6 s), and 15 s fixed-time (0.6 ± 1.0 s)—all 95% CIs include zero. Single-ambulance Green Corridor priority reduced travel time by 24–34% (30–52 s) across all six configurations at 0.2–1.1 s extra wait for other vehicles (free-flow bound ≈ 86 s).</p>

  <div class="table-wrap">
    <div class="table-title">TABLE II<br>Original Mean Network Results Over 30 Paired SUMO Runs</div>
    <table>
      <thead><tr><th class="left">Control</th><th>Wait (s)</th><th>Travel (s)</th><th>Queue</th><th>Trips</th><th>Switches</th></tr></thead>
      <tbody>
        <tr><td class="left">Fixed 15 s</td><td>13.0</td><td>100.7</td><td>15.4</td><td>605</td><td>156</td></tr>
        <tr><td class="left">Fixed 20 s</td><td>19.6</td><td>107.8</td><td>23.8</td><td>598</td><td>116</td></tr>
        <tr><td class="left">Fixed 30 s</td><td>29.1</td><td>116.7</td><td>36.2</td><td>578</td><td>76</td></tr>
        <tr><td class="left">Actuated</td><td>13.1</td><td>97.1</td><td>17.2</td><td>612</td><td>n/a</td></tr>
        <tr><td class="left">Max-pressure</td><td>13.2</td><td>99.5</td><td>15.4</td><td>613</td><td>140</td></tr>
        <tr><td class="left">PPO (v2)</td><td>16.0</td><td>101.1</td><td>17.8</td><td>612</td><td>106</td></tr>
        <tr><td class="left">PPO (mixed)</td><td>13.6</td><td>98.5</td><td>15.7</td><td>615</td><td>119</td></tr>
      </tbody>
    </table>
  </div>

  <div class="table-wrap">
    <div class="table-title">TABLE III<br>Original Single-Ambulance Travel Time (1,200 m Route)</div>
    <table>
      <thead><tr><th class="left">Base Control</th><th>Demand</th><th>No Prio. (s)</th><th>Priority (s)</th><th>Others’ Δ (s)</th></tr></thead>
      <tbody>
        <tr><td class="left">PPO (mixed)</td><td>Medium</td><td>125</td><td>94 (−32 ± 8)</td><td>0.2 ± 0.3</td></tr>
        <tr><td class="left">PPO (mixed)</td><td>High</td><td>151</td><td>106 (−45 ± 8)</td><td>0.5 ± 0.7</td></tr>
        <tr><td class="left">Fixed 15 s</td><td>Medium</td><td>128</td><td>98 (−30 ± 9)</td><td>0.6 ± 0.3</td></tr>
        <tr><td class="left">Fixed 15 s</td><td>High</td><td>159</td><td>110 (−49 ± 15)</td><td>1.1 ± 0.7</td></tr>
        <tr><td class="left">Max-pressure</td><td>Medium</td><td>138</td><td>97 (−41 ± 15)</td><td>0.4 ± 0.5</td></tr>
        <tr><td class="left">Max-pressure</td><td>High</td><td>154</td><td>103 (−52 ± 14)</td><td>0.6 ± 0.9</td></tr>
      </tbody>
    </table>
  </div>

  <div class="fig-wide">
    <img src="{fig_uri('fig1_policy_comparison.png')}" alt="Policy Comparison">
    <div class="caption">Fig. 1. Extended five-seed corridor benchmark (mean ± std) across four demand profiles including <i>incident_blockage</i> and <i>multi_ambulance</i>: (a) average wait, (b) ambulance trip time, and (c) Jain’s fairness index. All runs achieved 0 MMU faults.</div>
  </div>

  <h3>B. Extended Multi-Seed Corridor &amp; Real SUMO Emissions</h3>
  <p class="noindent">Fig. 1 extends evaluation to <i>incident_blockage</i>, <i>multi_ambulance</i>, and multi-junction <i>PPO v3</i> with 0 MMU faults across all runs. Under <i>rush_hour</i>, <i>Max-Pressure + GC</i> cuts ambulance trip time from 151.2 ± 0.4 s (<i>Fixed-Time</i>) to 71.8 ± 0.6 s (<b>−52.5%</b>) with low wait (6.74 ± 0.18 s) and high fairness (0.95 ± 0.02). <i>PPO v3 + GC</i> hits the 71.4 s trip-time floor across every scenario, though with lower Jain’s fairness (0.77–0.86) than <i>Density-Fair + GC</i> (0.99).</p>
  <p>Table IV presents real SUMO 1.29 emissions results (5 seeds × 300 s, <code>v3.sumocfg</code>). <i>Max-Pressure</i> increases arrived throughput by <b>+20.2%</b> (94.0 vs. 78.2), drops average waiting time to 0.088 s, and cuts CO<sub>2</sub> by <b>−8.9%</b> and NO<sub>x</sub> by <b>−9.9%</b>. Raw TraCI phase switches without inserted yellow steps triggered SUMO emergency red-light braking warnings—reinforcing why our clearance interlock must remain mandatory in deployment.</p>

  <div class="table-wrap">
    <div class="table-title">TABLE IV<br>Real SUMO 1.29 Multi-Junction Emissions (5 Seeds × 300 s)</div>
    <table>
      <thead><tr><th class="left">Policy</th><th>Arrived</th><th>Avg Wait (s)</th><th>CO<sub>2</sub> (g)</th><th>NO<sub>x</sub> (g)</th></tr></thead>
      <tbody>
        <tr><td class="left">Fixed-Time</td><td>78.2 ± 1.1</td><td>2.448 ± 0.112</td><td>33062.5 ± 337.9</td><td>11.726 ± 0.126</td></tr>
        <tr><td class="left">Actuated</td><td>84.2 ± 3.7</td><td>2.081 ± 0.137</td><td>32826.5 ± 371.4</td><td>11.628 ± 0.134</td></tr>
        <tr><td class="left"><b>Max-Pressure</b></td><td><b>94.0 ± 0.7</b></td><td><b>0.088 ± 0.012</b></td><td><b>30108.1 ± 388.9</b></td><td><b>10.566 ± 0.134</b></td></tr>
      </tbody>
    </table>
  </div>

  <div class="fig-wide">
    <img src="{fig_uri('fig3_uncertainty_and_ablation.png')}" alt="Uncertainty and Ablation">
    <div class="caption">Fig. 2. (a) Average wait under 0–50% queue-count noise with and without a 15 s J1 camera dropout. (b) Safety-stack ablation (<i>incident_blockage</i>, 5 seeds): disabling clearance yields 450 unsafe zero-clearance conflicting switches; disabling spillback raises overflow ticks by 53.8%.</div>
  </div>

  <h3>C. Safety-Stack Ablation &amp; Camera-Noise Robustness</h3>
  <p class="noindent">Fig. 2(a) confirms stable wait times (20.5–21.9 s) and zero MMU faults across 0–50% count noise and a 15 s camera dropout. Table V and Fig. 2(b) isolate each safeguard: removing <b>clearance interlock</b> artificially cuts wait (20.37 → 8.93 s) <i>only by executing 450 unsafe conflicting switches</i>; removing <b>spillback gating</b> drives downstream overflow ticks up <b>+53.8%</b> (13 → 20); and removing <b>post-corridor recovery</b> slightly raises wait (20.37 → 20.60 s).</p>

  <div class="table-wrap">
    <div class="table-title">TABLE V<br>Safety-Stack Ablation (<i>incident_blockage</i>, 5 Seeds)</div>
    <table>
      <thead><tr><th class="left">Variant</th><th>Avg Wait (s)</th><th>Unsafe Sw.</th><th>Spill. Holds</th><th>Overflow</th></tr></thead>
      <tbody>
        <tr><td class="left">Full Safety Stack</td><td>20.37 ± 0.55</td><td><b>0</b></td><td>21</td><td><b>13</b></td></tr>
        <tr><td class="left">No Recovery</td><td>20.60 ± 0.65</td><td>0</td><td>21</td><td>13</td></tr>
        <tr><td class="left">No Spillback</td><td>20.01 ± 0.45</td><td>0</td><td>0</td><td>20</td></tr>
        <tr><td class="left">No Clearance (Unsafe)</td><td>8.93 ± 0.82</td><td>450</td><td>11</td><td>17</td></tr>
      </tbody>
    </table>
  </div>

  <h3>D. Clock-Skew False-Citation Prevention &amp; Audit Integrity</h3>
  <div class="fig-wrap">
    <img src="{fig_uri('fig2_clock_skew_false_citations.png')}" alt="Clock Skew">
    <div class="caption">Fig. 3. (a) False red-light citation rate vs. NTP skew (±0–1000 ms, <i>n</i> = 2,000 crossings). (b) Boundary crossings abstained to human review.</div>
  </div>
  <p class="noindent">Fig. 3 quantifies enforcement fairness under NTP drift. Naive live polling generates <b>37.17–40.74%</b> false citations. Preserving <span class="sc">Yellow</span> removes errors at zero skew (0.00%), but still yields <b>0.29%, 0.91%, 1.65%, and 3.98%</b> false citations from ±100 to ±1000 ms drift. Our signed audit-chain skew guard achieves <b>0.00% false citations across all tested skews</b> by abstaining 4.35–47.65% of boundary crossings into manual review.</p>
  <p>Across 120 single-field mutations (<code>ts_ms</code>, <code>phase_color</code>, <code>green_approaches</code>, <code>prev_hash</code>, <code>entry_hash</code>, <code>sig</code>), chain verification detected <b>120/120 (100.0%)</b> tampering attempts. Overhead is negligible (Fig. 4): <b>14.4 μs/entry</b> append/sign time (71.77 ms for 5,000 transitions, 69.57 ms full verify) and <b>0.853 ms</b> mean tick time across 32 junctions (~26.7 μs/junction). All automated checks pass: 21/21 Python integration tests, 8/8 dashboard Vitest tests, 6/6 evidence-bundle tamper checks, and 6/6 cross-service Track B E2E checks.</p>

  <div class="fig-wrap">
    <img src="{fig_uri('fig4_audit_scalability.png')}" alt="Audit Scalability">
    <div class="caption">Fig. 4. (a) Hash-chained audit append/sign and full-verify latency (100–5,000 entries). (b) Controller tick scaling from 4 to 32 junctions.</div>
  </div>

  <h3>E. License Plate Detection &amp; Real-Video CV Profiling</h3>
  <div class="table-wrap">
    <div class="table-title">TABLE VI<br>Original YOLO11s Plate Detection (13 Images, 21 Plates)</div>
    <table>
      <thead><tr><th class="left">Metric</th><th>Value</th></tr></thead>
      <tbody>
        <tr><td class="left">Precision</td><td>94.14%</td></tr>
        <tr><td class="left">Recall</td><td>76.50%</td></tr>
        <tr><td class="left">mAP@50</td><td>80.57%</td></tr>
        <tr><td class="left">mAP@50–95</td><td>53.42%</td></tr>
      </tbody>
    </table>
  </div>

  <div class="fig-wrap">
    <img src="{fig_uri('fig5_cv_pipeline_profile.png')}" alt="CV Pipeline Profile">
    <div class="caption">Fig. 5. Real-video CPU evaluation on 4K <code>traffic (1).mp4</code>: (a) approach counts, (b) consistent ms/frame inference latency.</div>
  </div>

  <p class="noindent">Table VI retains our YOLO11s validation results (13 images, 21 plates). Profiling the closed-loop CV pipeline on 4K Mumbai footage (<code>traffic (1).mp4</code>, Fig. 5) yielded <b>149.8 ms/frame (6.68 FPS CPU)</b> for YOLOv8+ByteTrack demand counting and <b>260.8 ms/frame (3.84 FPS CPU)</b> for 3-model violation+EasyOCR detection. On a visually audited 6-frame pilot check (foreground/midground visible vehicles), YOLOv8 achieved MAE = 2.83, RMSE = 3.72, tending to overcount distant background vehicles at conf = 0.25 (e.g., frame 300: 18 predicted vs. 10 foreground visible).</p>

  <h2>VI. Discussion and Limitations</h2>
  <p class="noindent">Two overarching findings emerge. First, explicit time-based Green Corridor priority consistently eliminates most ambulance delay (24–52.5%) regardless of base controller, while well-tuned classical <i>Max-Pressure</i> matches or surpasses local PPO on waiting time, throughput (+20.2%), and CO<sub>2</sub> (−8.9%), echoing benchmark evidence {cite('ault2021resco')}. Second, the safety and evidentiary layers matter operationally: omitting clearance inflates simulated speed only through 450 unsafe switches, and ignoring NTP drift turns safe <span class="sc">Yellow</span> windows into false citations.</p>
  <p>Key limitations remain: (i) simulations use synthetic grids rather than an OpenStreetMap-calibrated city corridor with heterogeneous vehicles (two-wheelers, auto-rickshaws, buses); (ii) the TraCI emissions script did not yet insert explicit yellow transition phases; (iii) PPO (mixed) reflects a single training run and <i>PPO v3</i> trades fairness for speed under heavy preemption; (iv) the plate-detection (13 images) and CV count-pilot (6 frames) sets are too small to claim general field accuracy, and OCR character error rate (CER) requires a 50–100 sample labeled benchmark via <code>evaluate_cv_anpr.py --ground-truth</code>; and (v) audit logs and revocation lists currently rotate in memory rather than persistent Redis/PostgreSQL storage backed by real NTCIP/MQTT hardware.</p>

  <h2>VII. Conclusion</h2>
  <p class="noindent">We presented an integrated, fail-safe ITMS uniting adaptive/RL signal control, multi-ambulance Green Corridor preemption, camera-derived queue estimation, and non-repudiable signal-aware enforcement. Retaining our honest 2×2 result that local PPO matches rather than beats max-pressure, we demonstrated strong ambulance delay reductions (24–52.5%), +20.2% SUMO throughput and −8.9% CO<sub>2</sub> gains under max-pressure, 0 unsafe direct switches and 35% fewer downstream overflows from the safety interlock stack, 0.00% false citations across ±1000 ms NTP skew, and 100% (120/120) tamper detection at 14.4 μs/entry. Future work focuses on OpenStreetMap corridor calibration with yellow-interlocked SUMO phases, 50–100 labeled ANPR/OCR clips, persistent audit storage, and constrained multi-agent RL combining safety with cross-street equity.</p>

  <h2>References</h2>
  {refs_html}
</div>
</body>
</html>
"""


def main():
    refs = parse_bib(BIB_PATH)
    print(f"[build_pdf] Parsed {len(refs)} references from {BIB_PATH}")
    doc = build_html(refs)
    with open(HTML_PATH, "w", encoding="utf-8") as f:
        f.write(doc)

    chrome = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    if not os.path.exists(chrome):
        chrome = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
    file_url = "file:///" + HTML_PATH.replace("\\", "/")
    cmd = [
        chrome,
        "--headless=new",
        "--disable-gpu",
        "--no-pdf-header-footer",
        f"--print-to-pdf={PDF_PATH}",
        file_url,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if res.returncode != 0 or not os.path.exists(PDF_PATH):
        print(res.stderr, file=sys.stderr)
        sys.exit(1)
    size_kb = os.path.getsize(PDF_PATH) / 1024.0
    print(f"[build_pdf] Generated {PDF_PATH} ({size_kb:.1f} KB)")


if __name__ == "__main__":
    main()
