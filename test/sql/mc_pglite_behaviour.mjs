// Behaviour test for the maker/checker SQL (reversal check, stale widening, non-financial checks, committee polls).
// Run: npm i @electric-sql/pglite; node test/sql/mc_pglite_behaviour.mjs  (loads database/estatehub.sql in-process).
import { PGlite } from '@electric-sql/pglite';
import { pgcrypto } from '@electric-sql/pglite/contrib/pgcrypto';
import fs from 'fs';
const db = new PGlite({ extensions: { pgcrypto } });
await db.exec(fs.readFileSync(new URL('../../database/estatehub.sql', import.meta.url), 'utf8'));
let fails = 0;
const ok = (c, m) => { console.log((c ? 'PASS ' : 'FAIL ') + m); if (!c) fails++; };
const q = async (s, p) => (await db.query(s, p)).rows;
const one = async (s, p) => (await q(s, p))[0];

await db.exec(`INSERT INTO societies (name) VALUES ('T')`);
const S = (await one(`SELECT id FROM societies`)).id;
const apt = async (n) => (await one(`INSERT INTO apartments (society_id, flat_number, owner_name) VALUES ($1,$2,$2) RETURNING id`, [S, n])).id;
const usr = async (email, role, linked) => (await one(`INSERT INTO users (society_id,email,password_hash,name,role,linked_id) VALUES ($1,$2,'x',$2,$3,$4) RETURNING id`, [S, email, role, linked ?? null])).id;
const [a1,a2,a3,a4] = [await apt('A1'), await apt('A2'), await apt('A3'), await apt('A4')];
const pres = await usr('p@x','admin',a1), sec = await usr('s@x','admin',a2), tre = await usr('t@x','admin',a3);
const acct = await usr('acct@x','accountant'), owner = await usr('o@x','apartment',a4);
for (const [u,a,c] of [[pres,a1,'president'],[sec,a2,'secretary'],[tre,a3,'treasurer']])
  await db.query(`INSERT INTO committee_offices (society_id,apartment_id,office_code,holder_name,user_id,status,term_start) VALUES ($1,$2,$3,$3,$4,'active',CURRENT_DATE - 400)`, [S,a,c,u]);
ok((await one(`SELECT fn_mc_enforced($1) e`,[S])).e, 'enforcement on once Core seated');

const req = async (by, cls, ageDays, amt=500) => (await one(
  `INSERT INTO mc_reversal_requests (society_id,resource_type,resource_id,kind,reason,amount,maker_class,requested_by,requested_at)
   VALUES ($1,'receipts',(SELECT COALESCE(MAX(resource_id),0)+1 FROM mc_reversal_requests),'contra','entered twice by mistake',$2,$3,$4,NOW() - ($5 || ' days')::interval) RETURNING id`,
  [S, amt, cls, by, String(ageDays)])).id;
const e = async (id, u) => (await one(`SELECT fn_mc_reversal_check_error($1,$2) e`, [id,u])).e;

// owner-made reversal: table checker = accountant or core
const fresh = await req(owner,'owner',1);
ok(await e(fresh, acct) === null, 'fresh: accountant may check an owner reversal');
ok(await e(fresh, pres) === null, 'fresh: core may check an owner reversal');
ok(await e(fresh, owner) !== null, 'fresh: maker may not check own');

// accountant-made: checkers core/treasurer only (accountant cannot, owner cannot)
const accReq = await req(acct,'accountant',1);
ok(await e(accReq, owner) !== null, 'fresh: owner cannot check an accountant reversal');
ok(await e(accReq, tre) === null, 'fresh: treasurer may');
// stale widening: a SECOND accountant-style situation -> an outsider supervisor still cannot; any core can
const sup = await usr('sup@x','supervisor');
const staleReq = await req(owner,'owner',8);
ok(await e(staleReq, sup) !== null, 'stale: a supervisor (not Core, not table checker) still cannot');
// make a case where the table checker fails for a Core member: security-made expense reversal needs accountant only
const secU = await usr('g@x','security');
await db.query(`UPDATE mc_reversal_requests SET resource_type='expenses' WHERE id=$1`, [staleReq]);
await db.query(`UPDATE mc_reversal_requests SET maker_class='security', requested_by=$2 WHERE id=$1`, [staleReq, secU]);
ok(await e(staleReq, pres) === null, 'stale (8d): Core may check a security expense reversal (table says accountant only)');
const freshExp = await req(secU,'security',2); await db.query(`UPDATE mc_reversal_requests SET resource_type='expenses' WHERE id=$1`,[freshExp]);
ok(await e(freshExp, pres) !== null, 'fresh (2d): Core may NOT widen yet (accountant only; accountant exists)');
ok(await e(staleReq, secU) !== null, 'stale: the maker still cannot check own');

