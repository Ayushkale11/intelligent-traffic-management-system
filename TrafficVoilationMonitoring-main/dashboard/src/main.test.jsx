/** @vitest-environment jsdom */
import React from 'react';
import {afterEach,beforeEach,describe,expect,it,vi} from 'vitest';
import {cleanup,render,screen,waitFor} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {App} from './main.jsx';

const event={id:'evt-1',violation_id:'evt-1',junction_id:'junction-1',camera_id:'camera-1',movement_id:'north',event_timestamp:'2026-11-30T10:00:00+05:30',normalized_registration:'',suggested_registration:'MH12AB1234',ocr_confidence:.8,ocr_selected_confidence:.8,plate_detection_confidence:.91,vehicle_tracking_id:'17',signal_state:'red',signal_verification:{decision:'pending_review',signal_state:'red'},crossing_confirmed:true,crossing:{decision:'pending_review',reason:'crossing_fully_inside_red'},required_evidence_complete:true,calibration_version:'cal-1',signal_timeline_version:'sig-1',review_status:'pending_review',has_plate_crop:true,has_plate_source_frame:true,has_before_frame:true,has_after_frame:true,has_ocr_crop:true,has_annotated_frame:true,review_history:[],penalty:null};
let authenticated,approved,calls;

function reply(data,status=200){return {ok:status<400,status,json:async()=>data,blob:async()=>new Blob(['csv'])}}

beforeEach(()=>{
  authenticated=false;approved=false;calls=[];
  globalThis.fetch=vi.fn(async(url,options={})=>{
    const path=String(url).replace(/^\/api/,'');calls.push({url:String(url),options});
    if(path==='/auth/me')return authenticated?reply({email:'admin@example.test',role:'admin'}):reply({detail:'Sign in required'},401);
    if(path==='/auth/login'&&options.method==='POST'){
      const body=JSON.parse(options.body);
      if(body.password!=='correct-password')return reply({detail:'Invalid email or password'},401);
      authenticated=true;return reply({email:body.email,role:'admin'});
    }
    if(path==='/auth/logout'){authenticated=false;return reply({ok:true})}
    if(path==='/settings/fine')return reply({amount:1000});
    if(path==='/stats')return reply({total_violations:1,pending_review:approved?0:1,approved_violations:approved?1:0,rejected_violations:0,total_penalties:approved?1:0,auto_generated_penalties:0,paid_penalties:0,unpaid_penalties:approved?1:0});
    if(path.startsWith('/violations?'))return reply({items:[event],total:1,page:1,page_size:20});
    if(path==='/violations/evt-1/review'&&options.method==='POST'){
      approved=true;return reply({...event,review_status:'approved'});
    }
    if(path==='/violations/evt-1')return reply({...event,review_status:approved?'approved':'pending_review',review_history:approved?[{action:'approved',actor_email:'admin@example.test',created_at:'2026-11-30T10:01:00+05:30',details:{registration:'MH12AB1234'}}]:[]});
    return reply({detail:'Not found'},404);
  });
});
afterEach(()=>cleanup());

async function signIn(user){
  await screen.findByLabelText('Email');
  await user.type(screen.getByLabelText('Email'),'admin@example.test');
  await user.type(screen.getByLabelText('Password'),'correct-password');
  await user.click(screen.getByRole('button',{name:'Login →'}));
  await screen.findByRole('heading',{name:'Dashboard'});
}

