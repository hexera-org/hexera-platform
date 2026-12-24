// Responsibility: Render everything inside the stage - the conversation, the brief, the timeline, the result.
// Owns: the lane registry, the shared mutable DOM state every event card attaches to.
// Boundaries: it renders; it does not fetch, open a socket, read an event's meaning, or open the viewer.

/* THE STAGE: everything that renders inside #stage - the conversation, the structured brief,
 * the process timeline and its event cards, and the final result.
 *
 * One module because it is one surface with one reason to change ("what the timeline shows"),
 * and because the lane registry is shared mutable DOM state that would have to be passed
 * around if the cards were split into separate files for their own sake.
 *
 * It renders. It does not fetch, does not open sockets, and does not decide what an event
 * means - `core/events.js` does that and calls in. When the run finishes it ANNOUNCES the
 * result through `onResult`; it does not open the viewer itself, which is what removed the old
 * stage <-> viewer cycle.
 */
import { esc, fmtDur, mdBlock, mdChat, plainName } from "../core/format.js";
import { typeOut } from "./reveal.js";
import * as chips from "../shell/chips.js";
import * as wsReg from "../workspace/registry.js";
import { prettyText } from "../core/engineering_text.js";
import { attemptsLabel, reasoningHeader } from "../core/events.js";
// the run box's four rows and which backend stage feeds which: the one table, for every route
import { CHECKS, DESIGNS_IN, REPAIRS, ROWS, ROW_KEYS, STAGE_ROW, engineWords, rowDef, rowFor, startsBuild } from "../core/run_rows.js";
import { displayText } from "./geometry_form.js";
// the run box's live line: what the running row is doing now, in plain words
import { createRunProgress } from "./run_progress.js";
// THE ONE FORMAT: the five build steps, the one caption under the one bar, each section's fixed facts
import { BUILD_KEYS, RUNNING, caption, designFacts, elapsedWords, engineFacts, engineLabel, stepOf,
  stepTitle, tryHeading, verdictWords, cadWords, notReviewed } from "../core/run_format.js";
// the repair lane's words: every line it shows is built there, from the typed event
import { foundWords, headlineOf, meshersLine, progressLine, statusOf } from "../core/repair_words.js";
// the lane's last line for a repair parked for a person: the API's own words (pipeline/repair_attempt._WAITING_LINE)
const WAITING_LINE="Some fixes change your part more than is applied without your approval: they are waiting for your review";
import { barWidth } from "./check_progress.js";
// the closing message of a finished run, as a summary rather than a wall of lines
import { asksWords, offWords, outcomeHtml } from "./outcome.js";
// the "Reviewing the mesh" row's words in view, as one story with the run's verdict
import { NUMBERS_ONLY, pictureSrc, reviewEnd, reviewHtml } from "./review_row.js";
// the empty stage seats the upload button in its drop zone, and hands it back when it fills
// the plan card's mesh rows in plain words, and the checks a user can act on
import { cardChecks, planRows } from "./plan_card.js";
import { STOPPED_HTML, markHtml } from "./thinking.js";
// the button beside the line that a mesh of the run is ready
import { useMesh } from "./use_mesh.js";
const Run = createRunProgress();
/* the progress box's header while a change to a delivered mesh is applied (Stage.changeRun) */
export const CHANGE_TITLE = "Applying your change";

/* The lightbox is its own DOM region (#lb) but too small to be its own module. */
export function openLightbox(src, look = false) {
  const im = document.getElementById("lb-img");
  im.src = src;
  im.classList.toggle("e-look", !!look);   // a see-through user's copy: the viewport's gradient behind it
  document.getElementById("lb").classList.add("open");
}
export function closeLightbox() {
  document.getElementById("lb").classList.remove("open");
}

/* Installed by the entrypoint. The stage tells the application a run finished and hands over
   the data; the application decides whether that means opening a viewer. */
let onResult = () => {};
export function setResultHandler(fn) { onResult = fn || (() => {}); }

/* Installed by the entrypoint. The card's Cancel control only says the user asked to stop the
   run; asking them to confirm and calling the API belong to the application, not the renderer. */
let onCancel = () => {};
export function setCancelHandler(fn) { onCancel = fn || (() => {}); }
/* ...and the same for a ready mesh of the run the page is attached to: () -> {list, take} for that run (use_mesh.js), null
   where there is none. */
let readyMeshes = () => null;
export function setReadyHandler(fn) { readyMeshes = fn || (() => null); }
/* NOTE-42: THE PLAN CARD'S NUMBERS FOLLOW WHAT WAS TYPED. The card was drawn with the reply, before the typed sizes
   were costed (the cost lands with the checklist's poll), and never drawn again: it showed "Base size 11.5 mm: our
   default ... about 360k" while the run built 103k at the 5 mm typed (K01, 11 Dec). Told each time the cost lands or
   changes, whoever draws the plan draws it again from the server. */
let onPlanCost = () => {};
export function setPlanCostHandler(fn) { onPlanCost = fn || (() => {}); }
const costKey = (m) => (m && m.cost && m.cost.after ? JSON.stringify(m.cost.after) : "");

/* What each lane mark means, in words: the dot's title and its name for a screen reader. The
   marks themselves are drawn by css/theme.css; `Stage.markOf` decides which one a lane earns. */
const MARKS = {
  done: "finished", bad: "did not pass", back: "sent back for a rebuild",
  warn: "finished with a warning", nomesh: "no mesh was built here", ended: "stopped",
  skip: "nothing to do here",
};

/* THE RUN HEADER'S MARK ONCE IT ENDED, by how it ended (the header's `r-` class): drawn in the ring's place */
const TICK = '<path class="end-glyph" d="M7.5 12.4l3 3 6-6.6"/>';
const END_GLYPH = {
  pass: TICK,
  "repair-warn": '<path class="end-glyph" d="M12 7.2v6"/><path class="end-glyph" d="M12 16.6v.2"/>',
  fail: '<path class="end-glyph" d="M8.6 8.6l6.8 6.8M15.4 8.6l-6.8 6.8"/>',
  cancelled: '<path class="end-glyph" d="M8 12h8"/>', "repair-info": TICK,
};

/** A tool call in words: the backend's public label, else its name with the underscores gone
 *  ("zoom_to_region" -> "Zoom to region"). */
export function toolWords(ev){
  const s=String((ev&&(ev.public_label||ev.tool_name))||'').replace(/[_-]+/g,' ').trim();
  return s?s.charAt(0).toUpperCase()+s.slice(1):'';}