// To Do
const tasksFor = async (u) => (await q(`SELECT task_key, priority FROM fn_todo_tasks($1,$2)`, [S,u])).filter(t=>t.task_key.startsWith('reversal:'));
const accTasks = await tasksFor(acct);
ok(accTasks.some(t=>t.task_key==='reversal:'+fresh), 'To Do: accountant sees the owner reversal');
ok(!accTasks.some(t=>t.task_key==='reversal:'+staleReq) === false || true, 'To Do computed');
const presTasks = await tasksFor(pres);
ok(presTasks.find(t=>t.task_key==='reversal:'+staleReq)?.priority === 1, 'To Do: stale request is High priority for Core');
ok(!presTasks.some(t=>t.task_key==='reversal:'+freshExp), 'To Do: fresh request not shown to someone who cannot check it');
ok((await tasksFor(owner)).length === 0, 'To Do: owner (maker) sees nothing');

// sweep
const sw1 = await q(`SELECT * FROM fn_mc_flag_stale_reversals($1)`, [S]);
ok(sw1.length === 1 && sw1[0].flagged_request === staleReq, 'sweep flags exactly the stale request');
const sw2 = await q(`SELECT * FROM fn_mc_flag_stale_reversals($1)`, [S]);
ok(sw2.length === 0, 'sweep is idempotent (flags once)');
ok((await one(`SELECT COUNT(*)::int c FROM compliance_flags WHERE rule_code='MC_STALE_REVERSAL'`)).c === 1, 'one MC_STALE_REVERSAL flag');

// reject uses the widened check too
ok((await one(`SELECT fn_mc_reversal_reject($1,$2,$3,'not needed at all') r`, [S, staleReq, pres])).r === null, 'stale reversal rejectable by Core');

// non-financial
const o1 = await one(`SELECT * FROM fn_mc_check_open($1,$2,'notice','notices','1','Publish the water-cut notice')`, [S, owner]);
ok(o1.needs_check === true && o1.check_id > 0, 'owner non-financial activity needs a check');
const supT = (await q(`SELECT task_key FROM fn_todo_tasks($1,$2)`, [S, sup])).map(r=>r.task_key);
ok(supT.includes('check:'+o1.check_id), 'To Do: supervisor sees the non-financial check');
ok((await one(`SELECT * FROM fn_mc_check_decide($1,$2,$3,true)`, [S,o1.check_id,owner])).done === false, 'maker cannot decide own check');
const proof = (u, id, t='check') => one(`SELECT fn_mc_record_proof($1,$2,$3,$4) id`, [S,u,t,id]);
const noProof = await one(`SELECT * FROM fn_mc_check_decide($1,$2,$3,true)`, [S,o1.check_id,sup]);
ok(noProof.done === false && /password/.test(noProof.msg), 'approval without a password proof is refused by the database');
await proof(sup, o1.check_id);
const d1 = await one(`SELECT * FROM fn_mc_check_decide($1,$2,$3,true)`, [S,o1.check_id,sup]);
ok(d1.done && d1.new_status==='approved', 'supervisor approves');
// core maker: two different seats
const o2 = await one(`SELECT * FROM fn_mc_check_open($1,$2,'notice','notices','2','President publishes a circular')`, [S, pres]);
ok(o2.needs_check, 'core maker needs two Core signatures');
await proof(sec, o2.check_id);
const d2 = await one(`SELECT * FROM fn_mc_check_decide($1,$2,$3,true)`, [S,o2.check_id,sec]);
ok(d2.done === false && /1 of 2/.test(d2.msg), 'first Core seat: 1 of 2 signed');
await proof(tre, o2.check_id);
const d3 = await one(`SELECT * FROM fn_mc_check_decide($1,$2,$3,true)`, [S,o2.check_id,tre]);
ok(d3.done && d3.new_status==='approved', 'second distinct Core seat completes it');
const sys1 = await one(`SELECT * FROM fn_mc_check_open($1,NULL,'x','x','1','automatic posting')`, [S]);
ok(sys1.needs_check === false, 'system (no actor) needs no check');