describe('admin dashboard',()=>{
  it('rejects invalid login without entering demo mode',async()=>{
    const user=userEvent.setup();render(<App/>);
    await screen.findByLabelText('Email');
    await user.type(screen.getByLabelText('Email'),'admin@example.test');
    await user.type(screen.getByLabelText('Password'),'wrong-password');
    await user.click(screen.getByRole('button',{name:'Login →'}));
    expect((await screen.findByRole('alert')).textContent).toContain('Invalid email or password');
  });

  it('logs in and loads real API-backed statistics',async()=>{
    const user=userEvent.setup();render(<App/>);await signIn(user);
    expect(await screen.findByText('Pending Review')).toBeTruthy();
    expect(globalThis.fetch).toHaveBeenCalledWith('/api/stats',expect.objectContaining({credentials:'include'}));
  });

  it('searches the API-backed violation list by registration',async()=>{
    const user=userEvent.setup();render(<App/>);await signIn(user);
    await user.click(screen.getByRole('button',{name:'▤ Violations'}));
    const input=screen.getByRole('textbox',{name:'Registration search'});
    await user.type(input,'MH12');
    await waitFor(()=>expect(calls.some(c=>c.url.includes('q=MH12'))).toBe(true));
  });

  it('opens evidence and records an explicit approval decision',async()=>{
    const user=userEvent.setup();render(<App/>);await signIn(user);
    await user.click(screen.getByRole('button',{name:'▤ Violations'}));
    await user.click(await screen.findByRole('button',{name:'Review'}));
    expect((await screen.findByAltText('Crossing frame')).getAttribute('src')).toBe('/api/evidence/evt-1/frame');
    expect(screen.getByAltText('Original plate crop').getAttribute('src')).toBe('/api/evidence/evt-1/plate');
    await user.click(screen.getByLabelText('I manually confirmed the full registration'));
    await user.click(screen.getByLabelText('I confirmed this plate belongs to this vehicle'));
    await user.type(screen.getByLabelText('Review reason'),'confirmed against source images');
    await user.click(screen.getByRole('button',{name:/Approve and create simulated penalty/}));
    await waitFor(()=>expect(calls.some(c=>c.url==='/api/violations/evt-1/review'&&c.options.method==='POST')).toBe(true));
    expect((await screen.findAllByText('APPROVED',{exact:true})).length).toBeGreaterThan(0);
  });

  it('logs out and returns to the administrator login form',async()=>{
    const user=userEvent.setup();render(<App/>);await signIn(user);
    await user.click(screen.getByRole('button',{name:'↪ Logout'}));
    expect(await screen.findByRole('heading',{name:'Traffic Penalty System'})).toBeTruthy();
    expect(calls.some(c=>c.url==='/api/auth/logout')).toBe(true);
  });

  it('displays auto-generated fines on the admin dashboard',async()=>{
    const autoEvent={...event,id:'evt-auto',violation_id:'evt-auto',review_status:'approved',auto_generated:true,payment_status:'unpaid',penalty:{reference:'SIM-AUTO123',fine_amount:1000,payment_status:'unpaid',auto_generated:true}};
    const prevFetch=globalThis.fetch;
    globalThis.fetch=vi.fn(async(url,options={})=>{
      const path=String(url).replace(/^\/api/,'');
      if(path==='/stats')return reply({total_violations:1,pending_review:0,approved_violations:1,rejected_violations:0,total_penalties:1,auto_generated_penalties:1,paid_penalties:0,unpaid_penalties:1});
      if(path.startsWith('/violations?'))return reply({items:[autoEvent],total:1,page:1,page_size:20});
      return prevFetch(url,options);
    });
    const user=userEvent.setup();render(<App/>);await signIn(user);
    expect(await screen.findByText('Legacy Auto-Generated Records')).toBeTruthy();
    expect(await screen.findByText('SIM-AUTO123')).toBeTruthy();
    expect(await screen.findByText('LEGACY AUTO')).toBeTruthy();
  });

  it('keeps approval disabled until registration, association, signal, and evidence are confirmed',async()=>{
    const user=userEvent.setup();render(<App/>);await signIn(user);
    await user.click(screen.getByRole('button',{name:'▤ Violations'}));
    await user.click(await screen.findByRole('button',{name:'Review'}));
    expect(screen.getByRole('button',{name:/Approve and create simulated penalty/}).disabled).toBe(true);
  });

  it('filters by evidence issue and displays new overview metrics',async()=>{
    const user=userEvent.setup();render(<App/>);await signIn(user);
    expect(await screen.findByText('Total Recordings')).toBeTruthy();
    expect(await screen.findByText('Processing FPS')).toBeTruthy();
    await user.click(screen.getByRole('button',{name:'▤ Violations'}));
    await user.selectOptions(screen.getByLabelText('Issue filter'),'unreadable');
    await waitFor(()=>expect(calls.some(c=>c.url.includes('issue=unreadable'))).toBe(true));
  });
});
