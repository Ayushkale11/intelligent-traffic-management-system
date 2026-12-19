import React,{useCallback,useEffect,useMemo,useState} from 'react';
import{createRoot}from'react-dom/client';
import'./styles.css';

const API='/api';
async function api(path,options={}){
  const response=await fetch(API+path,{credentials:'include',...options,headers:{'Content-Type':'application/json',...(options.headers||{})}});
  if(!response.ok){let detail=`Request failed (${response.status})`;try{detail=(await response.json()).detail||detail}catch{};throw new Error(detail)}
  if(response.status===204)return null;return response.json();
}
function Status({s}){const label=(s||'unknown').replaceAll('_',' ').toUpperCase();return <span className={'status '+(s||'unknown').toLowerCase()}><i/>{label}</span>}
function ErrorMessage({children}){return children?<div className="error-box" role="alert">{children}</div>:null}
function validRegistration(value){
  const plate=(value||'').toUpperCase().replace(/[^A-Z0-9]/g,'');
  if(!plate)return false;
  const states=new Set('AN AP AR AS BR CG CH DD DL DN GA GJ HP HR JH JK KA KL LA LD MH ML MN MP MZ NL OD OR PB PY RJ SK TN TR TS TG UK UA UP WB'.split(' '));
  if(/^\d{2}BH\d{4}[A-Z]{1,2}$/.test(plate))return true;
  if(/^\d{1,3}(CD|CC|UN)\d{1,4}$/.test(plate))return true;
  if(/^[A-Z]{2}\d{2}TR\d{4}$/.test(plate)&&states.has(plate.slice(0,2)))return true;
  if(/^T\d{4}[A-Z]{2}\d{4}[A-Z]{0,2}$/.test(plate)&&states.has(plate.slice(5,7)))return true;
  if(/^\d{2}[A-Z]\d{5,6}[A-Z]?$/.test(plate))return true;
  const trade=plate.match(/^([A-Z]{2})(\d{1,2})TC(\d{1,4})$/);
  if(trade&&states.has(trade[1]))return true;
  const match=plate.match(/^([A-Z]{2})(\d{1,2})([A-Z]{0,3})(\d{1,4})$/);
  return Boolean(match&&states.has(match[1]));
}
function ocrLabel(v){
  if(v.normalized_registration)return {text:'Registration confirmed',cls:'approved'};
  if(v.ocr_consensus_passed)return {text:'OCR consensus passed',cls:'approved'};
  if((v.ocr_ambiguous_frames||[]).length>0||(v.ocr_alternatives||[]).length>1)return {text:'Conflicting OCR reads',cls:'pending'};
  if(!v.suggested_registration)return {text:'Registration unreadable',cls:'rejected'};
  return {text:'Manual registration confirmation required',cls:'pending'};
}
function Login({onLogin}){
  const[email,setEmail]=useState(''),[password,setPassword]=useState(''),[error,setError]=useState(''),[busy,setBusy]=useState(false);
  async function submit(e){e.preventDefault();setBusy(true);setError('');try{await api('/auth/login',{method:'POST',body:JSON.stringify({email,password})});onLogin()}catch(err){setError(err.message)}finally{setBusy(false)}}
  return <div className="login"><form className="login-card" onSubmit={submit}><div className="logo">🚦</div><small>ADMIN PORTAL</small><h1>Traffic Penalty System</h1><p>Sign in to review detected violations & e-challans.</p><ErrorMessage>{error}</ErrorMessage><label htmlFor="login-email">Email</label><input id="login-email" required type="email" autoComplete="username" value={email} onChange={e=>setEmail(e.target.value)} placeholder="admin@example.com"/><label htmlFor="login-password">Password</label><input id="login-password" required type="password" autoComplete="current-password" value={password} onChange={e=>setPassword(e.target.value)}/><button disabled={busy}>{busy?'Signing in…':'Login →'}</button></form></div>
}
function Table({items,loading,onView}){
  return <div className="table-wrap"><table><thead><tr><th>Event</th><th>Camera</th><th>Vehicle</th><th>Registration</th><th>OCR status</th><th>Signal</th><th>Date & time</th><th>Evidence</th><th>Fine</th><th>Review</th><th>Payment</th><th/></tr></thead><tbody>{loading?<tr><td colSpan="12" className="empty">Loading violations…</td></tr>:items.length?items.map(v=><tr key={v.id}><td><b>{v.violation_id||v.id}</b></td><td>{v.camera_id||'—'}</td><td>{v.vehicle_class||'—'}</td><td>{v.normalized_registration||v.penalty?.registration||(v.suggested_registration?`Suggested: ${v.suggested_registration}`:'Unconfirmed')}</td><td>{v.ocr_consensus_passed?`Consensus (${v.ocr_votes||0})`:`${Math.round((v.ocr_selected_confidence??v.ocr_confidence??0)*100)}%`}</td><td>{v.signal_state||'unknown'}</td><td>{v.event_timestamp?new Date(v.event_timestamp).toLocaleString():''}</td><td>{v.evidence_status||(v.required_evidence_complete?'complete':'incomplete')}</td><td>{v.penalty?<span><b>₹{v.penalty.fine_amount}</b> <small className="fine-ref">{v.penalty.reference}</small>{v.penalty.auto_generated&&<span className="auto-badge">LEGACY AUTO</span>}</span>:<span>—</span>}</td><td><Status s={v.review_status}/></td><td>{v.payment_status?<Status s={v.payment_status}/>:<span>—</span>}</td><td><button className="view" onClick={()=>onView(v.violation_id||v.id)}>Review</button></td></tr>):<tr><td colSpan="12" className="empty">No violations match these filters.</td></tr>}</tbody></table></div>;
}
function Dashboard({stats,items,onView,onAll,loading,fineAmount,setFineAmount,onSaveFine}){
 const cards=[
   ['Total Violations',stats?.total_violations??'—','▤'],
   ['Pending Review',stats?.pending_review??'—','◷'],
   ['Approved',stats?.approved_violations??'—','✓'],
   ['Rejected',stats?.rejected_violations??'—','×'],
   ['Simulated Penalties',stats?.total_penalties??'—','₹'],
   ['Legacy Auto-Generated Records',stats?.auto_generated_penalties??'—','⚠'],
   ['Paid',stats?.paid_penalties??'—','✓'],
   ['Unpaid',stats?.unpaid_penalties??'—','◷'],
   ['Total Recordings',stats?.total_recordings??'—','▶'],
   ['Processed Frames',stats?.processed_frames??'—','◫'],
   ['Detected Vehicles',stats?.detected_vehicles??'—','⌖'],
   ['Confirmed Crossings',stats?.confirmed_crossings??'—','⇄'],
   ['Red-Light Candidates',stats?.red_light_candidates??'—','●'],
   ['Unreadable Registrations',stats?.unreadable_registrations??'—','?'],
   ['Processing FPS',stats?.latest_processing_fps??'—','⚡'],
 ];
 return <><div className="intro"><div><h2>Overview</h2><p>Live review and simulated penalty totals from MongoDB. Penalties remain simulated.</p></div><button onClick={onAll}>View violations →</button></div><div className="cards">{cards.map(c=><div className="card" key={c[0]}><span className="card-icon">{c[2]}</span><strong>{c[1]}</strong><b>{c[0]}</b></div>)}</div><div className="panel fine-settings"><div><h2>Default simulated fine</h2><p>Used only after an authorized reviewer approves a fully verified candidate.</p></div><label>₹ <input type="number" min="0" value={fineAmount} onChange={e=>setFineAmount(e.target.value)}/></label><button onClick={onSaveFine}>Save fine</button></div><div className="panel"><div className="panel-head"><div><h2>Recent Violations & Fines</h2><p>Latest red-light candidates and simulated penalties.</p></div><button className="link" onClick={onAll}>View all</button></div><Table items={items} loading={loading} onView={onView}/></div></>
}
function ViolationList({items,loading,total,page,setPage,filters,setFilters,onView,onExport}){
 const change=(k,v)=>setFilters(old=>({...old,[k]:v}));
 return <><div className="intro"><div><h2>Violations</h2><p>Filter camera events and review evidence before approval.</p></div><button onClick={onExport}>Export filtered CSV</button></div><div className="filters"><input aria-label="Registration search" placeholder="Search registration…" value={filters.q} onChange={e=>change('q',e.target.value)}/><select aria-label="Review status" value={filters.review_status} onChange={e=>change('review_status',e.target.value)}><option value="">All review states</option><option value="pending">Pending</option><option value="pending_review">Pending review</option><option value="needs_more_evidence">Needs more evidence</option><option value="approved">Approved</option><option value="rejected">Rejected</option></select><select aria-label="Payment status" value={filters.payment_status} onChange={e=>change('payment_status',e.target.value)}><option value="">All payment states</option><option value="unpaid">Unpaid</option><option value="paid">Paid</option></select><select aria-label="Issue filter" value={filters.issue} onChange={e=>change('issue',e.target.value)}><option value="">All evidence states</option><option value="unreadable">Unreadable plates</option><option value="conflicting_ocr">Conflicting OCR</option><option value="signal_uncertain">Signal uncertainty</option><option value="incomplete_evidence">Incomplete evidence</option></select><input aria-label="Camera filter" placeholder="Camera ID…" value={filters.camera_id} onChange={e=>change('camera_id',e.target.value)}/><select aria-label="Vehicle type" value={filters.vehicle_class} onChange={e=>change('vehicle_class',e.target.value)}><option value="">All vehicle types</option><option value="car">Car</option><option value="motorcycle">Motorcycle</option><option value="bus">Bus</option><option value="truck">Truck</option><option value="auto-rickshaw">Auto-rickshaw</option></select><input aria-label="Start date" type="date" value={filters.date_from} onChange={e=>change('date_from',e.target.value)}/><input aria-label="End date" type="date" value={filters.date_to} onChange={e=>change('date_to',e.target.value)}/><button className="clear" onClick={()=>setFilters({q:'',review_status:'',payment_status:'',issue:'',camera_id:'',vehicle_class:'',date_from:'',date_to:''})}>Clear</button></div><div className="panel"><Table items={items} loading={loading} onView={onView}/><div className="pagination"><span>{total} results · page {page}</span><div><button disabled={page<=1} onClick={()=>setPage(page-1)}>← Previous</button><button disabled={page*20>=total} onClick={()=>setPage(page+1)}>Next →</button></div></div></div></>
}
function Detail({id,onBack,onChanged,defaultFine}){
 const [v,setV]=useState(null),[error,setError]=useState(''),[busy,setBusy]=useState(false),[correction,setCorrection]=useState(''),[fine,setFine]=useState('1000'),[note,setNote]=useState(''),[registrationConfirmed,setRegistrationConfirmed]=useState(false),[associationConfirmed,setAssociationConfirmed]=useState(false),[allowSpecial,setAllowSpecial]=useState(false),[zoomed,setZoomed]=useState(null);
 const load=useCallback(async()=>{setError('');try{const data=await api(`/violations/${encodeURIComponent(id)}`);setV(data);setCorrection(data.normalized_registration||data.suggested_registration||'')}catch(e){setError(e.message)}},[id]);
 useEffect(()=>{load()},[load]);
 useEffect(()=>{setFine(String(defaultFine))},[defaultFine]);
 useEffect(()=>{
  if(!zoomed)return;
  const onKey=e=>{if(e.key==='Escape')setZoomed(null)};
  window.addEventListener('keydown',onKey);
  return ()=>window.removeEventListener('keydown',onKey);
 },[zoomed]);
 async function review(action){setBusy(true);setError('');try{await api(`/violations/${encodeURIComponent(id)}/review`,{method:'POST',body:JSON.stringify({action,corrected_registration:correction,registration_confirmed:registrationConfirmed,plate_association_confirmed:associationConfirmed,allow_special_format:allowSpecial,fine_amount:Number(fine),note})});await load();onChanged()}catch(e){setError(e.message)}finally{setBusy(false)}}
 async function paid(){setBusy(true);try{await api(`/penalties/${encodeURIComponent(v.penalty.reference)}/mark-paid`,{method:'POST',body:JSON.stringify({note})});await load();onChanged()}catch(e){setError(e.message)}finally{setBusy(false)}}
 if(!v)return <><button className="back" onClick={onBack}>← Back to violations</button><ErrorMessage>{error}</ErrorMessage><div className="panel loading">Loading violation…</div></>;
 const canReview=['pending','pending_review','needs_more_evidence'].includes(v.review_status);
 const redVerified=v.signal_state==='red'?(v.crossing?.decision==='pending_review'&&v.crossing?.reason==='crossing_fully_inside_red'&&v.signal_verification?.decision==='pending_review'&&v.crossing_confirmed):true;
 const evidenceReady=Boolean(v.required_evidence_complete&&v.has_plate_crop&&v.has_plate_source_frame);
 const cleanedCorrection=(correction||'').toUpperCase().replace(/[^A-Z0-9]/g,'');
 const formatLooksPossible=validRegistration(correction)||(allowSpecial&&cleanedCorrection.length>=4);
 const canApprove=canReview&&!busy&&redVerified&&evidenceReady&&registrationConfirmed&&associationConfirmed&&formatLooksPossible&&note.trim().length>0;
 const ocrBadge=ocrLabel(v);
 const image=(kind,label,available=true)=>{
  if(!available)return null;
  const src=`${API}/evidence/${encodeURIComponent(v.violation_id)}/${kind}`;
  return <div key={kind}><b>{label}</b><button type="button" className="zoom-btn" onClick={()=>setZoomed({src,label})}><img alt={label} src={src}/></button></div>;
 };
 const sigStatus=String(v.signal_verification_status||'UNKNOWN').toUpperCase();
 const sigCls=sigStatus==='VERIFIED'?'approved':(sigStatus==='INVALID'?'rejected':(sigStatus==='AMBIGUOUS'||sigStatus==='UNKNOWN'?'needs_more_evidence':'pending_review'));
 const evStatus=String(v.evidence_integrity_status||'INCOMPLETE').toUpperCase();
 return <><button className="back" onClick={onBack}>← Back to violations</button><ErrorMessage>{error}</ErrorMessage>{zoomed&&<div className="lightbox" role="dialog" aria-modal="true" aria-label={zoomed.label} onClick={()=>setZoomed(null)}><div className="lightbox-card" onClick={e=>e.stopPropagation()}><div><b>{zoomed.label}</b><button type="button" onClick={()=>setZoomed(null)}>Close (Esc)</button></div><img alt={zoomed.label} src={zoomed.src}/></div></div>}<div className="detail"><div className="panel detail-main"><div className="detail-head"><div><small>EVENT {v.violation_id}</small><h2>{v.violation_type||'Red-light crossing candidate'}</h2></div><div className="badges"><span className={`status ${ocrBadge.cls}`}><i/>{ocrBadge.text.toUpperCase()}</span><span className={`status ${sigCls}`}><i/>SIGNAL: {sigStatus}</span><Status s={v.review_status}/></div></div>
 <div className="fields">{[['Suggested registration',v.suggested_registration||'Unreadable / unconfirmed'],['Junction / movement',`${v.junction_id} / ${v.movement_id}`],['Camera',v.camera_id],['Event time',v.event_timestamp?new Date(v.event_timestamp).toLocaleString():'' ],['Capture timestamp (ms)',v.capture_ts_ms??'Unavailable'],['Vehicle track',v.vehicle_tracking_id],['Vehicle type',v.vehicle_class],['Signal state',v.signal_state],['Signal verification',sigStatus],['Signal confidence',v.signal_confidence!=null?`${Math.round(v.signal_confidence*100)}%`:'—'],['Signal check',v.signal_verification?.reason||v.crossing?.reason],['Crossing confirmed',v.crossing_confirmed?'Yes':'No'],['Detection confidence',`${Math.round((v.detection_confidence??v.plate_detection_confidence??0)*100)}%`],['OCR confidence',`${Math.round((v.ocr_selected_confidence??v.ocr_confidence??0)*100)}%`],['OCR consensus',v.ocr_consensus_passed?`${v.ocr_votes} frames · ${Math.round((v.ocr_consensus_agreement||0)*100)}% agreement`:`Not passed (${v.ocr_votes||0} votes · ${Math.round((v.ocr_consensus_agreement||0)*100)}% agreement)`],['OCR engine',v.ocr_engine||'—'],['Evidence integrity',evStatus],['Evidence completeness',v.evidence_status||'unknown'],['Penalty status',v.penalty_status||v.review_status],['Approval policy notes',(v.approval_reasons||[]).join(', ')||'—'],['Calibration',v.calibration_version],['Signal timeline',v.signal_timeline_version]].map(x=><div key={x[0]}><small>{x[0]}</small><b>{x[1]||'—'}</b></div>)}</div>
 <h3>OCR output</h3><div className="ocr-raw"><b>Observed raw text:</b> {v.raw_ocr||'No readable text'}{v.ocr_suggested_correction&&v.ocr_suggested_correction!==v.raw_ocr&&<p>Format-based suggestion (not an observed read): <b>{v.ocr_suggested_correction}</b></p>}</div>
 <details className="diagnostics"><summary>OCR alternatives & frame votes ({(v.ocr_sample_results||[]).length})</summary>{(v.ocr_alternatives||[]).length>0&&<ul>{v.ocr_alternatives.map((a,i)=><li key={`alt-${i}`}>Candidate <b>{a.text}</b> · {a.votes} frame votes · weight {(a.weight||0).toFixed(2)}</li>)}</ul>}{(v.ocr_sample_results||[]).length?<ul>{v.ocr_sample_results.map((r,i)=><li key={i}>Frame {r.frame_id}: “{r.raw_text||r.text||'empty'}” · {r.engine||'unknown'} · {Math.round((r.confidence||0)*100)}% OCR · {Math.round((r.quality||0)*100)}% crop quality</li>)}</ul>:<p>No OCR samples were usable.</p>}</details>
 <details className="diagnostics"><summary>Plate detector and quality diagnostics ({(v.plate_detection_diagnostics||[]).length})</summary>{(v.plate_detection_diagnostics||[]).length?<ul>{v.plate_detection_diagnostics.map((r,i)=><li key={i}>Frame {r.frame_id??'—'}: {r.reason||'candidate'} · box {r.width??'—'}×{r.height??'—'} · detector {Math.round((r.confidence||0)*100)}% · sharpness {Math.round(r.quality?.sharpness??0)} · quality {Math.round((r.quality?.score||0)*100)}%</li>)}</ul>:<p>No plate candidates were recorded.</p>}</details>
 <h3>Evidence</h3><div className="media">{v.has_event_clip&&<div className="video"><b>Event clip ({v.event_clip_status||'generated'})</b><video controls preload="metadata" src={`${API}/evidence/${encodeURIComponent(v.violation_id)}/video`}/></div>}{image('before','Before crossing',v.has_before_frame)}{image('frame','Crossing frame',true)}{image('after','After crossing',v.has_after_frame)}{image('plate_source','Plate source frame',v.has_plate_source_frame)}{image('plate','Original plate crop',v.has_plate_crop)}{image('ocr','Selected processed crop',v.has_ocr_crop)}{image('annotated','Annotated plate-source frame',v.has_annotated_frame)}</div>
 <h3>Review history</h3><div className="history">{(v.review_history||[]).length?(v.review_history||[]).map((h,i)=><p key={i}><b>{h.action}</b> by {h.actor_email} · {h.created_at?new Date(h.created_at).toLocaleString():''}{h.details?.note?` — ${h.details.note}`:''}</p>):<p>No administrator decisions yet.</p>}</div>
 {v.penalty&&<div className="penalty-box"><h3>Simulated penalty</h3><p><b>{v.penalty.reference}</b> · ₹{v.penalty.fine_amount} · <Status s={v.penalty.payment_status}/></p>{v.penalty.payment_status==='unpaid'&&<button disabled={busy} onClick={paid}>Mark simulated payment as paid</button>}</div>}</div>
 <aside className="panel review"><h3>Administrator review</h3><p>Check the original frames, plate crop, full-red signal interval, and vehicle/plate association. Penalties are simulated.</p><Status s={v.review_status}/>{canReview?<><label htmlFor="review-registration">Registration verified against original crop</label><input id="review-registration" value={correction} onChange={e=>setCorrection(e.target.value.toUpperCase())} placeholder="Enter only clearly readable characters"/><label className="confirm-row"><input type="checkbox" checked={registrationConfirmed} onChange={e=>setRegistrationConfirmed(e.target.checked)}/> I manually confirmed the full registration</label><label className="confirm-row"><input type="checkbox" checked={associationConfirmed} onChange={e=>setAssociationConfirmed(e.target.checked)}/> I confirmed this plate belongs to this vehicle</label><label className="confirm-row"><input type="checkbox" checked={allowSpecial} onChange={e=>setAllowSpecial(e.target.checked)}/> Special / legacy registration format</label><label htmlFor="fine-amount">Fine amount (₹), frozen on approval</label><input id="fine-amount" type="number" min="0" value={fine} onChange={e=>setFine(e.target.value)}/><label htmlFor="review-note">Review reason</label><textarea id="review-note" value={note} onChange={e=>setNote(e.target.value)} rows="3"/>{!redVerified&&<p className="review-blocked">Approval is disabled: the crossing interval is not fully covered by verified red signal data.</p>}{!evidenceReady&&<p className="review-blocked">Approval is disabled: before/crossing/after, original plate crop, and source-frame evidence are required.</p>}<button disabled={!canApprove} onClick={()=>review('approve')}>✓ Approve and create simulated penalty</button><button disabled={busy} onClick={()=>review('request_more_evidence')}>↻ Request more evidence</button><button disabled={busy} onClick={()=>review('reject')}>× Reject event</button></>:<p>This event has been reviewed. Changes are recorded in the history.</p>}</aside></div></>;
}
export function App(){
 const[authenticated,setAuthenticated]=useState(null),[page,setPage]=useState('dashboard'),[items,setItems]=useState([]),[stats,setStats]=useState(null),[selected,setSelected]=useState(null),[loading,setLoading]=useState(false),[error,setError]=useState(''),[pageNo,setPageNo]=useState(1),[total,setTotal]=useState(0),[mobileOpen,setMobileOpen]=useState(false);
 const[filters,setFilters]=useState({q:'',review_status:'',payment_status:'',issue:'',camera_id:'',vehicle_class:'',date_from:'',date_to:''}),[fineAmount,setFineAmount]=useState('1000');
 const params=useMemo(()=>{const p=new URLSearchParams();Object.entries(filters).forEach(([k,v])=>v&&p.set(k,k==='date_from'?`${v}T00:00:00`:k==='date_to'?`${v}T23:59:59`:v));p.set('page',pageNo);p.set('page_size','20');return p.toString()},[filters,pageNo]);
 const check=useCallback(async()=>{try{await api('/auth/me');setAuthenticated(true)}catch{setAuthenticated(false)}},[]);
 useEffect(()=>{check()},[check]);
 useEffect(()=>{if(authenticated)api('/settings/fine').then(x=>setFineAmount(String(x.amount))).catch(e=>setError(e.message))},[authenticated]);
 const refresh=useCallback(async()=>{if(!authenticated)return;setLoading(true);setError('');try{const[list,summary]=await Promise.all([api(`/violations?${params}`),api('/stats')]);setItems(list.items);setTotal(list.total);setStats(summary)}catch(e){setError(e.message)}finally{setLoading(false)}},[authenticated,params]);
 useEffect(()=>{refresh()},[refresh]);
 useEffect(()=>{setPageNo(1)},[filters]);
 async function exportCsv(){try{const f={...filters};if(f.date_from)f.date_from+=`T00:00:00`;if(f.date_to)f.date_to+=`T23:59:59`;const r=await fetch(`${API}/export.csv?${new URLSearchParams(Object.fromEntries(Object.entries(f).filter(([,v])=>v)))}`,{credentials:'include'});if(!r.ok)throw new Error('CSV export failed');const blob=await r.blob(),url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download='itms-violations.csv';a.click();URL.revokeObjectURL(url)}catch(e){setError(e.message)}}
 async function saveFine(){try{const data=await api('/settings/fine',{method:'PUT',body:JSON.stringify({amount:Number(fineAmount)})});setFineAmount(String(data.amount))}catch(e){setError(e.message)}}
 async function logout(){try{await api('/auth/logout',{method:'POST'})}finally{setAuthenticated(false);setPage('dashboard');setSelected(null)}}
 if(authenticated===null)return <div className="loading">Connecting to ITMS…</div>;
 if(!authenticated)return <Login onLogin={()=>setAuthenticated(true)}/>;
 const openDetail=id=>{setSelected(id);setPage('detail')};
 return <div className="app"><aside className={mobileOpen?'open':''}><div className="brand">🚦 <b>Traffic Admin</b><small>Penalty System</small></div><nav><button className={page==='dashboard'?'active':''} onClick={()=>{setPage('dashboard');setSelected(null);setMobileOpen(false)}}>⌂ Dashboard</button><button className={page!=='dashboard'?'active':''} onClick={()=>{setPage('violations');setSelected(null);setMobileOpen(false)}}>▤ Violations</button><a href="http://localhost:5173/" style={{color:'#aeb9c8',padding:'12px 14px',textDecoration:'none',display:'block',borderRadius:'8px'}}>← Detector App</a></nav><button className="logout" onClick={logout}>↪ Logout</button></aside><main><header><button className="mobile-menu" onClick={()=>setMobileOpen(!mobileOpen)}>☰</button><div><small>ADMIN PANEL</small><h1>{page==='dashboard'?'Dashboard':page==='violations'?'Violations':'Violation Review'}</h1></div><span>Administrator <i>A</i></span></header><section><ErrorMessage>{error}</ErrorMessage>{page==='dashboard'?<Dashboard stats={stats} items={items.slice(0,5)} loading={loading} onView={openDetail} onAll={()=>setPage('violations')} fineAmount={fineAmount} setFineAmount={setFineAmount} onSaveFine={saveFine}/>:page==='violations'?<ViolationList items={items} loading={loading} total={total} page={pageNo} setPage={setPageNo} filters={filters} setFilters={setFilters} onView={openDetail} onExport={exportCsv}/>:<Detail id={selected} onBack={()=>setPage('violations')} onChanged={refresh} defaultFine={fineAmount}/>}</section></main></div>
}

const rootElement=document.getElementById('root');
if(rootElement)createRoot(rootElement).render(<App/>);