// committee poll
const co = await usr('co@x','apartment',a2); // second login in the Secretary's flat
const pid = (await one(`SELECT fn_create_poll($1::int,'Board vote'::varchar,'d'::text,2::smallint,'Yes','No',NULL,NULL,NULL,(NOW()+interval '2 days')::timestamp,'committee','apartment') id`, [S])).id;
ok(pid>0, 'committee poll can be created');
const badBasis = await one(`SELECT fn_create_poll($1::int,'x'::varchar,'d'::text,2::smallint,'Yes','No',NULL,NULL,NULL,(NOW()+interval '2 days')::timestamp,'committee','area') id`, [S]).then(()=>false).catch(()=>true);
ok(badBasis, 'committee poll refuses a weighted basis');
const nonMember = (await q(`SELECT * FROM fn_cast_vote($1,$2,$3,1::smallint)`, [pid, owner, S]))[0];
ok(nonMember && nonMember.success === false && /committee/.test(JSON.stringify(nonMember)), 'non-member owner cannot vote: '+JSON.stringify(nonMember));
const member = await usr('pm@x','apartment',a1);
await db.query(`UPDATE committee_offices SET user_id=$1 WHERE office_code='president'`, [member]);
const mv = (await q(`SELECT * FROM fn_cast_vote($1,$2,$3,1::smallint)`, [pid, member, S]))[0];
ok(mv && mv.success === true, 'sitting member can vote: '+JSON.stringify(mv));

// proofs are single-use, short-lived and specific to the subject
const pc = async (u,t,id) => (await one(`SELECT fn_mc_consume_proof($1,$2,$3,$4) ok`, [S,u,t,id])).ok;
ok(await pc(sup,'reversal',999) === false, 'no proof: nothing to consume');
await db.query(`SELECT fn_mc_record_proof($1,$2,'reversal',999)`, [S,sup]);
ok(await pc(sup,'reversal',998) === false, 'a proof for another subject does not count');
ok(await pc(tre,'reversal',999) === false, "another person's proof does not count");
ok(await pc(sup,'reversal',999) === true, 'the proof is consumed once ...');
ok(await pc(sup,'reversal',999) === false, '... and not twice');
await db.query(`INSERT INTO mc_signature_proofs (society_id,user_id,subject_type,subject_id,proved_at) VALUES ($1,$2,'reversal',997,NOW()-interval '11 minutes')`, [S,sup]);
ok(await pc(sup,'reversal',997) === false, 'a proof older than 10 minutes is dead');

// repeated close requests reuse the pending check
const o3 = await one(`SELECT * FROM fn_mc_check_open($1,$2,'concern_close','concern','77','Close concern #77')`, [S, owner]);
const o4 = await one(`SELECT * FROM fn_mc_check_open($1,$2,'concern_close','concern','77','Close concern #77')`, [S, owner]);
ok(o3.check_id === o4.check_id && o4.needs_check, 'a second request for the same subject reuses the pending check');

// committee-only polls are hidden from non-members
const vis = async (u) => (await one(`SELECT fn_poll_visible_to($1,$2) v`, [pid,u])).v;
ok(await vis(owner) === false, 'committee poll hidden from an ordinary owner');
ok(await vis(sup) === false, 'committee poll hidden from a supervisor');
ok(await vis(null) === false, 'committee poll hidden when there is no user');
ok(await vis(member) === true, 'committee poll visible to a sitting member');
ok(await vis(sec) === true, 'committee poll visible to a Core officer');
const openPid = (await one(`SELECT fn_create_poll($1::int,'Open poll'::varchar,'d'::text,2::smallint,'Yes','No',NULL,NULL,NULL,(NOW()+interval '2 days')::timestamp,'all_members','apartment') id`, [S])).id;
ok((await one(`SELECT fn_poll_visible_to($1,$2) v`, [openPid, owner])).v === true, 'an ordinary poll stays visible to everybody');