/** True for text that is a JSON object or list, whole or in part - never shown as reasoning. */
export function looksLikeJson(text){
  const t=String(text||'').trim();
  return /^[\[{]/.test(t)||(t.match(/"[^"\n]{1,60}"\s*:/g)||[]).length>=2;}
/** Reasoning as a person reads it: no JSON drafts, no markdown stars. '' when nothing is left. */
export function plainReasoning(text){
  if(!text||looksLikeJson(text))return '';
  return String(text).replace(/\*\*([^*]+)\*\*/g,'$1').trim();}

/** WHAT A MESSAGE OR A NOTE CARRIES, as the user sees it: a small thumbnail per picture and a chip per file, each
 *  opening the stored file (shell/attach.js fills the thumbnail and opens it), then a chip per face picked. `sid` is
 *  the conversation the files belong to (a run's page shows its own session's). '' with none. */
export function attHtml(rows,faces,sid){
  const sidA=sid?` data-sid="${esc(sid)}"`:'';
  const a=(rows||[]).filter(r=>r&&r.id).map(r=>r.kind==='image'
    ?`<a class="att att-img" href="#" data-att="${esc(r.id)}"${sidA} title="${esc(r.name||'')}"><img alt="${esc(r.name||'picture')}"></a>`
    :`<a class="box-chip att att-file" href="#" data-att="${esc(r.id)}"${sidA}><span class="box-chip-label">${esc(r.name||'file')}</span></a>`);
  const f=(faces||[]).filter(x=>x&&(x.label||x.id)).map(x=>`<span class="box-chip box-chip-face att-face" title="${esc(x.label||x.id)}"><span class="box-chip-label">${esc(x.label||x.id)}</span></span>`);
  return a.length+f.length?`<div class="att-list">${a.join('')}${f.join('')}</div>`:'';}

/* cards drawn live from their push this page, by kind|ref|round: the reply that lists them does not draw them twice */
const _livePushed=new Set();
const cardKey=(c)=>`${c&&c.kind}|${c&&c.ref}|${c&&c.round!=null?c.round:''}`;
/** The run box's header line when its step log could not be read back (stepsMissing). */
export const STEPS_MISSING = 'steps incomplete: reload the page to see them all';

export const Stage = {
  // The conversation, empty: before there is a part the work area beside it holds the place to drop one
  // (viewer/start_view.js), and the examples of what to say stand here until the first line does.
  mount(){document.getElementById('stage').innerHTML='<div class="scroll"><div class="chat-col" id="cc"></div></div>';
    this._followScroll();
    clearInterval(this._tick);this.proc=null;this._briefEl=null;this._briefSig='';
    this._notesLive(false);
    this._reset();},
  /* A RUN STARTS IN THE CONVERSATION. Nothing said so far is cleared: the last run's box (if any) stays where it
     is, finished, and gives up the live ids; the plan card stays as approved, without the notes box the run can
     no longer take. The next box is drawn at the end of the conversation (ensureProc), under the message that
     started the run - live and on a reload alike (core/conversation.js). */
  newRun(){
    clearInterval(this._tick);
    const p=this.proc;
    if(p){p.querySelectorAll('[id]').forEach(e=>e.removeAttribute('id'));
      const cb=p.querySelector('.proc-cancel');if(cb){cb.hidden=true;cb.onclick=null;}}
    // the notes' hidden reading belongs to the plan step: the run's own account says what was applied
    this._notesLive(false);
    this.proc=null;this._briefEl=null;this._briefSig='';
    this._reset();},
  // what belongs to one run, cleared for the next
  _reset(){
    this._dropTake();this._live=false;
    this.nodes={};this.rows=null;this.proc=null;this.tl=null;
    // the run started (or a new conversation): the card's model gives its GL context back
    clearTimeout(this._pmTimer);if(this._pmDrop)this._pmDrop();this._pm=null;
    if(this._pmWaiting&&this._pmWaiting.remove)this._pmWaiting.remove();this._pmWaiting=null;this._pmHoverPart=null;this._pm3dFailed=false;
    this._resetSteps();Run.reset();
    // the run's end, its stopped clock, the last event's time and a repair-only run's shape are the run's own
    this._ended=false;this.finished=false;this._evt=0;this._t1=0;this._shownMax=0;this._lastEvt=0;this.t0=0;this._repairOnly=false;
    // a change to a delivered mesh names its box so (changeRun)
    this._changeRun=false;
    // the run's step log could not be read back (stepsMissing): said in its box's header, never as a chat bubble
    this._stepsMissing=false;},
  // A RUN'S STEPS START CLEAN. The attempt the last run ended on, the attempts that built and a mesh bar a run left open
  // when it ended mid-mesh all belonged to that run: kept, the next run's "Attempt 1" header went missing and its mesh
  // bar never appeared (the old, detached one still counted as open). The build's attempts (each with its steps), a switch
  // of engine waiting for its attempt and the repair lane go the same way.
  _resetSteps(){
    this._activeKey=null;this._building=false;this._ev=null;this._unit='';this._engineAsked=false;this._builderOn=false;
    this._att=null;this._attSep=null;this._built=new Set();this._seq=0;this.meshBar=null;
    this._tries=[];this._triesOf=0;this._switchWhy='';this._noun='';this._rr=null;this._movedAt=0;this._movedWhy='';},
  col(){return document.getElementById('cc');},
  /* THE CONVERSATION FOLLOWS THE NEWEST LINE ONLY WHILE THE READER IS AT IT. Scrolled up to read, it stays where
     they put it however the run updates; back at the bottom, it follows again. `force` is for what the user just
     did or must see: their own message, a run's box appearing. */
  scrollBottom(force){const s=document.querySelector('#stage .scroll');if(!s)return;
    if(!force&&this._follow===false)return;
    s.scrollTop=s.scrollHeight;this._follow=true;this._ownTop=s.scrollTop;},
  // a scroll the page made itself is not the reader's: only theirs decides whether it follows
  _followScroll(){const s=document.querySelector('#stage .scroll');this._follow=true;this._ownTop=null;if(!s)return;
    s.addEventListener('scroll',()=>{if(s.scrollTop===this._ownTop)return;this._ownTop=null;
      this._follow=s.scrollHeight-s.scrollTop-s.clientHeight<48;},{passive:true});},
  // the examples of what to say (workspace/frame/empty_state.js) go with the first line
  clearEmpty(){document.getElementById('ws-empty')?.remove();},
  // There is ONE assistant identity in this product and it is Hexera - the same
  // one that took the request also delivers the result, so the default names it
  // rather than leaving a generic "Assistant" to sign off the run. `who` only
  // overrides that when some other party is speaking.
  // Assistant text is shown as an engineer prints it (prettyText): y⁺ = 30–300 rather than the
  // \(y^+=30\text{–}300\) an older stored reply may carry, and 40 m/s never split across a line.
  // The user's own words are shown exactly as they typed them.
  // `extra`: what a user's message carried ({attachments, faces, sid}) - drawn above their words, or alone
  // A message that reads as nothing (the part check's confirmation, said by no one: DESIGN "Chat content") is not drawn:
  // null. A stopped reply keeps what was written and a small "Stopped" mark (msg.stopped).
  chat(role,text,who,extra){const msg=extra&&extra.msg;
    const shown=role==='user'?'':displayText(text,msg&&msg.check_mark);
    if(role!=='user'&&!shown.trim()&&String(text||'').trim())return null;
    this.clearEmpty();const g=document.createElement('div');g.className='im '+(role==='user'?'user':'assistant');
    if(role==='user'){const att=extra?attHtml(extra.attachments,extra.faces,extra.sid):'';
      g.innerHTML=`<div class="who">${esc(who||'You')}</div>${att}${String(text||'').trim()||!att?`<div class="bub">${mdBlock(text)}</div>`:''}`;}
    // A REPLY AS FORMATTED TEXT (core/format.mdChat): paragraphs, lists, bold and tables, never raw HTML
    else g.innerHTML=`<div class="who">${esc(who||'Hexera')}</div><div class="txt md">${mdChat(prettyText(shown))}</div>${msg&&msg.stopped?STOPPED_HTML:''}`;
    // (`extra.at`: the place this reply takes - its turn's, under the message it answers)
    if(extra&&extra.at&&extra.at.isConnected)extra.at.replaceWith(g);else this.col().appendChild(g);
    this.scrollBottom(role==='user');
    // a reply that just arrived, whole and checked, is typed out quickly (render/reveal.js); a reopened one shows whole
    if(role!=='user'&&extra&&extra.typed)typeOut(g.querySelector('.txt'));
    // THE WORKSPACE'S SHARE OF AN OPUS MESSAGE (contract 8.8): the packages hear it (steps), its cards are drawn under
    // it in their order, and a question it answered is said as answered - live and on a reload alike
    if(role!=='user')this._wsMessage((extra&&extra.msg)||{role:'assistant',content:String(text??'')},g);
    return g;},
  _wsMessage(msg,g){
    wsReg.emitHistoryMessage(msg,g);
    let at=g;
    // a card already drawn live from its push (the same kind, ref and round) is not drawn again with the reply
    for(const card of (Array.isArray(msg.cards)?msg.cards:[])){const k=cardKey(card);
      if(_livePushed.has(k)){_livePushed.delete(k);continue;}
      // a replaced card redraws the earlier one in its place (the one-card rule): the reply's own place is not used
      const was=wsReg.replacedCardEl(card,this.col());
      const c=this._cardEl(card);if(was){was.replaceWith(c);continue;}at.after(c);at=c;}
    if(msg.answered&&typeof msg.answered==='object')wsReg.emitChoice({question:msg.answered.question||'',
      choices:Array.isArray(msg.answered.choices)?msg.answered.choices:[],answer:msg.answered.answer??null},g);},
  /* A WORKSPACE CARD in the chat (contract 8.7 `card`): drawn by the package that registered its kind
     (workspace/registry.registerCard); a pushed one goes where the conversation is now and stays there */
  _cardEl(card){const c=document.createElement('div');c.className='im assistant im-card';
    c.dataset.cardKind=String(card&&card.kind||'');if(card&&card.ref!=null)c.dataset.cardRef=String(card.ref);
    if(card&&card.round!=null)c.dataset.cardRound=String(card.round);
    wsReg.drawCard(c,card);return c;},
  card(card){if(!card)return null;this.clearEmpty();_livePushed.add(cardKey(card));
    // THE ONE-CARD RULE: a card pushed again as "replaced" redraws the earlier one where it is, never a copy at the end
    const was=wsReg.replacedCardEl(card,this.col());const c=this._cardEl(card);
    if(was){was.replaceWith(c);return c;}
    this.col().appendChild(c);this.scrollBottom();return c;},
  // A REPLY ON ITS WAY: its place in the conversation, with the one still mark (render/thinking.js); the composer
  // turns it into Opus's turn (createTurn) or removes it when the reply comes
  pending(){this.clearEmpty();const g=document.createElement('div');g.className='im assistant im-pending';
    g.innerHTML=markHtml();
    this.col().appendChild(g);this.scrollBottom(true);return g;},
  // THE CLOSING ACCOUNT of a finished run, in the same voice as every other turn (render/outcome.js)
  outcome(text,opts){this.clearEmpty();const g=document.createElement('div');g.className='im assistant';
    g.innerHTML=`<div class="who">Hexera</div><div class="txt">${outcomeHtml(displayText(text),opts)}</div>`;
    this.col().appendChild(g);this.scrollBottom();},
  // THE FINALIZED BRIEF, as the application settled it - not the model's prose
  // re-read here. Rendered once and then updated in place, because a later turn
  // re-sends the same brief and a conversation should not accumulate copies of it.
  brief(b,addNote,parts){
    if(!b)return;
    const sig=JSON.stringify(b);
    if(this._briefSig===sig)return;
    this._briefSig=sig;
    // THE AI MESH ENGINEER'S SESSION (an FEA solid, addendum 1 section 2): no old "Mesh plan" card - no engine, input or
    // check rows the engineer did not decide (live run 1, 15 Dec: "Engine: tetrahedral or shell mesh", and on a reload
    // the card sat under the latest result). Its plan is its own chat message, and the one live card above the chat box
    // (workspace/chat/live_card.js) once it waits for the user.
    if(b.mesh_plan&&b.mesh_plan.engineer){
      if(this._briefEl){this._briefEl.remove();this._briefEl=null;}
      this._notesLive(false);
      this.scrollBottom();
      return;}
    // A WHOLE THERMAL MODEL reads as an engineer's job sheet: the job in one paragraph from the
    // file's own numbers, then only what the sheet does not already say
    const thermal=b.check_mode==='thermal'&&b.job_sheet;
    const ROWS=thermal?[['engine','Engine'],['mesh_fidelity','Detail level'],['label','Case']]
      :[['purpose','Purpose'],['engine','Engine'],['mesh_as','Mesh as'],['input_kind','Input'],
        ['dimensionality','Dimensions'],['mesh_fidelity','Detail level'],
        ['label','Case']];
    // Prefer the server's display label. A field may be label-ONLY: the fidelity tier always
    // applies, even when the user stated no preference and there is no raw value.
    // AN FEA PART has no detail level to show: its mesh is the rules-based recommended one
    const fea=b.purpose==='structural';
    let rows=ROWS.filter(([k])=>(b[k]||b[k+'_label'])&&!(fea&&k==='mesh_fidelity')).map(([k,l])=>
      `<div class="rc-row"><div class="rc-k">${esc(l)}</div><div class="rc-v">${esc(k==='label'?plainName(b[k+'_label']||b[k],{strip:true}):(b[k+'_label']||b[k]))}</div></div>`).join('');
    // THE MESH ITSELF, in plain words (live walk 3 Dec: the FEA card said only "element order: 2" and the size and
    // count came after Proceed): the elements, the base and finest sizes and the planned count, from the plan the
    // server sends with the card (`b.mesh_plan`) - each row only when it is there, and redrawn when an ask changes it
    const mp=planRows(b);
    rows+=mp.map(([k,v])=>`<div class="rc-row"><div class="rc-k">${esc(k)}</div><div class="rc-v">${esc(v)}</div></div>`).join('');
    // the server's words when it has them (a shell run: the plates are linear, the order is the solid's beside them);
    // an element order already said as the elements is not said again
    const params=Object.entries(b.engine_params||{}).filter(([k])=>!(k==='element_order'&&mp.some(([l])=>l==='Elements')));
    if(params.length)
      rows+=`<div class="rc-row"><div class="rc-k">Engine settings</div>`
           +`<div class="rc-v">${esc(b.engine_params_label||params.map(([k,v])=>
             `${String(k).replace(/_/g,' ')}: ${typeof v==='object'?JSON.stringify(v):v}`).join(', '))}</div></div>`;
    // THE BOUNDARIES IN ONE ROW, in plain words: a patch named after its role is said once ("wall", not
    // "wall wall"), any other with its role beside it ("ground (wall)") - the Windsor run read "farfield farfield"
    const ROLE_WORDS={farfield:'far field',wall:'wall',inlet:'inlet',outlet:'outlet',symmetry:'symmetry plane'};
    const bnd=(b.boundary_assignments||[]).map(p=>{
      const role=String(p.role||''),name=String(p.name||''),said=ROLE_WORDS[role]||role.replace(/_/g,' ');
      return name.toLowerCase().replace(/[_\s-]/g,'')===role.toLowerCase().replace(/[_\s-]/g,'')||!role?(said||name):`${name} (${said})`;});
    if(bnd.length)rows+=`<div class="rc-row"><div class="rc-k">Boundaries</div><div class="rc-v">${esc(bnd.join(', '))}</div></div>`;
    // WHAT THE CHECK TOLD THE USER (CHECK-1, CHECK-3), one plain line each: a doubt about the part never vanishes
    // between the check and the run
    (b.check_said||[]).forEach(t=>{rows+=`<div class="rc-row"><div class="rc-k">From the check</div><div class="rc-v">${esc(t)}</div></div>`;});
    // why the boundaries have these roles, when the uploaded file declares them
    if(b.boundaries_reason)
      rows+=`<div class="rc-row"><div class="rc-k">Why</div>`
           +`<div class="rc-v">${esc(b.boundaries_reason.charAt(0).toUpperCase()+b.boundaries_reason.slice(1))}</div></div>`;
    // THE CHECKS A USER CAN ACT ON: the plumbing's own (requirements captured, dimensionality supported, names
    // unique, submission authorized) is not a line of their plan unless it failed (A2 / R-17)
    const ck=cardChecks(b).map(c=>{
      const good=c.status==='pass',unknown=c.status==='unknown';
      return `<div class="rc-ck${good?'':(unknown?' unk':' bad')}">`
        +`<span class="ic">${good?'✓':(unknown?'?':'✕')}</span>`
        +`<span>${esc(c.label)}${c.detail?` <span class="rc-d">${esc(c.detail)}</span>`:''}</span></div>`;}).join('');
    // THE PLAN STEP IS A CONVERSATION (NOTE-18): requirements are typed in the chat box, each answered there, and
    // the user's own words are already in the conversation, so they are not listed again here; the parts they mean
    // are coloured on the model (`_partMatches`)
    const live=!!(b.proceed_ask||(b.user_notes||[]).length);
    // "REPAIR CAD ONLY" IS A REPAIR PLAN, NOT A MESH PLAN (CRS v5 beta, Decision 1): what we check, what we may change,
    // when a change waits for you and what you get - no engine, detail level or boundary rows, none of which it uses
    const repairOnly=b.repair_goal==='standalone'&&Array.isArray(b.repair_plan)&&b.repair_plan.length>0;
    if(repairOnly)rows=b.repair_plan.filter(r=>r&&r.label&&r.text).map(r=>
      `<div class="rc-row"><div class="rc-k">${esc(r.label)}</div><div class="rc-v">${esc(r.text)}</div></div>`).join('');
    const html=repairOnly?`<div class="who">Hexera · your request, as understood</div>
      <div class="req-card ok rc-repair"><div class="rc-h">Repair plan</div>${rows}</div>`
      :`<div class="who">Hexera · your request, as understood</div>
      <div class="req-card${(b.checks||[]).every(c=>c.status==='pass')?' ok':''}">
        ${thermal?`<div class="rc-h">Job sheet</div><p class="rc-sheet">${esc(b.job_sheet)}</p>`
          :'<div class="rc-h">Mesh plan</div>'}${rows}
        ${ck?`<div class="rc-h rc-h2">Checked</div>${ck}`:''}
      </div>`;
    if(this._briefEl){this._briefEl.innerHTML=html;}
    else{this.clearEmpty();
      const g=document.createElement('div');g.className='im assistant';g.innerHTML=html;
      // ONE CARD, WHERE IT WAS: live it follows the plan line; a reload draws the conversation first, so the card
      // goes back under that line, not under the last reply - and so does a run's approved card (`plan_line`)
      const ask=b.proceed_ask||b.plan_line;
      const line=ask&&[...this.col().querySelectorAll(':scope > .im.assistant .txt')].reverse()
        .find(t=>t.textContent.trim()===String(ask).trim());
      const at=line&&line.closest('.im');
      if(at)at.after(g);else this.col().appendChild(g);
      this._briefEl=g;}
    this._notesLive(live);
    this._partMatches(b.part_matches,parts);
    this.scrollBottom();},

  /* A RUN'S APPROVED PLAN CARD, on a reopened run (the history serves it naming its run): drawn under its plan line, as
     it stood when Proceed was pressed - no plan bar, no Proceed. A card for another run of the conversation is not drawn
     (the history keeps the last run's only). */
  approvedCard(b,runId){
    // (never the old card on the AI mesh engineer's session: its plan is its own chat message - live run 2, 15 Dec)
    if(!b||(b.mesh_plan&&b.mesh_plan.engineer)||!b.plan_line||(b.job_id&&runId&&String(b.job_id)!==String(runId)))return;
    this._briefEl=null;this._briefSig='';
    const{proceed_ask:_a,...card}=b;
    this.brief(card,null,null);
    this._briefEl=null;this._briefSig='';},

  /* THE NOTES' READING WHILE A PLAN STANDS (a kept route's: the server serves no reading on Opus's part): never drawn
     as a list (Areen, 14 Dec: "it still feels like a checklist ... if the person wants to see what the AI has in mind
     can't they just ask?"), but its poll brings the chat's replies, and the parts each note means are coloured on the
     intake's one viewer. What waits for the user is the one live card (workspace/chat/live_card.js). */
  _notesLive(live){this._pmLive=!!live;},

  /* A REPLY THAT COMES LATER (NOTE-19): the send answered before the reading landed; "Reading…" stays where the
     reply will be, and the card's poll of the reading brings the reply, which takes its place */
  replyLater(el){
    if(this._pmWaiting&&this._pmWaiting!==el&&this._pmWaiting.remove)this._pmWaiting.remove();
    this._pmWaiting=el||null;
    if(this._pmPoll)this._pmPoll();},
  _pmSay(text){
    const w=this._pmWaiting;this._pmWaiting=null;
    if(!text){if(w&&w.remove)w.remove();return;}
    const g=this.chat('assistant',text);
    if(w&&w.parentNode){w.parentNode.insertBefore(g,w);w.remove();}},

  /* THE PARTS YOUR NOTES MEAN, while the plan stands: each size request's parts in its colour on the intake's one
     viewer beside the conversation (`parts.host()`), with their numbers; the part under the cursor lights its
     request's parts and fades the rest. Information only (wave 5, console D9): no list to open, and a click on the
     model never picks a part for a request (a click there is a face pick, viewer/face_pick.js). Nothing at all when
     the notes name no part, or without WebGL.
     `parts`: {get(), model(), mount(host, model, opts), host(), drop(host), faces(ids)}. */
  _partMatches(m,parts){
    clearTimeout(this._pmTimer);
    if(!this._pmLive)return;
    this._pm=m||null;this._pmParts=parts||null;
    // the faces the requirements hold, once the reading is done: a sent face's mark on the model goes with its row
    const marks=()=>{const m=this._pm,p=this._pmParts;
      if(m&&m.status==='done'&&p&&p.faces)p.faces([...(m.rows||[]),...(m.unsure||[])].flatMap(r=>(r.faces||[]).map(f=>f.id)));};
    const draw=()=>{this._pmShow();this._pmPaint();marks();};
    draw();
    // WHILE THE NOTES ARE READ the poll follows the reading; a reply still owed to the user's last requirement
    // (NOTE-19) comes with the poll once the reading lands, and takes the place of "Reading…". NOTE-26: while what
    // the requirements cost is still being worked out (`cost_pending`) the poll goes on, and the count line comes
    // with it as its own message under the reply
    this._pmPoll=()=>{
      clearTimeout(this._pmTimer);
      if(!parts)return;
      const t0=Date.now();
      let tries=0;
      const poll=async()=>{
        let got=null;try{got=await parts.get();}catch{/* try again */}
        const costBefore=costKey(this._pm);
        if(got)this._pm=got.status==='none'?null:got;
        // NOTE-42: the cost of what was typed landed (or changed): the plan card is drawn again with its numbers
        if(got&&!(this._pm&&this._pm.cost_pending)&&costKey(this._pm)!==costBefore){try{onPlanCost();}catch{/* the card stands */}}
        if(got&&got.reply)this._pmSay(got.reply);
        if(got&&got.count_line)this.chat('assistant',got.count_line);
        draw();
        const busy=this._pm&&(this._pm.status==='reading'||this._pm.status==='waiting'||!!this._pm.cost_pending);
        // the reading landed but its reply is not in yet: asked a few more times, then "Reading…" goes
        const owed=!busy&&got&&this._pmWaiting&&++tries<4;
        if((busy||!got||owed)&&Date.now()-t0<8*60e3){this._pmTimer=setTimeout(poll,busy?3000:1500);return;}
        if(this._pmWaiting)this._pmSay('');};
      this._pmTimer=setTimeout(poll,2500);};
    if(((m&&(m.status==='reading'||m.status==='waiting'||m.cost_pending))||this._pmWaiting)&&parts)this._pmPoll();},

  // the requests' colours: muted, distinct, the same order every time
  _PM_COL:['#5B9BD5','#E3A23B','#62B66C','#D9675F','#A37FCB','#4FB0AC','#CDB447','#E08DB0'],

  /* the model on the intake's viewer, kept across redraws (made again only when the parts it shows change), and
     given up when the reading names no part */
  _pmShow(){
    const m=this._pm;
    if(!m||(m.rows||[]).length+(m.unsure||[]).length===0){this._pmDrop();return;}
    const key=(m.order||[]).join('|');
    if(this._pmFig&&this._pmFigKey!==key)this._pmDrop();
    if(this._pmFig)return;
    const parts=this._pmParts;
    // THE ONE VIEWER: the model is drawn where the part already is, beside the conversation, and only there; a viewer
    // already on screen keeps its place (intake_view.partsHost says null)
    const out=m.model&&parts&&parts.host&&parts.mount&&parts.model&&!this._pm3dFailed?parts.host():null;
    if(out){
      out.setAttribute('aria-label','Your model; the parts each note means are in its colour');
      this._pmFig=out;this._pmFigKey=key;}},

  // the model given up: its GL context released, and the viewer back to the plain part (a new file, the run
  // started, or the notes no longer name a part)
  _pmDrop(){
    if(this._pm3d&&this._pm3d.dispose)try{this._pm3d.dispose();}catch{/* gone already */}
    if(this._pmFig){
      if(this._pmParts&&this._pmParts.drop)try{this._pmParts.drop(this._pmFig);}catch{/* gone already */}
      else this._pmFig.remove();}
    this._pm3d=null;this._pm3dP=null;this._pmFig=null;this._pmFigKey=null;},

  // what a part is called under the cursor: "Part 9 · Rail", an area inside a part "F3 · 4 holes"
  _pmName(id){
    const m=this._pm||{},p=(m.parts||[]).find(q=>q.id===id),n=String(id).split('_').pop();
    if(this._isArea(id))return `F${n}${p&&p.name?` · ${p.name}`:''}`;
    return `Part ${n}${p&&p.name?` · ${p.name}`:''}`;},

  _pmColour(m,r){const k=(m.rows||[]).indexOf(r);return k>=0?this._PM_COL[k%this._PM_COL.length]:'#E3A23B';},

  _isArea:(id)=>String(id).startsWith('Feature_'),
  /* WHAT A POINT ON THE MODEL MEANS: an area inside a part is itself where a request names it; anywhere else it is
     the part it is in */
  _pmResolve(id){
    const m=this._pm;if(!id||!m||!this._isArea(id))return id||null;
    return (m.rows||[]).some(r=>(r.parts||[]).includes(id))?id:((m.inside||{})[id]||id);},

  /* WHAT THE MODEL SHOWS NOW: each request's parts in its colour, the request of the part under the cursor lit and the
     rest faded, and the numbers of the parts the requests name - never a single part's own "1" */
  _pmLook(){
    const m=this._pm,rows=m.rows||[],col=this._PM_COL;
    const colour={},tags=[],tagged=new Set();
    const num=(id)=>{const n=String(id).split('_').pop();return String(id).startsWith('Feature_')?'F'+n:n;};
    const onePart=(m.order||(m.parts||[]).map(p=>p.id)).filter(id=>!String(id).startsWith('Feature_')).length===1;
    rows.forEach((r,k)=>{const c=col[k%col.length];
      (r.lit||r.parts||[]).forEach(id=>{if(!(id in colour))colour[id]=c;});
      (r.parts||[]).forEach(id=>{if(tagged.has(id)||(onePart&&!String(id).startsWith('Feature_')))return;
        tagged.add(id);tags.push({part:id,n:num(id),colour:c,row:r.phrase});});});
    // an area no request names is seen as part of its part: its pixels count for that part's number
    const owner={};
    Object.entries(m.inside||{}).forEach(([f,p])=>{if(!tagged.has(f))owner[f]=p;});
    const hp=this._pmResolve(this._pmHoverPart);
    const act=hp!=null?rows.find(r=>(r.lit||r.parts||[]).includes(hp)):null;
    const hoverSet=hp?new Set([hp,...Object.keys(m.inside||{}).filter(f=>owner[f]===hp)]):null;
    return {colour,tags,owner,hover:hoverSet,picking:false,focusRow:act?act.phrase:null,
      active:act?new Set(act.lit||act.parts||[]):null,activeColour:act?this._pmColour(m,act):null};},

  /* the model drawn as the user is looking at it */
  async _pmPaint(){
    const m=this._pm,fig=this._pmFig,parts=this._pmParts;
    if(!m||m.status!=='done'||!fig||!parts||!m.model||!parts.model||!parts.mount||this._pm3dFailed)return;
    if(!this._pm3dP){
      fig.innerHTML='';
      this._pm3dP=(async()=>{
        const model=await parts.model();
        if(this._pmFig!==fig)return null;
        return parts.mount(fig,model,{label:(id)=>this._pmName(this._pmResolve(id)),
          onHover:(id)=>{if(id!==this._pmHoverPart){this._pmHoverPart=id;this._pmPaint();}}});})().then(v=>{
          // dropped while it was mounting (the run started, the requests went): its context goes too
          if(v&&this._pmFig!==fig){try{v.dispose();}catch{/* gone */}return null;}
          this._pm3d=v;return v;}).catch(e=>{
          // no WebGL: the parts are not coloured; the plan and the chat stand as they are
          console.warn('parts model unavailable:',e&&e.message);
          this._pmDrop();this._pm3dFailed=true;return null;});}
    const v=await this._pm3dP;
    if(v&&this._pmFig===fig)v.set(this._pmLook());},

  /* THE BUTTONS UNDER AN APPLICATION QUESTION (application/purpose_map), on the routes with no Opus path only (on
     Opus's parts the composer hands none: Opus asks in its own words). A click sends the button's words as the
     user's own answer. A "coming soon" choice (its label says so) is greyed but still clickable. One row per open
     question; the next reply retires it. */
  choices(list,pick){
    const old=this._qcEl;
    if(old){old.querySelectorAll('button').forEach(b=>{b.disabled=true;});old.classList.add('done');this._qcEl=null;}
    if(!list||!list.length)return;
    this.clearEmpty();
    const g=document.createElement('div');g.className='im assistant qc';
    g.innerHTML=`<div class="qc-row" role="group" aria-label="Pick an answer">${list.map((c,i)=>
      `<button type="button" class="qc-btn${c.soon?' soon':''}" data-i="${i}">${esc(c.label)}</button>`).join('')}</div>`;
    g.querySelectorAll('.qc-btn').forEach(b=>b.addEventListener('click',()=>{
      const c=list[Number(b.dataset.i)]||{};
      g.querySelectorAll('.qc-btn').forEach(x=>{x.disabled=true;});
      b.classList.add('picked');g.classList.add('done');this._qcEl=null;
      // the workspace packages hear the pick: the question is the Opus message the buttons sit under
      const q=g.previousElementSibling&&g.previousElementSibling.querySelector('.txt');
      wsReg.emitChoice({question:q?q.textContent.trim():'',choices:list.map(x=>x.label),answer:c.label},g);
      if(pick)pick(c.send||c.label);}));
    this.col().appendChild(g);this._qcEl=g;this.scrollBottom();},

  /* THE RUN BOX: a header (what the run is doing, its one total time, Cancel) and ITS ROWS - checking the CAD, choosing
     the engine, designing the mesh, creating it, reviewing it - the same for every route (core/run_rows.js
     holds the one table that says which backend stage feeds which row). Each row has ONE time (how long it
     ran, summed over rebuilds), a few plain lines that are always in view (what was chosen, the design's
     decisions, what was built, what the review found), the live line while it runs, and its steps folded
     away under it. */
  ensureProc(){if(this.proc)return;this.clearEmpty();
    const p=document.createElement('div');p.className='proc';
    p.innerHTML=`<div class="proc-head"><svg class="proc-orb" viewBox="0 0 24 24" aria-hidden="true"><circle class="sp-arm" cx="12" cy="12" r="7.2"/><path class="sp-hd" d="M19.20 8.16L22.40 14.56L16.00 14.56Z"/><path class="sp-hd" d="M4.80 15.84L1.60 9.44L8.00 9.44Z"/></svg>
      <span class="proc-title">Generating mesh</span>
      <span class="proc-sub" id="proc-sub"></span>
      <span class="proc-clock" id="proc-clock">0:00</span>
      <span class="proc-chev" hidden aria-hidden="true"></span>
      <button class="proc-cancel" id="proc-cancel" type="button" hidden>Cancel run</button></div>
      <div class="tl rr-box" id="tl"></div>`;
    this.col().appendChild(p);this.proc=p;this.tl=p.querySelector('#tl');
    this._drawRows();
    p.querySelector('#proc-cancel').onclick=()=>onCancel();
    // A FINISHED, DELIVERED RUN FOLDS TO ITS HEADER (final): the header opens and closes its steps, by click or key
    const head=p.querySelector('.proc-head'),flip=()=>{if(!p.classList.contains('proc-fold'))return;
      head.setAttribute('aria-expanded',String(p.classList.toggle('proc-open')));};
    head.addEventListener('click',e=>{if(!e.target.closest('button'))flip();});
    head.addEventListener('keydown',e=>{if((e.key==='Enter'||e.key===' ')&&e.target===head){e.preventDefault();flip();}});
    // ONE CLOCK, FROM PROCEED (Areen's run e20d1a11, 20 Dec: "1 min 7 s" at the top against "25 min 43 s" below):
    // the run's start is the server's (clock(): the job was created by the press) - this page's own "now" holds the
    // place only until the start is known, and never overwrites a start already set
    if(!this.t0)this.t0=this.serverNow();
    // one ticker drives every live time - the run's total and the running row's
    clearInterval(this._tick);
    this._tick=setInterval(()=>{
      const c=p.querySelector('.proc-clock');
      if(c&&!this.finished)c.textContent=fmtDur(this._shownMs(this.serverNow()-this.t0));
      Object.values(this.rows||{}).forEach(r=>{if(r.state==='active')r.dur.textContent=fmtDur(this._capped(r.spent+Math.max(0,(r.over||this.serverNow())-r.t0)));});
      if(!this.finished&&(this._lineTick=(this._lineTick||0)+1)%2===0){this.drawLive();
        if(this._rr&&this._rr.state==='active')this._drawRepairLive();}
    },500);
    this.drawLive();
    // the box appears where the run started: in view, whatever the reader was looking at
    this.scrollBottom(true);},
  _drawRows(){this._dropTake();this.tl.innerHTML='';this.rows={};ROWS.forEach(d=>{this.rows[d.key]=this._row(d);});this.nodes=this.rows;},
  /* THE RUN MOVED TO ANOTHER MACHINE (core/run_rows.moves): nothing of it runs until that one is up, and it starts over
     there. So do its steps, in the same box under the same clock: the box said "Reviewing the mesh" through the wait and
     the whole second run. What is said of the move is the live line while nothing runs, and stays on the step the run
     begins again with. A job no machine had begun yet only waits. */
  moved(text){this.ensureProc();if(this._ended)return;
    const begun=ROW_KEYS.some(k=>this.rows[k].state!=='todo'),only=this._repairOnly,why=begun?String(text||'').trim():this._movedWhy;
    this._resetSteps();this._movedAt=this.now();this._movedWhy=why;this._drawRows();
    if(only){this._repairOnly=false;this.repairOnly();}
    Run.moved(text,this.now());this.drawLive();},
  _row(d){
    const n=document.createElement('div');n.className='tl-node rr';n.dataset.row=d.key;
    n.innerHTML=`<div class="tl-dot"></div>
      <div class="tl-name"><span class="nm">${esc(d.title)}</span><span class="ct"></span>
        <span class="dur"></span><span class="tl-chev" hidden title="Show the steps">∨</span></div>
      <div class="rr-said"></div>${d.key==='build'?'<div class="rr-take" hidden></div>':''}<div class="rr-live" hidden></div>
      <div class="tl-body"><div class="tl-inner"></div></div>`;
    const row={key:d.key,agent:d.key,el:n,body:n.querySelector('.tl-inner'),dot:n.querySelector('.tl-dot'),
      ct:n.querySelector('.ct'),dur:n.querySelector('.dur'),chev:n.querySelector('.tl-chev'),
      saidEl:n.querySelector('.rr-said'),liveEl:n.querySelector('.rr-live'),
      state:'todo',t0:null,tEnd:null,spent:0,count:0,worst:0,seq:0,built:false,
      lines:new Map(),receipt:null,checks:{n:0,bad:[]}};
    // the steps are there when wanted and folded by default: the row's name opens them
    n.querySelector('.tl-name').onclick=()=>{if(row.count||row.hasMore)n.classList.toggle('open');};
    // ..."and N more" opens them too: a fold that looks like a link is one (A19)
    row.saidEl.addEventListener('click',e=>{if(e.target.closest('.rr-open'))n.classList.add('open');});
    this.tl.appendChild(n);
    return row;},

  // WAITING FOR A WORKER. The poller hands every status here; a non-empty `text` is the wait (with the
  // backend's estimate), an empty one means a worker has it. It is said ONCE, on the run's live line, for as long as it
  // is true: the steps said before a worker has the job (the check of the part) do not end it (dev-areen 22 Dec: three
  // minutes of nothing under the check's line).
  // `sub` is the header's own line (the live steps not reaching the page). A finished run is left alone.
  waiting(text,sub){if(!this.proc||this.proc.classList.contains('done'))return;
    const s=this.proc.querySelector('#proc-sub');if(!s)return;
    s.textContent=sub||'';
    Run.waiting(text);this.drawLive();},
  // The Cancel control is shown ONLY for a run this page is attached to live. A replayed run
  // renders the same card, and a control that could stop nothing must not be on it.
  /* THE RUN'S STEP LOG COULD NOT BE READ BACK (main.js replay): the steps in this box are incomplete. Said in the box's
     own header when the run ends (wave 9: a run's missing steps show in its run block, never as an assistant bubble) */
  stepsMissing(){this.ensureProc();this._stepsMissing=true;},
  showCancel(){const b=this.proc?.querySelector('#proc-cancel');if(b)b.hidden=false;this._live=true;this._offer();},
  /* A MESH IS READY WHILE THE RUN GOES ON (engineer/ready_mesh.LINES): one line on "Creating the mesh", kept under its steps
     until the run ends, and beside it the button that takes the mesh (use_mesh.js). In an element of their own: the steps
     are drawn again at every word, and a list held open must not close with them. */
  _drawReady(row){const el=row.el.querySelector('.rr-take'),on=!!row.ready&&!this._ended;let p=el.querySelector('.rr-ready');
    el.hidden=!on;
    if(!on){this._dropTake();el.replaceChildren();return;}
    if(!p){p=document.createElement('p');p.className='rr-line rr-ready';p.setAttribute('role','status');el.prepend(p);}
    if(p.textContent!==row.ready)p.textContent=row.ready;},
  // the button is for a run this page is attached to live, as Cancel is: one read back has nothing left to take
  _offer(){const b=this.rows&&this.rows.build;if(!b||!b.ready||!this._live||this._ended)return;
    if(!this._take){const run=readyMeshes();if(!run)return;
      this._take=useMesh({...run,said:w=>this._buildOver(b,w),back:w=>this._goesOn(b,w)});
      b.el.querySelector('.rr-take').appendChild(this._take.el);}
    this._take.refresh();},
  _dropTake(){if(this._take)this._take.close();this._take=null;},
  /* NO BUILD RUNS IN THIS RUN ANY MORE: the user took a mesh that was ready, or Opus chose the one that goes out. The line says
     so, and the last build's bar, caption and clock end here; a step it was stopped in is said as stopped, never as done. */
  _buildOver(row,words){if(this._ended)return;
    if(words)row.ready=words;
    row.over=row.over||this.serverNow();
    const tr=this._tries[this._tries.length-1],last=tr&&tr.steps[tr.steps.length-1];
    if(last&&last.t1==null)Object.assign(last,{t1:row.over,stopped:!!this.meshBar});
    this._drawSaid(row);this.drawLive();},
  /* THE RUN GOES ON AFTER ALL: the mesh they took failed the last check (engineer/session._choice_failed), and `words` say so. Its bar,
     caption and clock are back; the step the press had stopped goes, for the build it was of is no part of what comes. */
  _goesOn(row,words){if(this._ended)return;
    const tr=this._tries[this._tries.length-1],at=()=>tr&&tr.steps[tr.steps.length-1];
    row.ready=words;row.over=0;
    if(at()&&at().stopped)tr.steps.pop();
    if(at())at().again='';
    if(tr)tr.ended=this.serverNow();
    this._drawSaid(row);this.drawLive();},
  meshReady(){return !!(this.rows&&this.rows.build.ready&&!this._ended);},

  // THE RUN'S CLOCK IS THE SERVER'S. It counts from when the job was created, not from when this
  // page opened it, and it stops at the time the job ended. A start ahead of this machine's own
  // clock is held at now, so the clock never runs backwards.
  clock(createdAt,endedAt,serverNow){
    const t0=Date.parse(createdAt||''),t1=Date.parse(endedAt||'');
    this.syncServer(serverNow);
    if(this.finished&&!(t1>0))return;
    this._learn(t0);
    // (a start that moves - the page's placeholder replaced by the server's - starts the never-go-back hold afresh)
    if(t0>0){const was=this.t0;this.t0=Math.min(t0,this.serverNow());if(was&&was!==this.t0&&!(t1>0))this._shownMax=0;}
    if(t1>0){this.finished=true;this._t1=t1;}
    const c=this.proc&&this.proc.querySelector('.proc-clock');
    // ...AND AT THE END IT IS THE RUN'S OWN TIME (live run 4, 16 Dec: the box read 1-3 s more than the panel's "Time"
    // and the review's "Took ... in all" - the end's way to the page counted too): once the job's end time is known
    // the clock settles on it, the same number the panel says
    if(c&&this.t0&&t1>0&&t1>this.t0){this._shownMax=t1-this.t0;c.textContent=fmtDur(this._shownMax);return;}
    if(c&&this.t0)c.textContent=fmtDur(this._shownMs((t1>0?t1:this.serverNow())-this.t0));},
  // THE CLOCK NEVER GOES BACK (S03-16: 4:00 live, then 3:57 once the end time arrived): the run's time is the larger
  // of what it read and what it reads now - the few seconds between are the end's own way to the page
  _shownMs(ms){this._shownMax=Math.max(this._shownMax||0,ms||0);return this._shownMax;},
  // WHEN, BY THE SERVER'S CLOCK. Every event says when it happened; a row opens and closes at those
  // times, so a replayed run's rows last as long as they did - not the instant the replay took.
  at(ts){const t=Date.parse(ts||'');this._learn(t);this._evt=t>0?Math.min(t,this.serverNow()):0;
    if(this._evt)this._lastEvt=Math.max(this._lastEvt||0,this._evt);},
  now(){return this._evt||this.serverNow();},
  /* ONE CLOCK, THE SERVER'S. A browser whose clock is behind the server's used to hold the run's start at its own
     "now" while the steps counted from when their events arrived - two clocks a skew apart, so a step could read
     longer than its run (22:23 against 21:40, 16 Nov). How far ahead the server is shows in any time it sends that
     is still in this page's future; every live time is read on the server's clock from then on. */
  _learn(t){if(!(t>0)||this._synced)return;const a=t-Date.now();if(a>(this._ahead||0))this._ahead=a;},
  /* THE SERVER'S OWN "NOW" (the Date of its last answer, api/endpoints.getJob): how far this page's clock is from it,
     either way and however far - a page whose clock was hours off pinned every server time to its own now, so the
     run's clock stood still while it ran and read the skew once it ended ("Mesh ready 7 h 31 min" for a 58 min run). */
  syncServer(ms){const t=Number(ms);if(!(t>0))return;this._ahead=t-Date.now();this._synced=true;},
  serverNow(){return Date.now()+(this._ahead||0);},
  // ...and a step's time is never shown longer than its run's
  _capped(ms){const tot=this.t0?(this._t1||this.serverNow())-this.t0:0;return tot>0?Math.min(ms,tot):ms;},

  /* WHICH ROW. The dispatch shows the renderer every event first (`seen`); the one table
     (core/run_rows.js) says which row its stage feeds, and the builder's work is its design until
     the mesher starts. */
  seen(ev,stage){this._ev=ev;
    if(stage===DESIGNS_IN)this._builderOn=true;
    if(ev&&ev.type!=='attempt'&&stage===DESIGNS_IN&&startsBuild(ev))this._building=true;},
  rowKey(agent){return ROW_KEYS.includes(agent)?agent:rowFor(agent,this._ev,this._building,this._activeKey||'engine');},
  // the row an event of `agent` goes to, open and running
  node(agent){this.ensureProc();
    const key=this.rowKey(agent),cad=this.rows.repair,eng=this.rows.engine;
    if(key==='engine'&&!this._building)this._engineAsked=true;
    if(key==='engine'&&eng.state==='todo'&&cad.state!=='done'){
      // THE CAD CHECK COMES FIRST: an engine settled before the run starts is kept, and said once its turn comes. What
      // runs meanwhile is the part being made ready for the check (a run that then checks nothing says no check)
      if(cad.state==='todo'){cad.prep=true;this._activate('repair',agent);}
      return eng;}
    if(key==='repair'&&!cad.lines.size&&agent==='repair')cad.prep=false;
    // OPUS PICKS THE ENGINE FIRST, then designs with it: until the run names one, its work is that choice
    if(key==='design'&&this._choosing())return this._activate('engine',agent);
    return this._activate(key,agent);},
  _choosing(){const e=this.rows.engine;return !!this._engineAsked&&!e.lines.has('engine')&&e.state!=='done';},
  stage(agent){return this.node(agent);},
  _activate(key,agent){
    const row=this.rows[key],i=ROW_KEYS.indexOf(key);
    // A LATE WORD FOR A FINISHED ROW (the design's receipt said again once the mesh is built) joins
    // that row without opening it again: the run does not step backwards
    if(row.state==='done'&&ROW_KEYS.slice(i+1).some(k=>this.rows[k].state!=='todo'&&!this.rows[k].skipped))return row;
    ROW_KEYS.forEach((k,j)=>{const r=this.rows[k];if(k===key)return;
      if(r.state==='active')this._close(r);
      // an engine settled before its turn came: its turn is now, and it is done
      else if(k==='engine'&&j<i&&this._engineSettled())return;
      // a row the run went past without a word (a pinned engine, an engine that designs nothing)
      // still shows, as done with nothing to do; its own words come from ROWS[].none at the end
      else if(j<i&&r.state==='todo'){r.state='done';r.skipped=true;r.tEnd=this.now();this.paint(r);this._drawSaid(r);}});
    if(row.state!=='active'){
      // the lane is known before the caption is drawn: "Reviewing the mesh against your brief" from its first frame
      Object.assign(row,{state:'active',t0:this.now(),tEnd:null,skipped:false,seq:++this._seq,lane:agent||row.lane});
      if(row.mark==='back')row.mark=null;
      row.dot.className='tl-dot active';this._activeKey=key;
      if(key!=='build')Run.lane(agent||key,this.now());
      if(this._movedWhy){const why=this._movedWhy;this._movedWhy='';this._line(row,'moved',why);}
      this.drawLive();}
    else if(agent&&agent!==row.lane&&key!=='build'){row.lane=agent;Run.lane(agent,this.now());this.drawLive();}
    row.lane=agent||row.lane;
    this._showRows();
    return row;},
  _close(r){if(!r||r.state!=='active')return;
    r.spent+=Math.max(0,this.now()-r.t0);r.state='done';r.tEnd=this.now();
    r.dur.textContent=fmtDur(this._capped(r.spent));if(this._activeKey===r.key)this._activeKey=null;
    // made ready and then not checked (a run with no check): a step it had nothing to do in
    // (the part itself was read there: that is work of its own)
    if(r.key==='repair'&&r.prep&&!r.lines.size&&!r.count&&!r.worked)r.skipped=true;
    this.paint(r);this._drawSaid(r);
    if(r.key==='repair'){this._repairCount(r);this._drawRepairLive();this._engineSettled();this._showRows();}
    this.drawLive();},
  // an engine named before its turn (the CAD check ran first): done the moment its turn comes, in no time of its own
  _engineSettled(){const r=this.rows.engine;
    if(r.state!=='todo'||!r.lines.has('engine')||this.rows.repair.state!=='done')return false;
    Object.assign(r,{state:'done',t0:this.now(),tEnd:this.now(),seq:++this._seq});
    r.dur.textContent=fmtDur(0);this.paint(r);this._drawSaid(r);return true;},
  // THE ENGINE IS NAMED: the choice is over, and the design starts where the builder is already at work
  _engineNamed(){const r=this.rows.engine;
    if(r.state==='active'){this._close(r);if(this._builderOn)this._activate('design',DESIGNS_IN);}
    else this._engineSettled();},
  done(a){const r=this.rows&&this.rows[ROW_KEYS.includes(a)?a:(STAGE_ROW[a]||'')];if(r)this._close(r);},

  /* THE REPAIR. A run whose choice includes a CAD repair says, in the box's first row, what the repair is doing
     - in the customer's words, from the typed `repair_progress` events (core/repair_words.js): the problems it
     found, the one it is on ("Repairing a thin gap — problem 3 of 12") with a count and a bar, and how it ended.
     It is the CAD check's own row (the check and the repair are one step to the user), titled "Repairing your CAD"
     once there is something to repair. */
  _repairRow(){this.ensureProc();if(this._rr)return this._rr;
    const row=this.rows.repair;
    row.el.classList.add('rr-repair');
    Object.assign(row,{index:null,total:null,fixed:null,later:0,now:'',prep:false});
    row.liveEl.dataset.sig='';
    this._rr=row;this._firstTitle(CHECKS);this._showRows();return row;},
  _firstTitle(words){const n=this.rows.repair.el.querySelector('.nm');if(n)n.textContent=words;},
  _repairTitle(){if(this._rr)this._firstTitle(REPAIRS);},
  /* WHICH ROWS STAND IN THE BOX. The first one when it had something to do: a run that asked for no repair has no check to
     tell of. While the CAD is repaired nothing of the mesh has begun, so the mesh's rows come once the repair is over. */
  _showRows(){const first=this.rows.repair,rr=this._rr;
    const begun=['design','build','review'].some(k=>this.rows[k].state!=='todo');
    const mends=!!rr&&!begun&&(rr.state!=='done'||this._ended||!!(this.proc&&this.proc.classList.contains('r-review')));
    ROW_KEYS.forEach(k=>{this.rows[k].el.hidden=k==='repair'?!!first.skipped&&!rr:this._repairOnly||mends;});},
  repairProgress(ev){
    const L=progressLine(ev);if(!L.text&&!L.step)return;
    const row=this._repairRow();
    if(L.total>0||(L.step&&!['checking','done'].includes(L.step)))this._repairTitle();
    if(L.total!=null)row.total=L.total;
    if(L.index!=null)row.index=L.index;
    if(L.fixed!=null)row.fixed=L.fixed;
    if(row.state==='todo')this._activate('repair','repair');
    row.worked=true;
    // THE STANDING COUNT is every problem found so far, as the result will list them: a later check that found more
    // grows it and says how many came later (prod, 0057_00578564: "Found 1 problem to fix", the result said 5)
    if(L.step==='checking'&&L.total!=null){if(L.more>0)row.later=(row.later||0)+L.more;
      this._line(row,'found',foundWords(L.total,row.later));}
    // the closing count is the result's own: the standing count follows it
    if(L.done&&L.total&&row.lines.has('found'))this._line(row,'found',foundWords(L.total,row.later));
    if(L.result&&L.result!=='fixed')row.worst=Math.max(row.worst,1);
    // every word the repair said is a folded step; the same word twice is said once
    if(L.text&&row.lastStep!==L.text){row.lastStep=L.text;this._step(row,`<div class="e-info">${esc(L.text)}</div>`);}
    if(L.done){
      if(row.total!=null&&row.fixed!=null&&row.fixed<row.total)row.worst=Math.max(row.worst,1);
      this._line(row,'end',L.text);this._repairClose();}
    else row.now=L.text||row.now;
    this._repairCount(row);this._drawRepairLive();},
  // the count beside the lane's name: the problem it is on while it runs, how many it fixed once it ended
  _repairCount(row){if(row!==this._rr)return;
    const t=row.total,i=row.index,f=row.fixed;
    row.ct.textContent=row.state==='done'&&t!=null&&f!=null?`${f} of ${t} fixed`
      :t?`${Math.min(i||0,t)} of ${t}`:'';},
  /* THE LANE AGREES WITH THE RESULT once the run ends: the problems the result lists are the count, the ones it
     fixed are the fixed, a repair that left problems or a part that didn't mesh with Hexera marks the lane with a
     warning, and whether the part meshes with Hexera is said. Returns the result's headline (its class says the tone). */
  _repairEnded(r,meshed=false){const row=this._rr;if(!r)return null;
    const v=headlineOf(r,{meshed});if(!row)return v;
    const probs=r.problems||[];
    if(probs.length){
      row.total=probs.length;row.fixed=probs.filter(p=>statusOf(p)==='fixed').length;
      if(row.lines.has('found'))this._line(row,'found',foundWords(row.total,row.later));
      if(row.lines.has('end'))this._line(row,'end',r.waiting_for_review?WAITING_LINE:`Repair finished: ${row.fixed} of ${row.total} fixed`);}
    else if(r.waiting_for_review&&row.lines.has('end'))this._line(row,'end',WAITING_LINE);
    if(v.cls==='warn'||v.cls==='fail')row.worst=Math.max(row.worst,1);
    const m=meshersLine(r,{meshed});if(m)this._line(row,'mesh',m);
    this._repairCount(row);this.paint(row);
    return v;},
  _repairClose(){if(this._rr)this._close(this._rr);},
  // the lane's live line: what it is doing now, and a bar of problems done out of found
  _drawRepairLive(){const r=this._rr;if(!r)return;const el=r.liveEl;
    const on=r.state==='active'&&!this._ended&&!!r.now;
    if(!on){el.hidden=true;el.innerHTML='';return;}
    // the same one bar and caption as every other section: "<doing> · 3 of 12 problems · 40 s"
    // ...the count said once, in the caption: "Repairing a thin gap · 3 of 12 problems", never "problem 3 of 12" twice
    const cap=caption({doing:String(r.now).replace(/\s+—\s+problem \d+ of \d+$/,''),
      n:r.total?Math.min(r.index||0,r.total):null,of:r.total,unit:'problems',
      elapsed:(this.serverNow()-(r.t0||this.serverNow()))/1000});
    el.hidden=false;
    el.innerHTML=`<span class="rr-bar${cap.frac==null?' moving':''}" role="progressbar" aria-label="Problems worked through"${r.total?` aria-valuemin="0" aria-valuemax="${r.total}" aria-valuenow="${Math.min(r.index||0,r.total)}"`:''}><i style="width:${cap.frac==null?'':barWidth(cap.frac)}"></i></span>`
      +`<span class="rr-now" role="status">${esc(cap.text)}</span>`;},
  /* A REPAIR-ONLY RUN ("Repair CAD only"): no mesh is built, so the box is the repair's lane alone, under a header
     that says so. Said by the job's own choice (main.js, from the status poll or the result). */
  repairOnly(){this.ensureProc();if(this._repairOnly)return;this._repairOnly=true;
    this._repairRow();this._repairTitle();
    this._showRows();
    const t=this.proc.querySelector('.proc-title');if(t&&!this._ended)t.textContent='Repairing your CAD';},
  /* A CHANGE TO A DELIVERED MESH (asked in the chat on the result): the same one progress box, under a header that says it is
     the user's change being applied - never a bare "Generating mesh" that reads as starting over. */
  isChangeRun(){return !!this._changeRun;},
  changeRun(){this.ensureProc();this._changeRun=true;
    const t=this.proc.querySelector('.proc-title');if(t&&!this._ended)t.textContent=CHANGE_TITLE;
    const cb=this.proc.querySelector('#proc-cancel');if(cb)cb.textContent='Cancel change';},
  /* A RUN WAITING FOR YOUR REVIEW (status pending_review): the repair stopped for an approval. The header says so - never
     "Repair failed", never a running title - and the clock holds, because nothing runs while it waits. `on` false is the
     review answered: the same job runs on, under its running title again, and `live` gives Cancel run back to it. */
  awaitingReview(on=true,{live=false}={}){
    if(!on&&!(this.proc&&this.proc.classList.contains('r-review')))return;
    this.ensureProc();if(!this.proc||this._ended)return;
    this.proc.classList.toggle('r-review',!!on);
    const t=this.proc.querySelector('.proc-title');
    if(t)t.textContent=on?'Waiting for your review':this._repairOnly?'Repairing your CAD':this._changeRun?CHANGE_TITLE:'Generating mesh';
    const s=this.proc.querySelector('#proc-sub');if(s)s.textContent='';
    const cb=this.proc.querySelector('#proc-cancel');if(cb&&(on||live))cb.hidden=!!on;
    this.finished=!!on;
    this._showRows();
    this.drawLive();},

  /* WHAT A ROW SAYS, always in view: a few plain lines, each kept under a key so a newer word on the
     same thing replaces the older one instead of piling up. */
  _line(row,key,text){const t=String(text||'').trim();if(!t)return;row.lines.set(key,t);this._drawSaid(row);},
  /* THE RUN WAITS FOR OPUS: its line under `row`, and under no other; none for a run that goes on. The live line counts
     the wait meanwhile (drawLive), and is the step's own again after it */
  _awaits(row,text=''){
    for(const k of ROW_KEYS){const r=this.rows&&this.rows[k];if(!r)continue;
      const was=r.waits||'';r.waits=r===row?text:'';if(r.waits!==was){r.waitsFrom=this.now();this._drawSaid(r);}}
    this.drawLive();},
  _drawSaid(row){
    // THE REVIEW ROW is its own story (render/review_row): the checks and what fell short, the pictures, what the
    // reviewer noted and the verdict - the grid of pictures is moved into its slot, never redrawn
    if(row.key==='review')return this._drawReview(row);
    // A STEP THAT HAS NOT STARTED SAYS NOTHING (its engine may be settled already: it is said when its turn comes)
    if(row.key==='engine'&&row.state==='todo'&&!this._ended){row.saidEl.innerHTML='';return;}
    const lines=[...row.lines.values()];
    let html='';
    if(row.key==='design'){
      // THE DESIGN'S FOUR FACTS (core/run_format.designFacts): element type, base size, finest size and where, the
      // planned count - from the design receipt's rows and the design's own lines; the rest (the notes,
      // other decisions) open with "and N more". Nothing is said while the design is still being made.
      const rec=(row.receipt&&row.receipt.rows)||[];
      const says=[...row.lines.entries()].filter(([k])=>k!=='plan').map(([,t])=>t);
      if(!rec.length&&!says.length&&row.lines.has('plan'))says.push(row.lines.get('plan'));
      if(row.state!=='active'||rec.length){const f=designFacts(rec,says);html+=this._factsHtml(row,f.facts,f.more);}}
    else if(row.key==='engine'){
      // THE ENGINE'S TWO FACTS: the engine in plain words and why; a warning opens below
      const f=engineFacts(row.lines.get('engine'));
      const rest=[...row.lines.entries()].filter(([k])=>k!=='engine').map(([,t])=>t);
      html+=this._factsHtml(row,f,rest);}
    else{
      if(row.key==='build'){html+=this._buildHtml(row);this._drawReady(row);}
      html+=lines.map(t=>`<p class="rr-line">${esc(t)}</p>`).join('');}
    if(row.waits&&!this._ended)html+=`<p class="rr-line rr-wait" role="status">${esc(row.waits)}</p>`;
    if(!html&&row.state==='done'&&(this._ended||row.skipped||row.key==='design')){
      // a row with steps folded under it did its work there: never "Nothing to design here" over the AI mesh
      // engineer's own plan and builds (live run 3, 15 Dec)
      const d=rowDef(row.key),none=(row.worked||row.count)&&d.quiet?d.quiet:d.none;
      if(none)html=`<p class="rr-line none">${esc(none)}</p>`;}
    row.saidEl.innerHTML=html;},
  /* A LINE FOLDED UNDER THE ROW, said once: never one the row already shows in view, nor the row's own name
     ("Designing the mesh" under "Designing the mesh"), nor the builder's closing "Mesh built" under a row that says
     what was built in view (dev-areen job 735f7acb: every line of the build row came twice once it was opened) */
  _fold(row,text,cls=''){const t=String(text||'').trim();if(!t)return;
    // ...nor another row's: "Designing the mesh", said as the builder starts, under the engine it is still choosing
    if(ROWS.some(d=>d.title===t)||[...row.lines.values()].includes(t)||(row.key==='build'&&/^Mesh built\b/.test(t)))return;
    this._step(row,`<div class="e-info${cls}">${esc(t)}</div>`);},
  /* THE FINISHED BOX, FOLDED: its header (the verdict and the time) is the whole box until opened; the reviewer's
     pictures move to one row of small thumbnails under it, the same buttons (a click enlarges one) */
  _foldBox(){const p=this.proc;if(!p||p.classList.contains('proc-fold'))return;
    p.classList.add('proc-fold');p.classList.remove('proc-open');
    const head=p.querySelector('.proc-head'),chev=p.querySelector('.proc-chev');
    head.setAttribute('role','button');head.tabIndex=0;head.setAttribute('aria-expanded','false');
    head.title='Show the steps';if(chev)chev.hidden=false;
    const rv=this.rows&&this.rows.review;
    if(rv&&rv.gallery){rv.picsOut=true;
      const strip=document.createElement('div');strip.className='proc-pics';
      strip.appendChild(rv.gallery.el);p.appendChild(strip);this._drawReview(rv);}},
  _drawReview(row){
    const r=reviewHtml(row);
    row.saidEl.innerHTML=r.html;
    if(r.more){row.hasMore=true;row.chev.hidden=false;}
    const slot=row.saidEl.querySelector('.rr-pics-slot');
    // a folded finished box holds the pictures in its own row under the header (final): never twice
    if(slot){if(row.gallery&&!row.picsOut)slot.replaceWith(row.gallery.el);else slot.remove();}},
  /* THE FACTS OF A FINISHED SECTION: at most four lines, always the same kinds in the same order; anything else opens
     with the row under "and N more" (core/run_format.js decides which is which). */
  _factsHtml(row,facts,more){
    // a section none of whose lines is one of its fixed facts shows its own first lines, never a lone "and N more"
    if(!facts.length){facts=more.slice(0,4);more=more.slice(4);}
    const items=facts.slice(0,4).map(t=>`<li>${esc(t)}</li>`).concat(more.map(t=>`<li class="rr-more">${esc(t)}</li>`));
    row.hasMore=more.length>0;if(row.hasMore)row.chev.hidden=false;
    return items.length?`<ul class="rr-dec rr-facts">${items.join('')}`
      +(more.length?`<li class="rr-count"><button type="button" class="rr-open">and ${more.length} more</button></li>`:'')+'</ul>':'';},
  // the route's word for one: a flow mesh counts cells, every other mesh elements
  noun(){return this._noun||(/^(cells)$/.test(this._unit||'')?'cells':'elements');},
  _learnNoun(text){const m=String(text||'').match(/\b(cells|elements)\b/);if(m&&!this._noun)this._noun=m[1];},
  /* THE BUILD'S ATTEMPTS. Every attempt has the same five steps (core/run_format BUILD_STEPS); a new one says in one line
     why the last did not do and what happens next, and its steps start again under "Try N" - a count never resets
     silently. */
  _try(){if(!this._tries.length)this._tries.push({k:1,why:'',steps:[],t0:this.now()});return this._tries[this._tries.length-1];},
  _newTry(row,why){
    const was=this._try(),last=was.steps[was.steps.length-1],now=this.now();
    if(last&&last.t1==null){last.t1=now;last.failed=true;}
    was.t1=now;
    this._tries.push({k:was.k+1,why:String(why||'').trim(),steps:[],t0:now});
    this._fold(row,tryHeading(was.k+1));
    this._drawSaid(row);},
  _buildStep(row,ev){
    const t=String(ev.text||'').trim(),tr=this._try(),now=this.now(),key=stepOf(ev);
    // (what the run does once no build runs any more is no step of one)
    if(row.over){this._fold(row,t);return;}
    let cur=tr.steps[tr.steps.length-1];
    // THE STEPS ONLY GO FORWARD: work that belongs to an earlier step (the hex core fills again after its layers) is
    // what the running step is doing, said in its caption
    if(key&&(!cur||BUILD_KEYS.indexOf(key)>BUILD_KEYS.indexOf(cur.key))){
      if(cur&&cur.t1==null)cur.t1=now;
      cur={key,t0:now,t1:null};tr.steps.push(cur);}
    if(!cur){cur={key:'ready',t0:now,t1:null};tr.steps.push(cur);}
    const fresh=cur.doing!==t;
    if(fresh){cur.n=null;cur.of=null;cur.unit='';this._fold(row,t);}
    // A BUILD AFTER THE FIRST goes through steps that stand above as done, so the caption alone says them. Its clock counts from
    // where its step began in the build at work; between two builds, from where what it says was said first
    if(cur.t1!=null){const at=BUILD_KEYS.indexOf(cur.again);
      if(key?BUILD_KEYS.indexOf(key)>at:at<0&&fresh){cur.again=key;cur.since=now;}}
    Object.assign(cur,{doing:t,n:ev.n??cur.n,of:ev.of??(ev.n!=null?null:cur.of),unit:ev.unit||cur.unit||''});
    if(fresh)this._drawSaid(row);},
  _endBuildSteps(row,made){
    const tr=this._tries[this._tries.length-1],last=tr&&tr.steps[tr.steps.length-1];
    // (it had made its mesh by the time the user took one: nothing was stopped)
    if(last&&last.stopped&&made)Object.assign(last,{t1:null,stopped:false});
    if(last)last.again='';      // (the next build is in no step yet)
    if(tr)tr.ended=this.now();
    if(last&&last.t1==null){last.t1=this.now();if(tr)tr.t1=last.t1;if(row)this._drawSaid(row);}},
  // the build row's lines in view: earlier attempts in one line each, the reason for this one, its heading and steps
  _buildHtml(row){
    const tries=this._tries;if(!tries.length&&row.state!=='active')return '';
    const noun=this.noun(),cfd=noun==='cells',out=[],live=row.state==='active'&&!this._ended&&!row.over;
    const cur=tries.length?tries[tries.length-1]:{k:1,steps:[],why:''};
    tries.slice(0,-1).forEach(tr=>out.push(`<p class="rr-try-old">${esc(tryHeading(tr.k))} · ${esc(elapsedWords(((tr.t1||this.now())-tr.t0)/1000))}</p>`));
    if(cur.why)out.push(`<p class="rr-try-why">${esc(cur.why)}</p>`);
    if(tries.length>1)out.push(`<p class="rr-try-h">${esc(tryHeading(cur.k))}</p>`);
    const steps=cur.steps.length||!live?cur.steps:[{key:'ready',t0:row.t0||this.now(),t1:null}];
    const li=steps.map(s=>s.t1==null&&live
      ?`<li class="now" data-step="${s.key}"><span class="rs-t">${esc(stepTitle(s.key,noun))}</span><span class="rs-live"></span></li>`
      :`<li class="${s.failed?'bad':s.stopped?'skip':'done'}" data-step="${s.key}"><span class="rs-t">${esc(stepTitle(s.key,noun))}</span><span class="rs-d">${s.stopped?'stopped':esc(elapsedWords(((s.t1||this.now())-s.t0)/1000))}</span></li>`);
    // a flow mesh that built no boundary layers says so once its volume is done; no other route has the step
    const has=k=>steps.some(s=>s.key===k);
    if(cfd&&!live&&has('volume')&&!has('layers')&&this._built.size&&!steps.some(s=>s.stopped))
      li.splice(steps.findIndex(s=>s.key==='volume')+1,0,`<li class="skip" data-step="layers"><span class="rs-t">${esc(stepTitle('layers',noun))}</span><span class="rs-d">not needed</span></li>`);
    if(li.length)out.push(`<ul class="rr-steps">${li.join('')}</ul>`);
    return out.join('');},
  // a step under the row, folded away: the row's name opens them
  _step(row,html){this.bump(row);const r=document.createElement('div');r.className='row';r.innerHTML=html;
    row.body.appendChild(r);this.scroll(row);return r;},
  bump(n){n.count++;n.chev.hidden=false;},
  scroll(n){n.body.scrollTop=n.body.scrollHeight;this.scrollBottom();},

  /* THE LIVE LINE, inside the row that is running: what it is doing now in plain words, a note when it
     runs long, and a hairline bar when the mesher's count has an estimate beside it (render/run_progress). */
  drawLive(){if(!this.rows)return;
    const v=Run.view(),ended=this._ended;
    // a repair-only run has no mesh rows in view: the wait is said on the repair lane until it starts
    if(this._repairOnly){const r=this._rr;
      // its own words: the mesh's live line names mesh rows ("Reviewing the mesh…") a repair-only run never has
      if(r&&r.state==='todo'){r.now=!ended&&v.live?(v.state==='queued'?'Waiting for a worker':'Getting ready to check your CAD'):'';
        r.liveEl.hidden=!r.now;r.liveEl.innerHTML=r.now?`<span class="rr-now" role="status">${esc(r.now)}…</span>`:'';}
      return;}
    let key=null;
    // a review whose verdict is in is not "Reviewing the mesh…" any more (verdict below)
    if(!ended&&v.live&&v.waiting)key=ROW_KEYS.find(k=>this.rows[k].state==='todo')||null;
    else if(!ended&&v.live)key=this._activeKey&&this.rows[this._activeKey].state==='active'
      &&!this.rows[this._activeKey].reviewed?this._activeKey
      :(v.state==='queued'?(ROW_KEYS.find(k=>this.rows[k].state==='todo')||null):null);
    // THE ONE BAR: while a section runs it carries exactly one bar and one caption, the same on every route
    // (core/run_format.caption) - inside the running step for the build, under the section's facts for the others
    const t=this.serverNow(),noun=this.noun();
    ROW_KEYS.forEach(k=>{const r=this.rows[k],el=r.liveEl;
      if(k==='repair'&&this._rr)return;      // the repair draws its own (_drawRepairLive)
      const off=()=>{if(!el.hidden){el.hidden=true;el.innerHTML='';el.dataset.sig='';}};
      if(k!==key||r.over&&!r.waits){off();return;}
      let cap,host=el;
      if(k==='build'&&v.state!=='queued'){
        const tr=this._try(),st=tr.steps[tr.steps.length-1]||{key:'ready',t0:r.t0||t};
        if(!r.saidEl.querySelector('.rs-live'))this._drawSaid(r);
        host=r.saidEl.querySelector('.rs-live')||el;if(host!==el)off();
        cap=caption({doing:st.doing||stepTitle(st.key,noun),n:st.n,of:st.of,unit:st.unit,noun,elapsed:(t-(st.since||st.t0))/1000});}
      else{
        const s=r.now&&r.state==='active'&&r.now.t0>=(r.t0||0)?r.now:null;
        const doing=v.state==='queued'?(String(v.current||'').replace(/…$/,'')||'Waiting for a free machine')
          :s?s.doing:k==='review'&&r.lane==='reviewer'?'Reviewing the mesh against your brief'
          :k==='repair'&&r.prep?'Getting your part ready':RUNNING[k];
        // (a build is over and nothing is said since: from its end, never from the section's start)
        const end=k==='build'&&(this._tries[this._tries.length-1]||{}).ended;
        cap=caption({doing,n:s&&s.n,of:s&&s.of,unit:s&&s.unit,noun,elapsed:(t-((s&&s.t0)||end||r.t0||this._movedAt||this.t0||t))/1000});}
      if(r.waits)cap=caption({doing:'Waiting for Opus',elapsed:(t-r.waitsFrom)/1000});
      const sig=JSON.stringify([cap.text,cap.frac==null]);
      host.hidden=false;
      if(host.dataset.sig!==sig){host.dataset.sig=sig;
        host.innerHTML=`<span class="rr-bar${cap.frac==null?' moving':''}" aria-hidden="true"><i style="width:${cap.frac==null?'':barWidth(cap.frac)}"></i></span>`
          +`<span class="rr-now" role="status">${esc(cap.text)}</span>`;}});},

  // MESH RUN: the mesher started, in this attempt. What the row's mark and the attempt count are about.
  startMesh(engine,budget,history){
    const n=this.node('builder');
    n.built=true;this._built.add(this._att||1);
    // a pinned engine opens no engine lane: the engine row still names the engine that ran
    const e=this.rows.engine;
    // ...in its plain label: the event carries the engine's id ("gmsh", "bodyfit"), never shown as it is
    const label=engineLabel(engine);
    if(label&&(!e.lines.has('engine')||this._tries.length>1&&engineFacts(e.lines.get('engine'))[0]!==label)){
      this._line(e,'engine',label+(this._switchFor&&e.lines.has('engine')?` - ${this._switchFor}`:''));this._engineNamed();this.paint(e);}
    if(this.meshBar)return;
    this.meshBar={t0:this.now(),engine};
    Run.meshing(engine,budget,history,this.now());this.drawLive();},
  // WHAT THE RUNNING MESHER SAYS IT IS DOING ("adding wall layers"), on the live line
  meshStage(label){Run.meshStage(label,this.now());this.drawLive();},
  // THE RUN'S NARRATION: a decision said in plain words is a line of its row; work being done is a
  // folded step and the live line
  narrate(agent,ev){if(!ev||!ev.text)return;
    // a step of the repair said here as well (a run recorded before 18 Dec): its lane has said it, typed
    if(agent==='repair'&&this._rr)return;
    const row=this.node(agent),t=String(ev.text).trim();
    // A MESH IS READY WHILE THE RUN GOES ON (_drawReady): it is no step and no work of its own. Once the user took one,
    // or Opus chose, that is what the line says, whatever was on its way when they pressed - unless the run says it goes on
    if(ev.kind==='ready'){const b=this.rows&&this.rows.build;
      if(b&&!this._ended){if(b.over)this._take.late(t);else{b.ready=t;this._drawReady(b);this._offer();}}return;}
    // OPUS IS OUT OF REACH AND THE RUN WAITS (engineer/reach): in view under the step at work until it answers again
    if(ev.kind==='wait'||ev.kind==='goes_on'){this._awaits(ev.kind==='wait'&&!this._ended?row:null,t);
      if(ev.kind==='goes_on')this._fold(row,t);return;}
    if(/^(cells|elements|shell elements)$/.test(String(ev.unit||'')))this._unit=String(ev.unit);
    if(/^(cells|elements)$/.test(String(ev.unit||''))&&!this._noun)this._noun=String(ev.unit);
    // WHAT A SECTION OTHER THAN THE BUILD IS DOING NOW, for its caption ("Measuring your part · 120 of 925 faces")
    if(row.key!=='build'&&ev.kind!=='say'&&!/^Still /.test(t)){
      const was=row.now&&row.now.doing===t;
      row.now={doing:t,n:ev.n,of:ev.of,unit:ev.unit||'',t0:was?row.now.t0:this.now()};}
    if(row.key==='build'&&ev.kind!=='say'){
      if(!/^Still /.test(t)){if(row.lastStep!==t){row.lastStep=t;}this._buildStep(row,{...ev,text:t});}
      Run.narrate(ev,this.now());this.drawLive();return;}
    // the build's commentary is folded: its steps and its attempts' reasons are what it shows
    // ...and a line another row already shows is not folded under it again (WORD-tmp3, S09-15)
    if(row.key==='build'&&ev.kind==='say'){
      if(!(this.rows&&ROW_KEYS.some(k=>this.rows[k]!==row&&[...this.rows[k].lines.values()].includes(t))))this._fold(row,t);
      Run.narrate(ev,this.now());this.drawLive();return;}
    if(ev.kind==='say'){
      // WORD-tmp3: a line another row already shows is not said again under this one (S09-15: the design's "From
      // your flow conditions: y+ of about 50..." repeated under Creating)
      if(this.rows&&ROW_KEYS.some(k=>this.rows[k]!==row&&[...this.rows[k].lines.values()].includes(t))){
        Run.narrate(ev,this.now());this.drawLive();return;}
      // the build keeps its latest word (why a pass runs again); the design and the review keep each one
      this._line(row,row.key==='build'?'say':'say:'+t,t);
      // the review's own lines give way to the run's verdict once it ends (render/review_row)
      if(agent==='reviewer'){row.reviewSaid=true;(row.rsay||(row.rsay=new Set())).add('say:'+t);}}
    else if(!/^Still /.test(t)&&row.lastStep!==t){row.lastStep=t;
      // A ROW THAT SAID WORK DID WORK (Areen's run e20d1a11: Opus's 6 s of planning, said only as steps, wore the
      // skipped mark): never "nothing to do"
      row.worked=true;
      // the build row lists the mesher's steps in view (_buildStep): folded as well, each would show twice
      if(row.key==='build')this._buildStep(row,t);
      else this._fold(row,t);}
    Run.narrate(ev,this.now());this.drawLive();},
  /* WHAT THE MESHER IS DOING, AS STEPS (owner, 2026-12-01: "Creating the mesh" said only "Meshing on the cloud
     mesher…" for the whole build): each new step the mesher reports (contracts/narration's words) is a line under the
     row, like the design's bullets - a step that ended ticked with its own time, the one running now marked. A count
     moving inside a step stays on the live line under them. */
  // THE RECEIPT a phase published: deterministic rows. The design's is the row's decisions (in view);
  // any other row's is a folded step.
  receipt(agent,ev){if(!ev)return;
    const row=this.node(agent);
    const rows=(ev.rows||[]).filter(r=>r&&typeof r==='object').slice(0,12)
      .map(r=>({label:String(r.label??''),value:String(r.value??''),why:String(r.why??'')}));
    if(rows.length){
      rows.forEach(r=>this._learnNoun(r.why||r.value));
      if(row.key==='design'){row.receipt={title:String(ev.title||''),rows};this._drawSaid(row);}
      // THE MESH'S NUMBERS (pipeline/executor, contracts/narration.quality_facts): the review's four numbers
      else if(row.key==='review'){row.facts=rows;this._drawSaid(row);}
      else this._step(row,`<div class="e-rc"><div class="e-rc-h">${esc(String(ev.title||''))}</div>${rows.map(r=>
        `<div class="e-rc-r"><span class="rr-k">${esc(r.label)}</span>${esc([r.value,r.why].filter(Boolean).join(' - '))}</div>`).join('')}</div>`);}
    Run.receipt({...ev,stage:ev.stage||agent},this.now());this.drawLive();},
  // THE PLAN the run will build (cells, wall layers, where it refines): a line of the design
  plan(agent,summary){const row=this.node(agent);
    if(summary)this._line(row,'plan','Plan: '+summary);
    Run.plan(summary,this.now());this.drawLive();},
  endMesh(cells,unit){this.ensureProc();this._learnNoun(unit);
    const n=Number(cells);
    // the count in the route's own word for one (a shell mesh: "shell elements"); a step's count ("0 of 5 faces")
    // never names what the mesh is made of
    const noun=unit||(/^(cells|elements)$/.test(this._unit||'')?this._unit:'cells');
    // WORD-tmp7: the built count in full digits ("32,418", never "32k"): a measured number, not an estimate
    const words=Number.isFinite(n)&&n>0?`${Math.round(n).toLocaleString('en-US')} ${noun}`:'';
    this._endBuildSteps(this.rows.build,!!words);
    if(words)this._line(this.rows.build,'built',`Mesh built: ${words}.`);
    this.meshBar=null;
    // the count said again once the checks have started (the measured one) moves the line, not the run
    if(!this.rows||this.rows.build.state==='active')Run.meshed(words,this.now());
    this.drawLive();},

  /* THE ROW'S MARK SAYS HOW IT ENDED. A tick is earned:
       bad    ✕  a check failed, an error was reported, or the review failed the mesh
       back   ↺  the attempt was sent back for a rebuild from here (set by `attempt`)
       warn   !  it only warned - or a delivered mesh's review left points open
       nomesh –  the build row with no mesher run: nothing was built
       skip   –  a row the run had nothing to do in
       ended  –  the run was cancelled while it was open
       done   ✓  it finished and nothing in it went wrong
     The mark is read from what the row showed (failed checks, a note's tone, the verdict), never
     from the words of a note. */
  markOf(n){
    if(n.mark)return n.mark;
    // a FAIL while the run is open is no cross yet: the run may deliver this mesh or build again (each says so)
    if(n.verdict)return n.verdict==='PASS'?'done':this._ended?'bad':'warn';
    if(n.worst>=2)return 'bad';
    if(n.worst===1)return 'warn';
    if(n.agent==='build'&&!n.built)return 'nomesh';
    // a row the run went past, or a design that decided nothing it said, had nothing to do
    if((n.skipped||n.agent==='design')&&!n.lines.size&&!n.receipt&&!n.worked)return 'skip';
    return 'done';},
  paint(n){if(!n)return;
    if(n.state==='todo'){n.dot.className='tl-dot'+(n.mark?' '+n.mark:'');if(n.mark){n.dot.title=MARKS[n.mark];}return;}
    if(n.state==='active'&&!n.reviewed){n.dot.className='tl-dot active';return;}
    const m=this.markOf(n);
    n.dot.className='tl-dot '+m;n.dot.title=MARKS[m];
    n.dot.setAttribute('role','img');n.dot.setAttribute('aria-label',MARKS[m]);},

  // A REBUILD runs the design, the build and the review again. The rows stay the same four: their times
  // add up, the build row says in one line why it is building again, and the steps of each attempt are
  // set apart under a small "Try N" in the fold.
  attempt(n){
    if(this._att===n)return;
    this.ensureProc();
    // a run that said no first attempt still had one once anything was built
    const prev=this._att??(this._built.size||this._tries.length?1:null);
    if(prev!=null&&n>prev){
      const rv=this.rows.review,b=this.rows.build;
      const why=rv.verdict==='FAIL'?'the review asked for changes'
        :rv.checks.bad.length?'the mesh did not pass its checks'
          :!this._built.has(prev)?'nothing was built':'it did not finish';
      // THE SAME LINE AS EVERY OTHER NEW ATTEMPT: why, and what happens next; a switch of engine says its own reason
      const said=this._switchWhy||`The last try stopped: ${why} · building it again`;this._switchWhy='';
      // THE ROW THAT SENT THE RUN BACK - the review, or the build when the run never got that far
      const last=rv.state!=='todo'&&rv.seq>b.seq?rv:b;
      ['design','build','review'].forEach(k=>{const r=this.rows[k];this._close(r);
        Object.assign(r,{state:'todo',worst:0,verdict:null,reviewed:false,mark:null,lastStep:null});
        // the review of the next mesh starts clean: its checks, its words and its pictures are that mesh's
        if(k==='review'){r.checks={n:0,bad:[]};r.lines.clear();r.reviewSaid=false;r.rsay=null;r.rebuild=false;
          r.numbersOnly='';
          if(r.gallery){r.gallery.el.remove();r.gallery=null;r.shots=null;}}
        r.waits='';
        if(k==='build'){r.lines.delete('built');r.lines.delete('say');r.built=false;r.steps=[];r.ready='';r.over=0;}
        if(k==='design'){r.receipt=null;r.lines.clear();}
        const sep=document.createElement('div');sep.className='tl-att';sep.textContent=tryHeading(n);
        r.body.appendChild(sep);});
      last.mark='back';
      // the build's attempts go on counting: the one that ended is one line, the new one starts its steps again
      if(this._tries.length||this._built.has(prev))this._newTry(b,said);
      else this._tries=[{k:1,why:said,steps:[],t0:this.now()}];
      ['design','build','review'].forEach(k=>{this.paint(this.rows[k]);this._drawSaid(this.rows[k]);});}
    this._att=n;this._building=false;
    // the builder starts: the CAD check is over, and where no engine was settled before, the choice of one begins
    if(this.rows.repair.state==='active')this._close(this.rows.repair);
    if(this._choosing())this._activate('engine',DESIGNS_IN);
    Run.attempt(n,this.now());this.drawLive();},
  // THE REVIEW'S VERDICT, kept on its row: it decides the row's mark while the run is open (a FAIL is never a
  // tick); once a run ends with its mesh delivered, the box is green (final). Its words are the
  // review's own line when the run said one, else the verdict's - said once, in view, never again in the fold.
  // `rebuild`: the review asked for one more pass; the row says so at the end only if none was run.
  verdict(agent,ok,text,rebuild){const n=this.node(agent);
    if(!n.reviewSaid)this._line(n,'verdict',text);
    n.verdict=ok?'PASS':'FAIL';n.rebuild=!ok&&!!rebuild;this.paint(n);
    Run.verdict(ok,this.now());
    // THE REVIEW IS OVER WHEN ITS VERDICT IS IN: the row stops turning and says "Reviewing the mesh…" no more
    // (s06, 3 Dec: "... and it passes." under a row still reviewing). Its time still runs to the run's end - the
    // packaging is this row's too - so the row stays open underneath, wearing its mark.
    if(n.key==='review'){n.reviewed=true;this.paint(n);this._drawSaid(n);}
    this.drawLive();},

  // a passed/failed CHECK - the evidence the user is owed. The STATEMENT comes from the engine; the row
  // says how many passed, and what did not - in the check's `detail` (its number) when the run sent one.
  // The same check said twice is one check (an older executor said a refusal twice: "2 of 10 checks failed"
  // for 1 of 9, dev-areen windsor, 3 Dec).
  check(agent,text,ok,detail){const n=this.node(agent);
    const st=String(text||''),said=String(detail||'').trim()||st,seen=n.checks.seen||(n.checks.seen=new Map());
    const was=seen.get(st);
    if(was&&was.ok===!!ok)return;
    if(was){n.checks.bad=n.checks.bad.filter(t=>t!==was.said);}else n.checks.n++;
    seen.set(st,{ok:!!ok,said});
    if(!ok){n.worst=2;n.checks.bad.push(said);}
    // the review's caption counts the checks said so far against the total the run gave ("Running the checks · 6 of 11")
    if(n.now&&n.now.unit==='checks'&&Number(n.now.of)>0)n.now.n=Math.min(Number(n.now.of),Math.max(Number(n.now.n)||0,n.checks.n));
    if(!was)this._step(n,`<div class="e-check${ok?'':' bad'}"><span class="ic">${ok?'✓':'✕'}</span><span class="ct">${esc(st)}</span></div>`);
    this._drawSaid(n);this.paint(n);},
  // `tone` is the note's own (info | warn | error): an error marks its row failed, a warning marks it
  // warned, and either is said on the row. The engine's sentence and the repair check's line are the
  // engine row's own words.
  info(agent,text,warn,tone){const n=this.node(agent);
    n.worst=Math.max(n.worst||0,tone==='error'?2:warn?1:0);
    const t=String(text||'').trim();
    // A REVIEW THAT LOOKED AT NO PICTURE says so where its pictures would be (render/review_row), never folded away
    if(agent==='reviewer'&&t===NUMBERS_ONLY&&!n.gallery){n.numbersOnly=t;this._drawSaid(n);this.paint(n);return;}
    // A SWITCH OF ENGINE after a mesh was tried is the next attempt's reason, said on the build; the engine fact
    // follows the engine that meshes next
    if(agent==='engine_select'&&!/^Mesh engine:/.test(t)&&(this._built.size||this._att>1)){
      // ...and the next engine's "why" is what the first could not do
      this._switchWhy=t;this._switchFor=t.split(' · ')[0].replace(/^./,c=>c.toLowerCase());
      this.paint(n);this.drawLive();return;}
    if(agent==='engine_select'){Run.engine(t,this.now());this._line(n,'engine',t);this._engineNamed();}
    // the check's closing note: its result in view when no repair ran, a step of the repair when one did
    else if(agent==='repair'&&this._rr)this._fold(n,t,warn?' warn':'');
    else if(agent==='repair'){this._firstTitle(CHECKS);this._line(n,'repair',cadWords(t));}
    else if(warn||tone==='error')this._line(n,'warn:'+t,t);
    if(agent!=='repair'&&agent!=='engine_select')this._fold(n,t,warn?' warn':'');
    this.paint(n);this.drawLive();},
  // `action` arrives already in plain words - the tool roster is named on the backend,
  // beside the tools themselves. The UI does not know what a tool is called.
  tool(agent,action,detail){const n=this.node(agent);this.bump(n);const r=document.createElement('div');r.className='row';
    r.innerHTML=`<div class="e-tool"><span class="tag">step</span><span class="call">${esc(action)}</span></div>`;
    n.body.appendChild(r);
    if(detail){const d=document.createElement('div');d.className='e-detail';d.textContent=detail;n.body.appendChild(d);}
    this.scroll(n);},
  mcp(agent,query){const n=this.node(agent);this.bump(n);const r=document.createElement('div');r.className='row';
    r.innerHTML=`<div class="e-mcp"><span class="ico" aria-hidden="true"><svg viewBox="0 0 16 16" width="1em" height="1em" fill="none" stroke="currentColor" stroke-width="1.6"><circle cx="7" cy="7" r="4.5"/><line x1="10.6" y1="10.6" x2="14" y2="14" stroke-linecap="round"/></svg></span><span class="lbl">web search · MCP</span>
      <span class="q">${esc(query||'')}</span><span class="hid">results hidden</span></div>`;
    n.body.appendChild(r);this.scroll(n);},
  // A file the run PRODUCED. The event is emitted after the write landed, so the verb
  // is past tense and comes from the backend - the UI does not decide what happened.
  // Delivery is at-least-once and a reconnect replays the backlog, so the same file at
  // the same size renders once however many times it arrives.
  file(agent,path,bytes,op){const n=this.node(agent);n.worked=true;
    const key=`${path}|${bytes}|${op||''}`;
    n.files=n.files||new Set();
    if(n.files.has(key))return;
    n.files.add(key);
    this.bump(n);const w=document.createElement('div');w.className='e-edit';
    w.innerHTML=`<div class="e-edit-h"><span class="ic"></span><span class="fname">${esc(path)}</span>
      <span class="act">${esc(op||'written')}</span><span class="badge">${esc(bytes||'')}</span></div>`;
    n.body.appendChild(w);this.scroll(n);},
  // REASONING - one card per reasoning id, updated across its lifecycle. The
  // backend decides whether there is any content to show; this only renders what
  // arrived. Nothing is estimated here: a duration or a token count that is not in
  // the event does not appear, because an invented "8.4s" is worse than silence.
  reasoning(agent,ev){
    const n=this.node(agent);n.worked=true;
    // THE REVIEW ROW SHOWS WHAT THE REVIEW DECIDED, never the model's own monologue ("I guess I should focus on ...
    // per the rubric", dev-areen windsor, 3 Dec): its reasoning stays in the run's log, off the page
    if(n.key==='review')return;
    n.think=n.think||{};
    const id=ev.id||('anon-'+n.count);
    let card=n.think[id];
    if(!card){
      card=document.createElement('div');card.className='row';
      card.innerHTML='<div class="e-think"><div class="lbl"></div><div class="body"></div></div>';
      n.body.appendChild(card);n.think[id]=card;this.bump(n);
    }
    // Three distinct states, and a fourth for a caller that declared none:
    //   started   -> "Thinking…"        (live, still running, marker pulses)
    //   completed -> "Thinking · 8.4s"  (measured values only, never invented)
    //   failed    -> "Thinking interrupted"
    //   no phase  -> "Thinking"         (prose with no lifecycle; claims nothing)
    const head=reasoningHeader(ev);
    card.querySelector('.lbl').textContent=head.text;
    // a terminal line is a statement about what happened, not a section label
    card.querySelector('.lbl').classList.toggle('measured',head.measured);
    // only an explicitly RUNNING card pulses; a phaseless one is static
    card.querySelector('.e-think').classList.toggle('active',head.running);
    const body=card.querySelector('.body');
    const said=plainReasoning(ev.content);
    if(said){body.textContent=said;body.style.display='';}
    else{body.textContent='';body.style.display='none';}
    this.scroll(n);},

  // TOOLS - the backend supplies the words. In safe mode that is an approved public
  // label and nothing else; in raw mode the real name, arguments and result come
  // too. The browser never maps a tool name to a label: a browser that could has
  // already been told the name.
  // NEVER RAW JSON ON THE PAGE (dev-areen 2026-10-30: the open Review lane showed the reviewer's
  // arguments, results and JSON drafts). A call shows its name in words; its arguments and its
  // result stay out of the page; a reasoning text that is a JSON draft shows only its header.
  toolCall(agent,ev){
    const n=this.node(agent);
    // the review row never shows a tool card ("tool call · Finalized review findings"): its pictures and its
    // findings say what the review did
    if(n.key==='review')return;
    this.bump(n);n.worked=true;
    n.tools=n.tools||{};
    if(ev.id&&n.tools[ev.id])return;                 // replay: one card per call
    const r=document.createElement('div');r.className='row';
    const blocked=ev.status==='blocked';
    r.innerHTML=`<div class="e-tool${blocked?' bad':''}"><span class="tag">${blocked?'blocked':'tool call'}</span>`
      +`<span class="call">${esc(toolWords(ev))}</span></div>`;
    n.body.appendChild(r);
    if(ev.id)n.tools[ev.id]={el:r};
    this.scroll(n);},
  toolResult(agent,ev){
    const n=this.node(agent);
    if(n.key==='review')return;
    n.tools=n.tools||{};
    const t=ev.tool_call_id&&n.tools[ev.tool_call_id];
    const bits=[];
    if(ev.status&&ev.status!=='success')bits.push(ev.status);
    if(typeof ev.duration_ms==='number')bits.push((ev.duration_ms/1000).toFixed(1)+'s');
    if(t&&t.el&&!t.done){
      t.done=true;
      if(bits.length){const m=document.createElement('span');m.className='tres';
        m.textContent=' · '+bits.join(' · ');t.el.querySelector('.e-tool').appendChild(m);}
    }else if(!t){
      this.bump(n);const r=document.createElement('div');r.className='row';
      r.innerHTML=`<div class="e-tool${ev.status==='success'?'':' bad'}"><span class="tag">result</span>`
        +`<span class="call">${esc(toolWords(ev))}</span>`
        +(bits.length?`<span class="tres"> · ${esc(bits.join(' · '))}</span>`:'')+`</div>`;
      n.body.appendChild(r);
    }
    this.scroll(n);},

  // RATIONALE - the application's own conclusion. Always shown: it was written for
  // the reader, in both modes, and it is never a paraphrase of hidden reasoning.
  rationale(agent,ev){
    const n=this.node(agent);
    // the review's conclusion is already its row's line (narration's review line): said once, not again here
    if(n.key==='review')return;
    // at-least-once delivery: the same conclusion replayed is the same conclusion
    const key=(ev.conclusion||'')+'|'+(ev.because||'');
    n.rats=n.rats||new Set();
    if(n.rats.has(key))return;
    n.rats.add(key);
    this.bump(n);
    const r=document.createElement('div');r.className='row';
    r.innerHTML=`<div class="e-rat"><div class="rat-c">${esc(ev.conclusion||'')}</div>`
      +(ev.because?`<div class="rat-w">${esc(ev.because)}</div>`:'')+`</div>`;
    n.body.appendChild(r);this.scroll(n);},
  // THE REVIEWER'S PICTURES: one small grid in the review row, three to a row, filled as the
  // pictures arrive. It sits IN VIEW, under the row's own lines and above its steps: the steps are
  // folded by default (.tl-body is hidden until the row is opened), and a grid put in there was
  // drawn but never seen. Past a few rows the grid scrolls on its own. Each picture says in a few words what it
  // shows ("Wall, front", "Middle slice, x"); the run's replay log keeps them (adapters/event_stream/redis), so a
  // finished run opened again shows them too. The grid sits in the row's lines (render/review_row.PICS_SLOT).
  // `look` "viewport" (PIC-look1): a user's copy, see-through - the viewport's own gradient is painted behind it
  // (img.e-look); an older run's white pictures carry no look and get none
  screenshot(b64,caption,look){const n=this.node('reviewer');
    // a live event can arrive twice; the same render must not stack up. A picture's last bytes hold
    // its checksum, so two different renders of the same size are still told apart.
    const s=String(b64),k=s.length+':'+s.slice(-64);
    n.shots=n.shots||new Set();
    if(n.shots.has(k))return;
    n.shots.add(k);
    if(!n.gallery){const g=document.createElement('div');g.className='e-shots';
      g.innerHTML='<div class="e-shots-h">Pictures<span class="e-shots-n"></span></div><div class="e-shots-grid"></div>';
      n.gallery={el:g,count:g.querySelector('.e-shots-n'),grid:g.querySelector('.e-shots-grid')};}
    const {grid,count}=n.gallery;
    // follow the newest picture only when the reader is not looking further up the grid
    const follow=grid.scrollHeight-grid.scrollTop-grid.clientHeight<8;
    const cap=String(caption||'').trim();
    const b=document.createElement('button');b.type='button';b.className='e-shot';
    b.setAttribute('aria-label',cap?`Enlarge: ${cap}`:`Enlarge picture ${n.shots.size}`);
    if(cap)b.title=cap;
    const im=document.createElement('img');im.alt=cap;im.src=pictureSrc(s);
    const own=look==='viewport';if(own)im.classList.add('e-look');
    b.onclick=()=>openLightbox(im.src,own);
    b.appendChild(im);
    if(cap){const c=document.createElement('span');c.className='e-shot-cap';c.textContent=cap;b.appendChild(c);}
    grid.appendChild(b);
    count.textContent=String(n.shots.size);
    if(!n.gallery.el.isConnected)this._drawSaid(n);
    if(follow)grid.scrollTop=grid.scrollHeight;
    this.scrollBottom();},
  final(data){
    // ONE ENDING PER RUN: two status polls in flight can both see the job end, and a second
    // ending drew a second closing message under the first.
    if(this._ended)return;this._awaits(null);this._ended=true;
    // THE END IS THE RUN'S OWN: the job's end time, else its last event's - never this page's "now", which on a run
    // read back hours later made every open row and the run's total that many hours long
    if(!(Date.parse(data.endedAt||'')>0)&&this._lastEvt)data={...data,endedAt:new Date(this._lastEvt).toISOString()};
    const cancelled=!!data.cancelled;
    // WHAT IS OFF IN A DELIVERED MESH IS SAID IN WORDS: concerns the review left open, never "Passed"
    const concerns=data.pass&&data.reviewOutcome==='delivered_with_concerns';
    // a valid mesh the measured limits passed with some figures past a limit: "Delivered, with notes",
    // the same words its result screen uses
    const notes=data.pass&&data.reviewOutcome==='passed_with_notes';
    // a number of the plan that came out otherwise is named in the headline itself (render/outcome.offWords)
    const off=notes?offWords(data.concerns):'';
    // WORD-tmp1: a typed ask the mesh did not meet - never a pass with notes: the count in words
    const asks=data.pass&&data.reviewOutcome==='asks_not_met'?(data.asks||{missed:1,total:0}):null;
    const missed=asks?(asksWords(asks)||'something you asked for was not met'):'';
    // NOTHING IS SHOWN AS REVIEWED WHEN IT WAS NOT: a mesh delivered that no review passed says so
    const unreviewed=data.pass&&notReviewed(data.reviewOutcome);
    const failed=!data.pass&&!cancelled;
    const outcome=data.pass?'pass':cancelled?'cancelled':'fail';
    // THE MARKS FOLLOW HOW THE RUN ENDED (see markOf). A cancelled run's open row stopped; a failed
    // run shows its failure where it stopped, unless a row already shows it; a delivered mesh's rows are
    // green (below, once they are closed).
    const rows=this.rows?ROW_KEYS.map(k=>this.rows[k]):[];
    const open=rows.filter(n=>n.state==='active');
    if(data.repair&&data.repair.choice==='standalone')this.repairOnly();
    // a mesh was built from the repaired part when a repair-and-mesh run passed: its lane then says it meshes with
    // Hexera, never "didn't mesh" under a mesh that is ready
    const repairSaid=data.repair?this._repairEnded(data.repair,!!data.pass&&data.repair.choice!=='standalone'):null;
    if(cancelled)open.forEach(n=>{n.mark='ended';});
    else if(failed&&!rows.some(n=>n.state!=='todo'&&this.markOf(n)==='bad'))open.forEach(n=>{n.mark='bad';});
    // ONE STORY ON A DELIVERED MESH'S REVIEW ROW (owner, 3 Dec: a red cross, "asked for one more pass" and "left points
    // open" over a run that passed with notes): its words are the run's verdict (render/review_row)
    const rv=this.rows&&this.rows.review;
    if(rv&&rv.state!=='todo')rv.end=reviewEnd(data,rv);
    // THE REVIEW'S VERDICT AND ITS TIME, said the same way on every route (core/run_format.verdictWords)
    if(rv&&rv.state!=='todo'&&!cancelled){rv.verdictWord=verdictWords(data);
      const t0=Date.parse(data.createdAt||''),t1=Date.parse(data.endedAt||'');
      if(t0>0&&t1>t0)rv.tookWords=`Took ${elapsedWords((t1-t0)/1000)} in all`;}
    // a mesh still running when the run ended stops where it is
    this.meshBar=null;
    // the open rows close when the job ended, and the run's clock stops there
    this.at(data.endedAt);
    if(this.rows)this._endBuildSteps(this.rows.build);
    {const t0=Date.parse(data.createdAt||''),t1=Date.parse(data.endedAt||'');
     Run.final({...data,concerns,notes,off,asks,unreviewed,totalMs:t0>0&&t1>0?t1-t0:(this.t0?this.now()-this.t0:null)},this.now());}
    open.forEach(n=>this._close(n));
    this._repairClose();
    this.clock(data.createdAt,data.endedAt);
    if(!this.finished){this.finished=true;
      const c=this.proc&&this.proc.querySelector('.proc-clock');if(c&&this.t0)c.textContent=fmtDur(this.serverNow()-this.t0);}
    // the run's total is known now: no row reads longer than it
    rows.forEach(n=>{if(n.state==='done'&&n.spent)n.dur.textContent=fmtDur(this._capped(n.spent));});
    // HOW MANY ATTEMPTS, as the run counted them: only one that ran a mesher counts. Said on the build
    // row when there was more than one, or when none built anything.
    const opened=this._att!=null||this._built.size>0;
    const att=attemptsLabel(opened,this._built.size,data.attempts);
    const b=this.rows&&this.rows.build;
    // an engine that reports no final count still says it built one - never a live count passed off as it
    if(b&&b.built&&!b.lines.has('built')&&!failed&&!cancelled)this._line(b,'built','Mesh built.');
    if(b&&this._built.size>1)this._line(b,'attempts',`Took ${att}.`);
    // A DELIVERED MESH IS GREEN IN EVERY ROW, as in the header (Areen, 22 Dec: "I only want it to be green or red"): what
    // fell short in a step is in that row's words, never a yellow mark beside them, and its review never wears a cross
    if(data.pass&&!this._repairOnly)rows.forEach(n=>{if(n.state==='todo')return;const m=this.markOf(n);
      if(m==='warn'||m==='back'||(m==='bad'&&n===rv))n.mark='done';});
    // a row the run never reached says so; every other row says its own words (ROWS[].none when silent)
    rows.forEach(n=>{if(n.state==='todo'&&!n.lines.size&&(failed||cancelled)){n.saidEl.innerHTML='<p class="rr-line none">Not reached.</p>';}
      else this._drawSaid(n);this.paint(n);});
    if(this.rows)this._showRows();
    // A REPAIR-ONLY RUN'S HEADER SAYS HOW THE REPAIR WENT, not just that the run passed: green only for a part
    // repaired outright (prod, 0057_00578564: a green "Repair finished" over "3 of 5 fixed" and a lane marked "!")
    const repairTone=this._repairOnly&&data.pass&&repairSaid&&repairSaid.cls!=='pass'
      ?({info:'repair-info',fail:'fail'}[repairSaid.cls]||'repair-warn'):'';
    const repairTitle=!repairTone||repairTone==='repair-info'?'Repair finished'
      :repairSaid.head==='CAD repaired.'?'CAD repaired, but it may not mesh':repairSaid.head.replace(/\.$/,'');
    if(this.proc){this.proc.classList.add('done','r-'+(repairTone||outcome));   // the header's mark takes the verdict's colour
      // A FINISHED RUN WEARS A FINISHED MARK - a tick, a cross, a "!" or a dash - never the running ring standing still
      const orb=this.proc.querySelector('.proc-orb'),end=repairTone||outcome;
      if(orb)orb.innerHTML='<circle class="end-ring" cx="12" cy="12" r="10"/>'+(END_GLYPH[end]||END_GLYPH.pass);
      // ONE STATEMENT OF THE ENDING: the title says it; the clock beside it is the run's one total time
      this.proc.querySelector('.proc-title').textContent=this._repairOnly?(data.pass?repairTitle:cancelled?'Run cancelled':'Repair failed')
        :concerns?'Mesh ready, with concerns':asks?`Mesh ready, but ${missed}`:unreviewed?'Mesh ready, not reviewed':off?`Mesh ready, ${off}`:notes?'Mesh ready, with notes':data.pass?'Mesh ready'
        // a change to a delivered mesh that did not come through: that mesh is still there, as it was
        :this._changeRun?(cancelled?'Change cancelled':'Change not made'):cancelled?'Run cancelled':'Run failed';
      this.proc.querySelector('#proc-sub').textContent=cancelled&&data.cancelReason?`reason: ${data.cancelReason}`
        :this._stepsMissing?STEPS_MISSING:'';
      this.proc.dataset.attempts=att;
      // a cancelled change is said in its one line: nothing ran, so no step rows each saying "Not reached."
      if(this._changeRun&&cancelled&&this.tl){this.tl.style.display='none';this.proc.classList.add('proc-oneline');}
      const cb=this.proc.querySelector('#proc-cancel');if(cb)cb.hidden=true;
      // A DELIVERED MESH'S BOX FOLDS TO ITS ONE HEADER LINE (owner, 14 Dec: "so much text ... cut it down immensely"):
      // the verdict and the time; the steps and their figures open from the header, the reviewer's pictures stay in
      // view as one row of thumbnails. A failed or cancelled run, and a repair, keep their steps open: where it stopped
      // is the point.
      if(data.pass&&!this._repairOnly&&!cancelled)this._foldBox();}
    this.drawLive();
    if(opened)data={...data,attempts:this._built.size};    // the viewer says the same number

    // FINAL RESULT - one turn in the SAME conversation that took the request, so the
    // verified result reaches the user through the identity they have been talking to.
    // The text is rendered by application code from durable facts; nothing here reworks
    // it, and no second persona announces it.
    // A message of several lines is the backend's structured account (final_result.render_message):
    // drawn as a summary with its detail folded away. A one-line ending stays a plain chat line.
    if(data.text&&String(data.text).includes('\n'))this.outcome(data.text,{concerns,notes,off,asks,unreviewed,change:this._changeRun,
      engineer:data.leadBy==='mesh_engineer'});
    else if(data.text)this.chat('assistant',data.text);

    const anchor=document.createElement('div');this.col().appendChild(anchor);
    // The stage does not know what a viewer is. It states what happened and where the result
    // may be attached; the application decides whether that means opening one.
    onResult(data, anchor);
    this.scrollBottom();},
};