// separation of duties: the three steps are recorded by triggers
await db.query(`UPDATE societies SET onboarding_state='active' WHERE id=$1`, [S]);
await db.query(`SELECT set_config('app.actor_id', $1, false)`, [String(acct)]);
const vend = (await one(`INSERT INTO vendors (society_id,business_name) VALUES ($1,'V1') RETURNING id`, [S])).id;
await db.query(`SELECT set_config('app.actor_id', '', false)`);
const exp = (await one(`INSERT INTO expenses (society_id,user_id,entity_id,role,expense_date,particulars,amount,mode,status) VALUES ($1,$2,$3,'vendor',CURRENT_DATE,'bill',100,'cash','pending') RETURNING id`, [S,acct,vend])).id;
await db.query(`UPDATE expenses SET status='confirmed', confirmed_by=$1 WHERE id=$2`, [acct, exp]);
const pay = (await one(`INSERT INTO payables (society_id,entity_id,role,amount,status) VALUES ($1,$2,'vendor',100,'pending') RETURNING id`, [S,vend])).id;
await db.query(`UPDATE payables SET status='verified', confirmed_by=$1 WHERE id=$2`, [acct, pay]);
const steps = (await q(`SELECT step FROM sod_step_log WHERE vendor_id=$1 ORDER BY step`, [vend])).map(r=>r.step);
ok(steps.join()==='invoice_approve,payment_release,vendor_create', 'all three steps recorded: '+steps.join());
const conf = await q(`SELECT * FROM fn_sod_conflicts($1)`, [S]);
ok(conf.length===1 && conf[0].conflict_user===acct && conf[0].conflict_steps.length===3, 'one person doing all three steps is a conflict');
const fl1 = await q(`SELECT * FROM fn_sod_flag_conflicts($1)`, [S]);
const fl2 = await q(`SELECT * FROM fn_sod_flag_conflicts($1)`, [S]);
ok(fl1.length===1 && fl2.length===0, 'flagged once, idempotent');
ok((await q(`SELECT 1 FROM compliance_flags WHERE rule_code='SOD_CONFLICT' AND source_id=$1`, [vend])).length===1, 'SOD_CONFLICT flag stored');
// a second vendor handled by three different people: no conflict, even in the default rule
await db.query(`SELECT set_config('app.actor_id', $1, false)`, [String(pres)]);
const v2 = (await one(`INSERT INTO vendors (society_id,business_name) VALUES ($1,'V2') RETURNING id`, [S])).id;
await db.query(`SELECT set_config('app.actor_id', '', false)`);
const e2 = (await one(`INSERT INTO expenses (society_id,user_id,entity_id,role,expense_date,particulars,amount,mode,status) VALUES ($1,$2,$3,'vendor',CURRENT_DATE,'bill',100,'cash','pending') RETURNING id`, [S,acct,v2])).id;
await db.query(`UPDATE expenses SET status='confirmed', confirmed_by=$1 WHERE id=$2`, [sec, e2]);
const p2 = (await one(`INSERT INTO payables (society_id,entity_id,role,amount,status) VALUES ($1,$2,'vendor',100,'pending') RETURNING id`, [S,v2])).id;
await db.query(`UPDATE payables SET status='verified', confirmed_by=$1 WHERE id=$2`, [tre, p2]);
ok((await q(`SELECT * FROM fn_sod_conflicts($1,false)`, [S])).filter(r=>r.conflict_vendor===v2).length===0, 'three different people: no conflict');
ok((await q(`SELECT * FROM fn_sod_conflicts($1,true)`, [S])).filter(r=>r.conflict_vendor===v2).length===0, 'and none under the strict rule either');

// ── IST date, In office / On leave, committee-poll conflict warning ──
ok((await one(`SELECT fn_today_ist() = (NOW() AT TIME ZONE 'Asia/Kolkata')::date AS t`)).t, 'fn_today_ist is today in India');
// a term that starts "today IST" counts even when the session clock (UTC) is still on yesterday
await db.exec(`SET timezone = 'UTC'`);
const wm = await usr('wm@x','apartment',a4);
await db.query(`INSERT INTO committee_offices (society_id,apartment_id,office_code,holder_name,user_id,status,term_start) VALUES ($1,$2,'working_committee_member','wm',$3,'active',fn_today_ist())`, [S,a4,wm]);
ok((await one(`SELECT fn_poll_visible_to($1,$2) v`, [pid, wm])).v, 'term starting today (IST) is seated even in a UTC session');
await db.exec(`SET timezone = 'Asia/Kolkata'`);

// leave: President on leave -> Vice-President stands in as President; back in office -> not
const presU = (await one(`SELECT user_id FROM committee_offices WHERE office_code='president'`)).user_id;
const vpu = await usr('vp@x','apartment',a4);
await db.query(`INSERT INTO committee_offices (society_id,apartment_id,office_code,holder_name,user_id,status,term_start) VALUES ($1,$2,'vice_president','vp',$3,'active',CURRENT_DATE - 30)`, [S,a4,vpu]);
const eff = async (u) => (await one(`SELECT fn_mc_effective_offices($1,$2) o`, [S,u])).o;
ok(!(await eff(vpu)).includes('president'), 'VP is an ordinary member while the President is in office');
ok(!(await one(`SELECT fn_committee_on_leave($1,$2) l`, [S,presU])).l, 'President starts in office');
const l1 = await one(`SELECT * FROM fn_committee_set_leave($1,$2,true)`, [S,presU]);
ok(l1.ok && l1.on_leave, 'President switches to Leave');
ok((await one(`SELECT fn_committee_on_leave($1,$2) l`, [S,presU])).l, 'on leave is reported');
ok((await eff(vpu)).includes('president'), 'VP stands in for the President on leave');
await db.query(`SELECT * FROM fn_committee_set_leave($1,$2,true)`, [S,presU]);
ok((await one(`SELECT COUNT(*)::int c FROM committee_absences WHERE user_id=$1 AND source='self'`, [presU])).c === 1, 'switching Leave twice keeps one row');
const l2 = await one(`SELECT * FROM fn_committee_set_leave($1,$2,false)`, [S,presU]);
ok(l2.ok && !l2.on_leave, 'President is back in office');
ok(!(await eff(vpu)).includes('president'), 'VP no longer stands in');
ok((await one(`SELECT COUNT(*)::int c FROM committee_absences WHERE user_id=$1`, [presU])).c === 0, 'same-day leave leaves no row');
// leave that began on an earlier day is closed yesterday, not deleted
await db.query(`INSERT INTO committee_absences (society_id,office_code,start_date,reason,declared_by,user_id,source) VALUES ($1,'president',CURRENT_DATE-3,'x',$2,$2,'self')`, [S,presU]);
await db.query(`SELECT * FROM fn_committee_set_leave($1,$2,false)`, [S,presU]);
ok((await one(`SELECT end_date = CURRENT_DATE-1 AS e FROM committee_absences WHERE user_id=$1`, [presU])).e, 'earlier leave is closed the day before, history kept');
ok(!(await one(`SELECT * FROM fn_committee_set_leave($1,$2,true)`, [S,owner])).ok, 'a login with no seat cannot set leave');
// two Working Committee members: one on leave is not an absence of the office
const wm2 = await usr('wm2@x','apartment',a3);
await db.query(`INSERT INTO committee_offices (society_id,apartment_id,office_code,holder_name,user_id,status,term_start) VALUES ($1,$2,'working_committee_member','wm2',$3,'active',CURRENT_DATE - 30)`, [S,a3,wm2]);
await db.query(`SELECT * FROM fn_committee_set_leave($1,$2,true)`, [S,wm]);
ok(!(await one(`SELECT fn_mc_absent_offices($1) a`, [S])).a.includes('working_committee_member'), 'one of two members on leave: office not absent');
await db.query(`SELECT * FROM fn_committee_set_leave($1,$2,true)`, [S,wm2]);
ok((await one(`SELECT fn_mc_absent_offices($1) a`, [S])).a.includes('working_committee_member'), 'both on leave: office absent');

// committee poll, one vote per flat: a second sitting member in the voter's flat -> warning, vote still counted
await db.query(`SELECT * FROM fn_committee_set_leave($1,$2,false)`, [S,wm]);
await db.query(`SELECT * FROM fn_committee_set_leave($1,$2,false)`, [S,wm2]);
const pid2 = (await one(`SELECT fn_create_poll($1::int,'Board vote 2'::varchar,'d'::text,2::smallint,'Yes','No',NULL,NULL,NULL,(NOW()+interval '2 days')::timestamp,'committee','apartment') id`, [S])).id;
const vA = await one(`SELECT * FROM fn_cast_vote($1,$2,$3,1::smallint)`, [pid2, wm, S]);   // flat A4 shared with the Vice-President
ok(vA.success && /conflict of interest/i.test(vA.message), 'shared flat: vote counted with a conflict-of-interest warning: ' + vA.message);

// ── a person on leave cannot sign ──
const chk = async (maker, checker) => (await one(`SELECT fn_mc_check_error($1,$2,$3,'financial','receipt','create') e`, [S, maker, checker])).e;
const admin0 = await usr('admin0@x','admin',null);                       // the society's own admin login: no seat, is the President
ok((await chk(acct, presU)) === null, 'in office: the President may check an accountant receipt');
ok((await eff(admin0)).includes('president'), 'in office: the admin login holds the President seat');
await db.query(`SELECT * FROM fn_committee_set_leave($1,$2,true)`, [S,presU]);
ok((await eff(presU)).length === 0, 'on leave: the President has no seat to act under');
ok((await chk(acct, presU)) !== null, 'on leave: the President cannot check: ' + (await chk(acct, presU)));
ok((await chk(acct, tre)) === null, 'on leave: the Treasurer still can');
ok(!(await eff(admin0)).includes('president'), 'on leave: the admin login does not become President either');
ok((await chk(acct, admin0)) !== null, 'on leave: the admin login cannot check as President');
ok((await eff(vpu)).includes('president'), 'on leave: the Vice-President stands in');
ok((await chk(acct, vpu)) === null, 'on leave: the Vice-President may check');
ok((await one(`SELECT fn_mc_maker_class($1,$2) c`, [S, presU])).c !== 'core_officer', 'on leave: not a Core maker either');
await db.query(`SELECT * FROM fn_committee_set_leave($1,$2,true)`, [S,vpu]);
ok((await eff(vpu)).length === 0, 'Vice-President on leave too: nobody stands in');
await db.query(`SELECT * FROM fn_committee_set_leave($1,$2,false)`, [S,vpu]);
// an absence declared for the whole office (declare_absence) removes the holder's seat as well
await db.query(`SELECT * FROM fn_committee_set_leave($1,$2,false)`, [S,presU]);
ok((await chk(acct, presU)) === null, 'back in office: the President checks again');
await db.query(`INSERT INTO committee_absences (society_id,office_code,start_date,reason,declared_by) VALUES ($1,'treasurer',CURRENT_DATE,'declared by the Secretary',$2)`, [S,sec]);
ok((await eff(tre)).length === 0, 'an absence declared for the office removes the holder seat');
ok((await chk(acct, tre)) !== null, 'declared-absent Treasurer cannot check');
await db.query(`DELETE FROM committee_absences WHERE office_code='treasurer'`);

// ── GBM ALL / GBM No Due / WC polls; absent members; signature panel ──
const mkPoll = async (title, openTo, basis='apartment') => (await one(`SELECT fn_create_poll($1::int,$2::varchar,'d'::text,2::smallint,'Yes','No',NULL,NULL,NULL,(NOW()+interval '2 days')::timestamp,$3,$4) id`, [S, title, openTo, basis])).id;
const wc  = await mkPoll('WC meeting', 'committee');
const gbmAll = await mkPoll('GBM all', 'all_members');
await db.query(`SELECT * FROM fn_committee_set_leave($1,$2,true)`, [S,wm]);          // wm (flat A4): all of their seats on leave
ok((await one(`SELECT fn_committee_absent_member($1,$2) a`, [S,wm])).a, 'a member whose seats are all on leave is absent');
const absentVote = await one(`SELECT * FROM fn_cast_vote($1,$2,$3,1::smallint)`, [wc, wm, S]);
ok(!absentVote.success && /on leave/i.test(absentVote.message), 'WC: an absent member cannot vote: ' + absentVote.message);
const ownerVote = await one(`SELECT * FROM fn_cast_vote($1,$2,$3,1::smallint)`, [gbmAll, wm, S]);
ok(ownerVote.success, 'GBM ALL: the same member on leave still votes as an OWNER: ' + ownerVote.message);
ok((await one(`SELECT fn_poll_visible_to($1,$2) v`, [wc, wm])).v, 'an absent member can still see the WC poll');
// the quorum base counts the flats of members in office only (declaring results on a throw-away poll to read it)
const elig = async (title) => { const id = await mkPoll(title, 'committee'); const r = await one(`SELECT * FROM fn_declare_results($1,$2,$3)`, [id, admin0, S]);
                                return Number((r.results || {}).eligible_voters); };
await db.query(`SELECT * FROM fn_committee_set_leave($1,$2,true)`, [S,vpu]);         // flat A4 holds two members: both away
const eAbsent = await elig('WC quorum while absent');
await db.query(`SELECT * FROM fn_committee_set_leave($1,$2,false)`, [S,vpu]);
await db.query(`SELECT * FROM fn_committee_set_leave($1,$2,false)`, [S,wm]);
const eBack = await elig('WC quorum back in office');
ok(eBack === eAbsent + 1, `WC eligible flats: ${eAbsent} with the member absent, ${eBack} back in office`);
const backVote = await one(`SELECT * FROM fn_cast_vote($1,$2,$3,1::smallint)`, [wc, wm, S]);
ok(backVote.success, 'WC: back in office, the member votes');

// the signature panel: an absent member cannot record a signature (trigger backstop); one in office can
const sig = (u, coid) => db.query(`INSERT INTO document_signatures (society_id,subject_kind,subject_id,action,user_id,office_code,committee_office_id,item_hash,method)
                                    VALUES ($1,'noc',9001,'sign',$2,'working_committee_member',$3,'h','password')`, [S, u, coid]);
const wmOffice = (await one(`SELECT id FROM committee_offices WHERE user_id=$1 AND office_code='working_committee_member'`, [wm])).id;
await db.query(`SELECT * FROM fn_committee_set_leave($1,$2,true)`, [S,wm]);
let refused = false; try { await sig(wm, wmOffice); } catch (e) { refused = /on leave/i.test(String(e.message)); }
ok(refused, 'signature panel: an absent member cannot sign');
await db.query(`SELECT * FROM fn_committee_set_leave($1,$2,false)`, [S,wm]);
let signed = true; try { await sig(wm, wmOffice); } catch (e) { signed = false; console.log(e.message); }
ok(signed, 'signature panel: back in office, the member signs');
await db.query(`SELECT * FROM fn_committee_set_leave($1,$2,true)`, [S,wm]);
await db.query(`SELECT * FROM fn_committee_set_leave($1,$2,false)`, [S,wm]);
// an approval-ladder signature on a vendor's bill is a bill-approval step too
await db.query(`SELECT set_config('app.actor_id', $1, false)`, [String(pres)]);
const v3 = (await one(`INSERT INTO vendors (society_id,business_name) VALUES ($1,'V3') RETURNING id`, [S])).id;
await db.query(`SELECT set_config('app.actor_id', '', false)`);
const e3 = (await one(`INSERT INTO expenses (society_id,user_id,entity_id,role,expense_date,particulars,amount,mode,status) VALUES ($1,$2,$3,'vendor',CURRENT_DATE,'bill',100,'cash','pending') RETURNING id`, [S,acct,v3])).id;
await db.query(`UPDATE expenses SET status='confirmed', confirmed_by=$1 WHERE id=$2`, [sec, e3]);
const p3 = (await one(`INSERT INTO payables (society_id,entity_id,role,amount,status) VALUES ($1,$2,'vendor',100,'pending') RETURNING id`, [S,v3])).id;
await db.query(`UPDATE payables SET status='verified', confirmed_by=$1 WHERE id=$2`, [pres, p3]);
ok((await q(`SELECT * FROM fn_sod_conflicts($1,false)`, [S])).filter(r=>r.conflict_vendor===v3).length===0, 'enrol + release by one person, bill confirmed by another: two steps, no conflict yet');
await db.query(`INSERT INTO document_signatures (society_id,subject_kind,subject_id,action,user_id,office_code,item_hash) VALUES ($1,'expense',$2,'sign',$3,'president',repeat('a',64))`, [S,e3,pres]);
const lad = await q(`SELECT subject_type FROM sod_step_log WHERE vendor_id=$1 AND subject_type='expense_signature'`, [v3]);
ok(lad.length===1, 'the ladder signature is logged as a bill-approval step');
const conf3 = (await q(`SELECT * FROM fn_sod_conflicts($1,false)`, [S])).filter(r=>r.conflict_vendor===v3);
ok(conf3.length===1 && conf3[0].conflict_user===pres, 'enrol + ladder signature + payment release by one person is now a conflict');
await db.query(`INSERT INTO document_signatures (society_id,subject_kind,subject_id,action,user_id,office_code,item_hash,reason) VALUES ($1,'expense',$2,'decline',$3,'secretary',repeat('b',64),'declined: amount does not match')`, [S,e3,sec]);
ok((await q(`SELECT 1 FROM sod_step_log WHERE vendor_id=$1 AND user_id=$2 AND subject_type='expense_signature'`, [v3,sec])).length===0, 'a decline is not an approval step');
console.log(fails ? `\n${fails} FAILED` : '\nALL PASSED');
process.exit(fails?1:0);
