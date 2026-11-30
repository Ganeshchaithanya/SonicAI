import {icon,navIcons,esc,words,money,time,dateAt,dateLabel,eventTitle,initials,status,button,row,panel,empty,actionLabels,translate} from './ui.js';
import {localize} from './locales.js';
import {applyVoiceValue, findVoiceTarget, normalizeVoice, voiceInstruction, wakePrefix} from './voice-controls.js';
import {finishOnSilence, recordingToPcm} from './audio.js';
import {aidPhotoQuestion, aidSources, firstAidCopy, firstAidTopic, isInjuryDescription} from './first-aid.js';

const app = document.querySelector('#app');
const dialog = document.querySelector('#dialog');
const toast = document.querySelector('#toast');
const speechStatus = document.querySelector('#speech-status');
const state = {token:'', me:null, demo:false, projects:[], project:null, tab:'overview', catalog:{}, members:[], assets:[], audit:[], payload:{}, recommendations:null, scheduleDay:dateAt(1), history:'', seq:0, locationWatch:null, provider:'food'};
const projectURL = (route) => '/projects/'+state.project.id+route;
const uiLanguage = () => state.me?.language||state.entryLanguage||'en-IN';
const tr = (s) => translate(uiLanguage(),s);
const usesDesktopDictation = () => localStorage.getItem('sonic-voice-input')!=='browser';
const desktopDictationHint = 'Use your Wispr Flow shortcut. Your command sends when you finish.';
const browserRecordingOptions = {audio:{autoGainControl:false}};
const cash = (n) => money(n,state.me?.language);
const dal = (s) => dateLabel(s,state.me?.language);
const tbtn = (label,meta,symbol,theme) => button(tr(label),meta,symbol,theme);
const navbtn = (tab,label) => button(label||tabs()[tab]||words(tab),'data-tab="'+esc(tab)+'"','','small');
const tabs = () => state.me.screens;
const primaryTabs = () => ({worker:['today','providers','overtime','staffing','help'],
  contractor:['overview','roadmap','workers','approvals','providers','budget'],
  engineer:['overview','roadmap','approvals','equipment','reports']}[state.me.role]);
const providerTabs = ['food','purchases','equipment'];
const workerQuestions = [
  ['My work','What should I do today?','plan'], ['My attendance','Am I checked in?','people'],
  ['Meals','What is for lunch?','food'], ['My overtime','Is there overtime today?','time'],
];
const workerConfirmations={check_in:'Attendance marked present',check_out:'Shift ended',
  start_lunch:'Lunch break started',end_lunch:'Lunch break ended'};
const cap = (val) => words(val);
const actionName = (kind) => tr(actionLabels[kind]||cap(kind));
const cmdButton = (kind,label='',params={},theme='') => tbtn(label||actionName(kind),'data-command="'+esc(kind)+'" data-fields="'+esc(JSON.stringify(params))+'"','',theme);
const flash = (message) => {toast.textContent=tr(message); clearTimeout(flash.timer); flash.timer=setTimeout(()=>toast.textContent='',4300);};
const siteClock=value=>value?new Intl.DateTimeFormat(state.me.language,{timeZone:'Asia/Kolkata',hour:'numeric',minute:'2-digit'})
  .format(new Date(/(?:Z|[+-]\d\d:\d\d)$/.test(value)?value:value+'Z')):'—';
const navSymbol={approvals:'plan',providers:'box',workers:'people',calendar:'calendar',
  roadmap:'plan',projects:'building',staffing:'people'};
function success(message){
  flash('✓ '+tr(message));
  speakReply(message);
  document.body.classList.remove('command-confirmed');
  requestAnimationFrame(()=>{document.body.classList.add('command-confirmed');setTimeout(()=>document.body.classList.remove('command-confirmed'),900);});
}

async function api(path, {method='GET',body, blob=false, token=state.token}={}) {
  const response = await fetch(path,{
    method, headers:{...(token?{Authorization:'Bearer '+token}:{}),...(body!==undefined?{'Content-Type':'application/json'}:{})},
    ...(body!==undefined?{body:JSON.stringify(body)}:{})
  });
  if(!response.ok){
    const body = await response.json().catch(()=>({}));
    let message = body.detail;
    if(Array.isArray(message)) message=message.map(x=>tr(cap(String(x.loc.at(-1))))+' · '+tr(x.msg)).join(' · ');
    else if(message && typeof message==='object') message=Object.entries(message.blocks||message)
      .map(([key,value])=>tr(cap(key))+' · '+(Array.isArray(value)?value.map(x=>tr(String(x))).join(', '):JSON.stringify(value))).join(' · ');
    else if(typeof message==='string')message=tr(message);
    throw Object.assign(new Error(message||tr('Request failed')+' ('+response.status+')'),{status:response.status});
  }
  return response.status===204?null:blob?response.blob():response.json();
}

function loginPage(){
  document.documentElement.dataset.role='';
  document.documentElement.lang=uiLanguage();
  const roles=[['contractor','Contractor','Manage the site, crew and approvals','building'],['worker','Worker','Check in, see work and use voice','people'],['engineer','Engineer','Review plans and monitor progress','plan']];
  const languages=[['en-IN','English'],['hi-IN','हिन्दी'],['kn-IN','ಕನ್ನಡ'],['ta-IN','தமிழ்'],['te-IN','తెలుగు']];
  const languageField='<label class="field">Language<select id="entry-language">'+languages.map(([id,label])=>
    '<option value="'+id+'" '+(id===uiLanguage()?'selected':'')+'>'+label+'</option>').join('')+'</select></label>';
  app.innerHTML='<main class="login"><div class="login-image"><div class="brand"><span class="brandmark">'+icon('brand')+'</span>SonicAI</div><h1>Run your site by voice.</h1></div><div class="login-main"><div class="login-panel"><h2>'+ (state.demo?'Choose a preview workspace':'Sign in to SonicAI')+'</h2>'+languageField+(state.demo?roles.map(([id,name,desc,i])=>'<button class="button role-button" data-login="'+id+'">'+icon(i)+'<span><b>'+name+'</b><small>'+desc+'</small></span></button>').join(''):'')+'<form id="token-form" class="form-grid"><label class="field">Workspace access token<input name="token" type="password" required autocomplete="off"></label><button class="button primary" type="submit">Sign in</button><p class="error" role="alert"></p></form>'+button('Create worker profile','data-register','plus')+'</div></div></main>';
}
async function signIn(token){
  const [me,projects,catalog]=await Promise.all([api('/me',{token}),api('/projects',{token}),api('/commands',{token})]);
  stopSpeech();
  stopLocation();
  stopWake();
  const previous=sessionStorage.getItem('sonic-project:'+me.id);
  const project=previous==='none'?null:projects.find(item=>item.id===previous)||projects[0]||null;
  Object.assign(state,{token,me,projects,catalog,project,tab:project?defaultFor(me):'projects',history:'',locationProject:null,
    voiceAnswer:'',provider:me.role==='engineer'?'equipment':'food'});
  document.documentElement.dataset.role=me.role;
  document.documentElement.lang=me.language;
  await load();
}
const defaultFor = (me) => me.role==='worker'?'today':'overview';
async function demoSignIn(role){
  const {token}=await api('/preview/session/'+role,{method:'POST',token:''});
  sessionStorage.setItem('sonic-preview-role',role);
  await signIn(token);
}
async function load(){
  const seq=++state.seq;
  const tab=state.tab;
  if(tab==='staffing'){
    try{
      const [calls,directory]=await Promise.all([api('/staffing'),state.me.role==='contractor'?api('/worker-directory'):[]]);
      if(seq!==state.seq)return;
      state.payload={calls,directory};
    }catch(e){state.payload={error:e.message};}
    render();
    return;
  }
  if(tab==='projects'){
    state.payload={};
    render();
    return;
  }
  if(!state.project||['settings','profile','help'].includes(tab)){
    state.payload={};
    render();
    return;
  }
  try{
    const filter=tab==='history'&&state.history?'?category='+encodeURIComponent(state.history):'';
    const effective=tab==='providers'?state.provider:tab;
    const data=await Promise.all([
      tab==='overview'?api(projectURL('/overview')):tab==='roadmap'?api(projectURL('/roadmap')):
        tab==='approvals'?api(projectURL('/screens/history')):
        ['calendar','workers'].includes(tab)?api(projectURL('/calendar?day='+(state.calendarDay||dateAt()))):
        api(projectURL('/screens/'+effective+filter)),
      (tab==='overview'||tab==='plans')&&state.me.role!=='worker'?api(projectURL('/recommendations?day='+state.scheduleDay)).catch(e=>({error:e.message})):null,
      (tab==='overview'||tab==='equipment')?null:api(projectURL('/screens/equipment')).catch(()=>null),
      state.me.role==='contractor'?api(projectURL('/members')):null,
      tab==='history'?null:api(projectURL('/screens/history')).catch(()=>null)
      , tab==='budget'&&state.me.role==='contractor'?api(projectURL('/screens/salary')):null
    ]);
    if(seq!==state.seq)return;
    const [payload,recommendations,equipment,members,audit,payments]=data;
    state.payload=payload;
    state.recommendations=recommendations;
    state.members=members||[];
    state.assets=tab==='overview'||effective==='equipment'?payload.equipment||[]:equipment?.equipment||[];
    state.audit=audit?.records||(tab==='history'?payload.records:[]);
    state.payments=payments?.records||[];
    render();
  }catch(e){
    if(seq!==state.seq)return;
    state.payload={error:e.message};
    render();
  }
}
async function go(tab,voiceAnswer=''){
  if(!tabs()[tab])return;
  if(state.me.role==='engineer'&&!['overview','approvals','roadmap','equipment','reports','projects','profile','settings','help'].includes(tab))tab='overview';
  if(providerTabs.includes(tab)&&state.me.role!=='engineer'){
    state.provider=tab;
    tab='providers';
  }
  if(tab==='salary')tab='budget';
  if(tab==='settings')tab='profile';
  if(tab==='workers')state.workerFilter='';
  if(state.tab==='help'&&tab!=='help'&&state.aidPhoto){
    URL.revokeObjectURL(state.aidPhoto);
    state.aidPhoto=null;
  }
  state.tab=tab;
  state.voiceAnswer=voiceAnswer;
  state.history='';
  await load();
  if(state.tab===tab)window.scrollTo(0,0);
}
function render(){
  const p=state.project;
  const me=state.me;
  if(!me){loginPage();return}
  const navigation=tabs();
  const title=me.role==='engineer'&&state.tab==='approvals'?'Plan approval':navigation[state.tab]||'Workspace';
  const options=state.projects.map(x=>'<option value="'+esc(x.id)+'" '+(x.id===p?.id?'selected':'')+'>'+esc(x.name)+'</option>').join('');
  const home=['overview','today'].includes(state.tab);
  const rail=['projects',...(p&&navigation.calendar?['calendar']:[]),'profile',...(navigation.staffing?['staffing']:[])];
  app.innerHTML='<div class="app-frame"><header class="glass-top"><button class="brand" data-tab="'+defaultFor(me)+'"><span class="brandmark">'+icon('brand')+'</span>SonicAI</button>'+
    '<nav class="glass-nav" aria-label="Workspace">'+primaryTabs().map(key=>'<button data-tab="'+key+'" '+(key===state.tab?'aria-current="page"':'')+'>'+icon(navIcons[key]||navSymbol[key])+'<span>'+esc(me.role==='engineer'&&key==='approvals'?'Plan approval':navigation[key])+'</span></button>').join('')+'</nav>'+
    '<div class="account-tools">'+button('','data-tab="projects" aria-label="'+esc(navigation.projects)+'"','building','small icon-only')+
    (p&&navigation.calendar?button('','data-tab="calendar" aria-label="Attendance calendar"','calendar','small icon-only'):'')+(state.demo?button('Switch role','data-account','', 'small'):'')+
    '<button class="avatar" data-tab="profile" aria-label="'+esc(navigation.profile)+'">'+esc(initials(me.name))+'</button></div></header>'+
    '<nav class="utility-rail" aria-label="'+esc(tr('Project shortcuts'))+'">'+rail.map(key=>
      '<button data-tab="'+key+'" aria-label="'+esc(tr('Shortcut')+' · '+navigation[key])+'" title="'+esc(navigation[key])+'">'+
      icon(navIcons[key]||navSymbol[key]||'people')+'</button>').join('')+'</nav>'+
    '<main class="page">'+(home?'':'<div class="page-head"><div><h1>'+esc(title)+'</h1><p>'+esc(pageSubtitle())+'</p></div></div>')+
    (home&&p?'<div class="site-meta"><label>'+icon('pin')+'<select id="project-picker" aria-label="'+esc(tr('Project'))+'">'+options+'</select></label><span>'+esc(dal(dateAt()))+' · IST</span></div>':'')+
    (state.voiceAnswer?'<section class="voice-answer" aria-label="'+esc(tr('Answer'))+'">'+
      '<p>'+esc(tr(state.voiceAnswer))+'</p></section>':'')+
    body()+'</main><div class="voice-dock"><div class="voice-capsule">'+
    micButton('dock','data-voice',state.wakeEnabled?'Listening':'Speak')+
    '</div><span class="dock-spark" aria-hidden="true"></span></div></div>';
}
function pageSubtitle(){
  const texts={approvals:'Review plans, attendance, requests and orders from one inbox.',providers:'Food, supplies and machinery in one place.',profile:'View or update your details and language.',plans:'Work plans and scheduling.',reports:'Confirmed site records and printable reports.',history:'Recorded changes and decisions.',attendance:'Shift records and worker availability.',overtime:'Requests, offers and consent.',budget:'Project costs, regular pay and overtime pay.',help:'Emergency contact and equipment safety.'};
  return texts[state.tab]||'';
}
function body(){
  if(['settings','profile'].includes(state.tab))return settings();
  if(state.tab==='help')return help();
  if(state.payload.error)return panel('Unable to load', '<p class="error">'+esc(state.payload.error)+'</p>',button('Retry','data-refresh'));
  if(state.tab==='projects'||(!state.project&&state.tab!=='staffing'))return projectHub();
  if(state.tab==='staffing')return staffingView();
  if(state.tab==='roadmap')return roadmapView();
  if(state.tab==='overview')return overview();
  if(state.tab==='today')return today();
  if(state.tab==='approvals')return approvals();
  if(state.tab==='providers')return providers();
  if(['calendar','workers'].includes(state.tab))return teamView();
  return domain();
}

function overview(){
  const d=state.payload;
  const assets=d.equipment||[];
  const ready=assets.filter(a=>!a.readiness_blocks.length).length;
  const budgetRatio=d.budget_paise?d.committed_paise/d.budget_paise:0;
  const budgetPercent=new Intl.NumberFormat(uiLanguage(),{style:'percent',maximumFractionDigits:2}).format(budgetRatio);
  const cards=[
    ['On-site workforce',d.crew_on_site,'Open shifts','people','workers'],
    ['Equipment ready',ready+' / '+assets.length,(assets.length-ready)+' assets restricted','tool','equipment'],
    ['Budget committed',cash(d.committed_paise),tr('Approved budget')+' '+cash(d.budget_paise)+' · '+budgetPercent,'money','budget'],
    [d.pending_reviews===null?'Verified activities':'Awaiting review',d.pending_reviews??d.progress?.verified,d.pending_reviews===null?'Confirmed work records':'Across site workflows','plan','approvals']
  ];
  const engineer=state.me.role==='engineer';
  const visibleCards=engineer?cards.filter((_,i)=>i!==2):cards;
  const metrics='<div class="metrics column-metrics">'+visibleCards.map(([label,value,hint,symbol,tab])=>{
    const type=engineer?'div':'button';
    return '<'+type+' class="metric" '+(engineer?'':'type="button" data-tab="'+tab+'"')+'><span class="line">'+
      esc(label)+icon(symbol)+'</span><strong>'+esc(value??'—')+'</strong><small>'+esc(hint)+'</small></'+type+'>';
  }).join('')+'</div>';
  const equipmentPanel=panel(tr('Equipment readiness'),fleet(assets,true),engineer?'':navbtn('equipment','View machinery'));
  const details=engineer?equipmentPanel:equipmentPanel+panel('Site records','<div class="actions">'+navbtn('reports','Reports')+navbtn('history','Activity history')+'</div>');
  return dashboard(priorityCard()+metrics,siteBanner()+scheduleCard('Next shift'),details);
}
function micButton(place,action,label='Speak'){
  return '<button type="button" class="mic-orb '+place+'" '+action+'>'+icon('mic')+'<span>'+esc(tr(label))+'</span></button>';
}
function siteBanner(){
  return '<section class="site-banner"><div><p>'+esc(state.me.role==='worker'?'Today at the site':'Project overview')+'</p><h1>'+
    esc(state.project.name)+'</h1><p>'+esc(state.project.site||'Your site workspace')+'</p></div>'+
    (state.me.role!=='engineer'?button('SOS','data-sos','help','sos-button'):'')+'</section>';
}
function dashboard(priorities, main, support){
  return '<div class="dashboard"><div class="dashboard-main">'+main+'</div>'+
    '<div class="dashboard-left">'+priorities+'</div><div class="dashboard-right">'+support+'</div></div>';
}
function priorityCard(){
  const d=state.payload;
  let label='Next step', title, detail, action='', symbol='plan';
  if(state.me.role==='worker'){
    const assignments=d.assignments||[];
    const task=assignments.find(item=>item.status!=='on_hold'&&item.status!=='verified');
    if(d.lunch_active){
      title='Lunch break is active'; detail='Started at '+siteClock(d.lunch_started);
      action=cmdButton('end_lunch','End lunch',{},'small primary'); symbol='time';
    }else if(d.project_status==='suspended'||['completed','incomplete'].includes(d.project_status)){
      title='Project '+cap(d.project_status).toLowerCase(); detail='Check with your contractor before starting work.';
    }else if(!d.checked_in){
      title='Check in for your shift'; detail='Confirm your arrival to mark yourself present.';
      action=cmdButton('check_in','Mark present',{},'small primary'); symbol='people';
    }else if(task){
      title=task.title||task.data.task||eventTitle(task);
      detail=task.data.start_minute===undefined?'Ask your contractor to confirm the start time.':
        time(task.data.start_minute)+'–'+time(task.data.end_minute)+' · Site time';
    }else if(assignments.some(item=>item.status==='on_hold')){
      label='Safety hold'; title='Assigned work needs clearance'; detail='Wait for the contractor to resolve the hold.'; symbol='tool';
    }else{
      title='No upcoming work recorded'; detail='Check today’s work for updates.';
    }
  }else{
    const rec=state.recommendations;
    const engineer=state.me.role==='engineer';
    if(rec?.equipment_blocked_activities){
      label='Safety review';
      title=rec.equipment_blocked_activities+(rec.equipment_blocked_activities===1?' activity on hold':' activities on hold');
      const first=rec.blocked.find(item=>Object.keys(item.blocks.equipment).length||item.blocks.qualified_operator_required?.length);
      detail=first?first.title+' · '+blockedReason(first.blocks):'Equipment or operator clearance is required.';
      if(!engineer)action=navbtn('plans','Review work plan');
      symbol='tool';
    }else if(d.pending_reviews){
      title=d.pending_reviews+' awaiting review'; detail='Open Approvals to see the pending items.';
      action=navbtn('approvals','Open approvals');
    }else if(rec?.proposed?.length){
      title=rec.proposed[0].title; detail=dal(rec.day)+' · '+time(rec.proposed[0].start_minute);
      if(!engineer)action=navbtn('plans','Review work plan');
    }else{
      title='No work recommendation yet'; detail='Recommendations appear when a plan has eligible activities.';
    }
  }
  return '<aside class="priority-card"><span>'+icon(symbol)+esc(label)+'</span><h2>'+esc(title)+
    '</h2><p>'+esc(detail)+'</p>'+(action?'<div class="actions">'+action+'</div>':'')+'</aside>';
}
function fleet(assets,compact=false){
  if(!assets.length)return empty('No equipment registered.');
  if(compact)return assets.map(asset=>row(asset.name,asset.readiness_blocks.join(' · ')||asset.tag,
    status(tr(asset.availability==='available'&&asset.readiness_blocks.length?'On hold':cap(asset.availability)),
      asset.readiness_blocks.length?'warn':''))).join('');
  return '<div class="table-wrap"><table><thead><tr><th>Asset</th><th>Status</th><th>Readiness</th></tr></thead><tbody>'+
    assets.map(asset=>'<tr><td><strong>'+esc(asset.name)+'</strong><small>'+esc(asset.tag)+' · '+esc(asset.category)+'</small></td><td>'+
      status(tr(asset.availability==='available'&&asset.readiness_blocks.length?'On hold':cap(asset.availability)),asset.readiness_blocks.length?'warn':'')+'</td><td>'+esc(asset.readiness_blocks.join(' · ')||tr('Ready'))+'</td></tr>').join('')+'</tbody></table></div>';
}
function scheduleCard(title){
  const s=state.recommendations;
  let content='';
  if(!s||s.error)content=empty(s?.error||'No recommended work yet.');
  else{
    const proposed=s.proposed.map(task=>row(task.title,time(task.start_minute)+'–'+time(task.end_minute),
      state.catalog.allocate_activity?cmdButton('allocate_activity','Confirm',{target:task.activity,day:s.day,start_minute:task.start_minute},'small'):status('Proposed','neutral'))).join('');
    const blocked=s.blocked.map(task=>row(task.title,blockedReason(task.blocks),status(tr('On hold'),'warn'))).join('');
    const committed=s.committed.map(task=>row(task.title,time(task.start_minute)+'–'+time(task.end_minute)+(task.requires_review?' · '+blockedReason(task.blocks):''),status(task.requires_review?tr('On hold'):'Allocated',task.requires_review?'warn':''))).join('');
    const deferred=s.deferred.map(task=>row(task.title,task.reason,status('Deferred','neutral'))).join('');
    content=(s.equipment_blocked_activities?'<p class="notice">'+s.equipment_blocked_activities+' '+(s.equipment_blocked_activities===1?'activity needs':'activities need')+' equipment or operator clearance.</p>':'')+
      (proposed+committed+blocked+deferred||empty('No eligible activities on this date.'));
  }
  const datePicker='<input class="schedule-day" aria-label="Planning date" type="date" min="'+dateAt()+'" value="'+esc(state.scheduleDay)+'">';
  return panel(title,content,state.tab==='plans'?datePicker:state.me.role==='engineer'?navbtn('roadmap'):navbtn('plans','Work plan'),dal(state.scheduleDay));
}
function blockedReason(b){
  if(!b)return 'Review required';
  return [...Object.values(b.equipment||{}).flat(),b.qualified_operator_required?.length&&'Qualified operator required',
    (b.workers_unavailable?.length||Number(b.workers_unavailable))&&'Crew unavailable',b.predecessors_unverified?.length&&'Predecessor unverified',
    Object.keys(b.material_shortfall||{}).length&&'Material shortage'].filter(Boolean).join(' · ')||'Review required';
}
function today(){
  const d=state.payload;
  const shift=d.checked_in?'check_out':'check_in';
  const a=state.locationWatch!==null?button('Stop sharing','data-stop-location','pin'):tbtn('Share location','data-share-location','pin');
  const lunch=d.lunch_active?'end_lunch':'start_lunch';
  const shiftPanel=panel('Shift & breaks','<div class="row"><div><b>Site time</b><p data-site-clock>'+esc(siteClock(d.site_time))+'</p></div>'+
    status(d.lunch_active?'On lunch':d.checked_in?'Present':'Off shift',d.checked_in?'':'neutral')+'</div>'+
    row('Check-in',siteClock(d.clock_in))+
    row('Lunch',d.lunch_active?'Started at '+siteClock(d.lunch_started):'Record lunch when your break starts.',
      d.checked_in?cmdButton(lunch,d.lunch_active?'End lunch':'Start lunch',{},'small'):'')+
    '<div class="actions">'+cmdButton(shift,'',{},'primary')+(d.checked_in?a:'')+'</div>');
  const assignments=panel('Today’s work',d.assignments?.map(x=>'<div class="work-entry"><span class="work-marker">'+icon('plan')+'</span>'+
    row(x.title||x.data.task||eventTitle(x),x.data.start_minute!==undefined?time(x.data.start_minute)+'–'+time(x.data.end_minute):'Time to be confirmed',x.status?status(cap(x.status),x.status==='on_hold'?'warn':''):'' )+'</div>').join('')||empty('No work assigned for this day.'),navbtn('calendar','Calendar'),dal(d.day));
  const quick='<section class="worker-questions" aria-label="'+esc(tr('Quick answers'))+'">'+
    workerQuestions.map(([label,query,symbol])=>tbtn(label,'data-question="'+esc(query)+'"',symbol,'worker-question')).join('')+'</section>';
  return quick+dashboard(priorityCard(),siteBanner()+assignments,shiftPanel);
}

function recordDetails(data){
  return '<dl>'+Object.entries(data).filter(([,v])=>v!==null&&v!==undefined).map(([key,value])=>
    '<dt>'+esc(cap(key))+'</dt><dd>'+esc(formatField(key,value))+'</dd>').join('')+'</dl>';
}
function formatField(key,value){
  if(key.endsWith('_paise')&&typeof value==='number')return cash(value);
  if(key.endsWith('_minute')&&typeof value==='number')return time(value);
  if(typeof value==='boolean')return value?'Yes':'No';
  if(Array.isArray(value))return value.map(x=>typeof x==='object'?JSON.stringify(x):friendly(x)).join(', ')||'—';
  if(typeof value==='object')return Object.entries(value).map(([k,v])=>friendly(k)+': '+friendly(v)).join(' · ')||'—';
  if(typeof value==='string'&&/^\d{4}-\d{2}-\d{2}$/.test(value))return dal(value);
  return friendly(value);
}
function friendly(value){
  return state.members.find(x=>x.id===value)?.name||state.assets.find(x=>x.id===value)?.name||
    (state.audit.find(x=>x.id===value)?.data?.title)||value;
}
const relatedActions={
 draft_plan:['sign_off_plan','decide_plan','add_activity'],check_in:['decide_attendance'],
 select_meal:['decide_meal'],request_overtime:['decide_overtime_request'],offer_overtime:['respond_overtime'],
 draft_purchase:['decide_purchase','record_arrival'],approve_meal_batch:['update_meal_batch'],
 allocate_activity:['verify_activity','cancel_allocation'],book_equipment:['cancel_equipment_booking'],
 assign_work:['verify_work']
};
function approvals(){
  const engineer=state.me.role==='engineer';
  const records=state.payload.records||[];
  const categories={draft_plan:[engineer?'sign_off_plan':'decide_plan','Work plan'],
    check_in:['decide_attendance','Attendance'],select_meal:['decide_meal','Food'],
    request_overtime:['decide_overtime_request','Overtime'],draft_purchase:['decide_purchase','Purchase']};
  const pending=records.filter(item=>{
    const review=categories[item.kind];
    if(!review||!state.catalog[review[0]]||records.some(e=>e.kind===review[0]&&e.data.target===item.id))return false;
    if(engineer&&(item.data.requires_engineer_signoff===false||records.some(e=>e.kind==='decide_plan'&&e.data.target===item.id)))return false;
    if(item.kind==='check_in')return records.some(e=>e.kind==='check_out'&&e.data.target===item.id);
    if(item.kind==='select_meal')return !records.some(e=>['select_meal','decline_meal'].includes(e.kind)&&
      e.actor===item.actor&&e.data.day===item.data.day&&records.indexOf(e)>records.indexOf(item));
    return true;
  }).reverse();
  const list=pending.map(item=>{
    const [command,category]=categories[item.kind];
    const {title,item:material,choice,day}=item.data;
    const needsSignoff=!engineer&&item.kind==='draft_plan'&&item.data.requires_engineer_signoff&&
      !records.some(e=>e.kind==='sign_off_plan'&&e.data.target===item.id&&e.data.accept);
    return row(title||material||choice||friendly(item.actor),category+(day?' · '+dal(day):' · '+dal(item.created)),
      (needsSignoff?status('Awaiting sign-off','warn'):'')+cmdButton(command,'Review',{target:item.id},'small'));
  }).join('');
  return panel(engineer?'Plans awaiting sign-off':'Pending review',list||empty(engineer?'No plans are waiting for your sign-off.':'You’re all caught up.'),
    !engineer&&state.catalog.draft_plan?cmdButton('draft_plan','New plan',{},'small'):'');
}
function providers(){
  const labels={food:tabs().food||'Food',purchases:tr('Item suppliers'),equipment:'Machinery'};
  return '<div class="providers-layout"><nav class="segments" aria-label="Provider categories">'+providerTabs.filter(k=>tabs()[k]).map(k=>
    '<button data-provider="'+k+'" aria-pressed="'+(k===state.provider)+'">'+icon(navIcons[k])+esc(labels[k])+'</button>').join('')+
    '</nav>'+providerPrices()+domain(state.provider)+'</div>';
}
function providerPrices(){
  const key=state.provider;
  if(key==='equipment'){
    const rented=state.assets.filter(asset=>asset.rental);
    return panel('Rental rates',rented.map(asset=>row(asset.name,dal(asset.rental.return_by),
      status(cash(asset.rental.rate_paise)+' / '+tr(cap(asset.rental.unit)),'neutral'))).join('')||
      empty('No rental rates recorded.'));
  }
  const quotes=state.payload.provider_rates||[];
  const action=state.catalog.record_provider_rate?cmdButton('record_provider_rate','Save provider rate',
    {category:key==='food'?'food':'items',...(key==='food'?{unit:'meal'}:{})},'small'):'';
  const lines=quotes.map(quote=>{
    const rate=quote.data;
    return row(rate.item,rate.provider+' · '+tr('Valid through')+' '+dal(rate.valid_through),
      status(cash(rate.unit_paise)+' / '+rate.unit,'neutral')+
      (key==='purchases'&&state.catalog.draft_purchase?cmdButton('draft_purchase','Draft order',{rate:quote.id},'small'):''));
  }).join('');
  return panel('Provider rates',lines||empty('No current provider rates.'),action);
}
function teamView(){
  const d=state.payload;
  const workers=d.workers||[];
  const all=d.shifts||[];
  const selected=workers.find(worker=>worker.id===state.workerFilter);
  const shifts=selected?all.filter(s=>s.worker===selected.id):all;
  const day=state.calendarDay||dateAt();
  const [year,month]=day.split('-').map(Number);
  const count=new Date(Date.UTC(year,month,0)).getUTCDate();
  const offset=(new Date(Date.UTC(year,month-1,1)).getUTCDay()+6)%7;
  const filter='<label class="field">Worker<select id="worker-filter"><option value="">All workers</option>'+
    workers.map(w=>'<option value="'+esc(w.id)+'" '+(selected?.id===w.id?'selected':'')+'>'+esc(w.name)+'</option>').join('')+'</select></label>';
  const dayPicker='<label class="field">Date<input type="date" id="calendar-day" value="'+esc(day)+'"></label>';
  const calendar='<div class="attendance-grid">'+['Mon','Tue','Wed','Thu','Fri','Sat','Sun'].map(x=>'<span>'+x+'</span>').join('')+
    '<i></i>'.repeat(offset)+Array.from({length:count},(_,i)=>{
      const label=d.month+'-'+String(i+1).padStart(2,'0');
      const n=new Set(shifts.filter(s=>s.day===label).map(s=>s.worker)).size;
      return '<button class="'+(label===day?'picked':'')+'" '+(label===day?'aria-current="date" ':'')+'data-calendar-date="'+label+
        '" aria-label="'+esc(label+(n?' · '+n+' present':''))+'">'+(i+1)+(n?'<small>'+n+' present</small>':'')+'</button>';
    }).join('')+'</div>';
  const summary=shifts.filter(s=>s.day===day).map(s=>{
    const worker=workers.find(w=>w.id===s.worker);
    return row(worker?.name||'Worker',siteClock(s.start)+'–'+siteClock(s.end)+(s.breaks.length?' · Lunch '+s.breaks.map(b=>siteClock(b.start)+'–'+siteClock(b.end)).join(', '):''),
      status(s.approval===true?'Approved':s.approval===false?'Rejected':s.end?'Awaiting review':'Present',s.approval===false?'warn':''));
  }).join('');
  const presence=w=>new Set(all.filter(s=>s.worker===w.id).map(s=>s.day)).size;
  const roster=workers.map(w=>'<button class="worker-card" data-worker="'+esc(w.id)+'"><span class="avatar">'+esc(initials(w.name))+
    '</span><span><strong>'+esc(w.name)+'</strong><small>'+esc([w.trade,w.region].filter(Boolean).join(' · ')||tr('Worker'))+
    '</small></span>'+status(presence(w)+' '+tr('days present'),'neutral')+'</button>').join('');
  if(state.tab==='workers'&&!selected)return panel('Worker details','<div class="worker-roster">'+
    (roster||empty('No workers assigned.'))+'</div>',navbtn('staffing','Find workers'));
  const workerDetails=selected?panel(selected.name,row('Trade',selected.trade||'—')+
    row('Region',selected.region||'—')+row('Days present',String(presence(selected))),
    state.tab==='workers'?button('All workers','data-worker=""','people','small'):''):'';
  return '<div class="grid"><div>'+panel('Attendance calendar',(state.me.role==='contractor'?filter:'')+calendar,dayPicker)+'</div>'+
    '<div class="stack">'+workerDetails+
    panel('Shifts · '+dal(day),summary||empty('No attendance recorded.'))+'</div></div>';
}
function projectHub(){
  const cards=state.projects.map(project=>'<button class="worker-card" data-project="'+esc(project.id)+'"><span class="avatar">'+
    icon('building')+'</span><span><strong>'+esc(project.name)+'</strong><small>'+esc(project.site)+'</small></span></button>').join('');
  const create=state.me.role==='contractor'?button('New project','data-create','plus','primary'):'';
  const leave=state.project?button('Leave current project','data-leave','','small'):'';
  return '<div class="stack">'+panel('Projects','<div class="worker-roster">'+(cards||empty('No projects assigned.'))+
    '</div><div class="actions hub-actions">'+leave+(state.me.role!=='engineer'?navbtn('staffing','Staffing'):'')+'</div>',create)+'</div>';
}
function staffingView(){
  const {directory=[],calls=[]}=state.payload;
  const contractor=state.me.role==='contractor';
  const people=directory.map(w=>row(w.name,[w.trade,w.region].filter(Boolean).join(' · '),
    button('View profile','data-candidate="'+esc(w.id)+'"','','small'))).join('');
  const openCalls=calls.map(call=>panel(call.title,'<p>'+esc(call.description)+'</p>'+
    row(call.trade,call.project_name+' · '+call.site+' · '+dal(call.starts_on),status(String(call.openings)+' '+tr('openings'),'neutral'))+
    (contractor?(call.applicants||[]).map(w=>row(w.name,w.trade,
      button('View profile','data-candidate="'+esc(w.id)+'" data-call="'+esc(call.id)+'"','','small'))).join(''):''),
    contractor?(call.open?button('Close call','data-close-call="'+esc(call.id)+'"','','small'):status(tr('Closed'),'neutral')):
      (call.interested?status(tr('Interest sent')):button('Express interest','data-interest="'+esc(call.id)+'"','','small primary')))).join('');
  return '<div class="stack">'+(contractor?panel('Worker directory',people||empty('No workers have listed a profile.')):'')+
    panel('Staffing calls',openCalls||empty('No staffing calls yet.'),
      contractor&&state.project?button('Publish staffing call','data-publish-call','plus','primary'):'')+'</div>';
}
async function leaveCurrentProject(){
  stopLocation();
  state.project=null;
  sessionStorage.setItem('sonic-project:'+state.me.id,'none');
  await go('projects');
}
function selectProject(project){
  state.voiceAnswer='';
  stopLocation();
  state.project=project;
  sessionStorage.setItem('sonic-project:'+state.me.id,project?.id||'none');
}
async function chooseProjectByName(name){
  const match=state.projects.filter(project=>project.name.trim().toLocaleLowerCase(uiLanguage())===
    name.trim().toLocaleLowerCase(uiLanguage()));
  if(match.length!==1){
    flash('Choose a project from your project list.');
    await go('projects');
    return;
  }
  selectProject(match[0]);
  await go(defaultFor(state.me));
}
function showCandidate(id,callId){
  const call=state.payload.calls?.find(item=>item.id===callId);
  const worker=(call?call.applicants:state.payload.directory)?.find(item=>item.id===id);
  if(!worker)return;
  const projectId=call?.project||state.project?.id;
  showDialog(worker.name,row('Trade',worker.trade||'—')+row('Region',worker.region||'—')+
    (projectId?button('Add to project','data-add-candidate="'+esc(id)+'" data-project-id="'+esc(projectId)+'"','people','primary'):
      '<p class="muted">'+esc(tr('Open or create a project to add this worker.'))+'</p>'));
}
function publishCall(){
  const schema={required:['title','trade','starts_on','openings','description'],properties:{title:{type:'string',maxLength:120},
    trade:{type:'string',maxLength:120},starts_on:{type:'string',format:'date'},openings:{type:'integer',minimum:1,maximum:1000},
    description:{type:'string',maxLength:500}}};
  formDialog('Publish staffing call',schema,{},'',async data=>{
    await api(projectURL('/staffing'),{method:'POST',body:data});
    dialog.close();
    success('Staffing call published');
    await go('staffing');
  });
}
const dayIndex=value=>Math.round(Date.parse(value+'T00:00:00Z')/86400000);
function roadmapTimeline(items){
  const first=Math.min(...items.map(item=>dayIndex(item.starts_on)));
  const last=Math.max(...items.map(item=>dayIndex(item.ends_on)));
  const span=last-first+1;
  return '<div class="roadmap-timeline">'+items.map(item=>{
    const start=dayIndex(item.starts_on),end=dayIndex(item.ends_on);
    const range=dal(item.starts_on)+(item.starts_on===item.ends_on?'':' – '+dal(item.ends_on));
    return '<div class="roadmap-step"><div><strong>'+esc(item.title)+'</strong><small>'+esc(range)+'</small></div>'+
      '<div class="roadmap-track" aria-hidden="true"><span style="left:'+((start-first)*100/span)+'%;width:'+((end-start+1)*100/span)+'%"></span></div>'+
      (item.status?status(tr(cap(item.status)),'neutral'):'')+'</div>';
  }).join('')+'</div>';
}
function roadmapView(){
  const d=state.payload;
  const engineer=state.me.role==='engineer';
  const responses=new Map((d.engineering||[]).filter(e=>e.kind==='submit_engineering_roadmap').map(e=>[e.data.target,e]));
  const engineering=(d.engineering||[]).filter(e=>e.kind==='request_engineering_roadmap').slice().reverse().map(request=>{
    const response=responses.get(request.id);
    return panel(request.data.title,'<p class="muted">'+esc(request.data.description)+'</p>'+
      (response?'<h3 class="section-title">'+esc(response.data.title)+'</h3>'+roadmapTimeline(response.data.milestones)+
        '<h3 class="section-title">'+esc(tr('Required items'))+'</h3><ul>'+response.data.required_items.map(item=>'<li>'+esc(item)+'</li>').join('')+'</ul>':
        '<p class="notice">'+esc(tr('Awaiting engineer submission'))+'</p>'),
      !response&&engineer?button('Submit roadmap','data-engineering="'+esc(request.id)+'"','plan','small primary'):'');
  }).join('');
  const planned=(d.plans||[]).map(plan=>{
    const items=plan.activities.map(a=>({...a,starts_on:a.day,ends_on:a.day}));
    return panel(plan.title,items.length?roadmapTimeline(items):empty('No dated activities yet.'),status(tr(cap(plan.status)),'neutral'));
  }).join('');
  const activities=(d.plans||[]).filter(plan=>plan.status==='approved').flatMap(plan=>plan.activities);
  const verified=activities.filter(item=>item.status==='verified').length;
  const pct=activities.length?Math.round(100*verified/activities.length):0;
  const progress='<div class="roadmap-summary"><strong>'+new Intl.NumberFormat(uiLanguage()).format(pct)+'%</strong>'+
    '<div><b>'+esc(tr('Verified progress'))+'</b><p class="muted">'+esc(String(verified)+' / '+activities.length+' '+tr('approved activities'))+'</p>'+
    '<div class="progress" role="progressbar" aria-label="'+esc(tr('Verified progress'))+'" aria-valuenow="'+pct+'"><span style="width:'+pct+'%"></span></div></div></div>';
  const documents=(d.documents||[]).map(doc=>row(doc.name,new Intl.NumberFormat(uiLanguage(),{maximumFractionDigits:1}).format(doc.size/1024)+' KB',
    button('Download','data-document="'+esc(doc.id)+'" data-filename="'+esc(doc.name)+'"','','small'))).join('');
  const upload=engineer?'':'<form id="document-form" class="form-grid"><label class="button document-picker" for="document-files">'+esc(tr('Choose documents'))+'</label>'+
    '<input class="document-input" id="document-files" name="document" type="file" multiple accept=".pdf,.png,.jpg,.jpeg,.docx,.xlsx,.csv,.txt,.dwg,.dxf,.ifc,.zip" required>'+
    '<p id="document-selection" class="muted small">'+esc(tr('No documents selected'))+'</p>'+
    '<button type="submit" class="button primary">'+esc(tr('Upload'))+'</button><p class="error" role="alert"></p></form>';
  return '<div class="grid"><div class="stack">'+panel('Engineering requests',engineering||empty('No roadmap requests yet.'),
    engineer?'':cmdButton('request_engineering_roadmap','Request roadmap',{},'small primary'))+
    panel('Site plan timeline',progress+(planned||empty('No plans are available.')))+'</div><div>'+panel('Project documents',documents+upload)+'</div></div>';
}
function submitEngineering(id){
  showDialog('Submit roadmap','<form id="engineering-form" class="form-grid"><label class="field">Title<input name="title" required maxlength="120"></label>'+
    '<label class="field">Required items<textarea name="items" required></textarea><small>One entry per line</small></label>'+
    '<div id="milestone-fields" class="stack"></div><div class="actions">'+button('Add milestone','data-new-milestone','plus','small')+
    '<button type="submit" class="button primary">'+esc(tr('Submit roadmap'))+'</button></div><p class="error" role="alert"></p></form>');
  appendMilestone();
  const form=dialog.querySelector('form');
  const request_id=crypto.randomUUID();
  form.addEventListener('submit',async e=>{
    e.preventDefault();
    await withForm(form,async()=>{
      const milestones=Array.from(form.querySelectorAll('.milestone-fields'),fields=>({
        title:fields.querySelector('[data-milestone-title]').value.trim(),
        starts_on:fields.querySelector('[data-milestone-start]').value,ends_on:fields.querySelector('[data-milestone-end]').value,
      }));
      await api(projectURL('/commands'),{method:'POST',body:{kind:'submit_engineering_roadmap',request_id,confirmed:true,
        data:{target:id,title:form.elements.title.value.trim(),required_items:form.elements.items.value.split('\n').map(x=>x.trim()).filter(Boolean),milestones}}});
      dialog.close();success('Roadmap submitted');await load();
    });
  });
}
function appendMilestone(){
  const fields=document.querySelector('#milestone-fields');
  if(!fields||fields.children.length>=24)return;
  fields.insertAdjacentHTML('beforeend','<div class="milestone-fields"><label class="field">Milestone<input data-milestone-title required maxlength="120"></label>'+
    '<label class="field">Start date<input data-milestone-start type="date" required></label>'+
    '<label class="field">End date<input data-milestone-end type="date" required></label></div>');
}
function domain(key=state.tab){
  const d=state.payload;
  const records=d.records||[];
  const cards=[];
  if(key==='equipment')cards.push(panel(tr('Equipment readiness'),fleet(d.equipment||[])));
  if(key==='plans')cards.push(scheduleCard('Work recommendations'));
  if(key==='budget'){
    const balance=d.budget_paise-d.committed_paise;
    cards.push(budgetCharts(d,balance));
    if(state.me.role==='contractor'){
      const payments=state.payments||[];
      for(const type of ['regular','overtime']){
        const entries=payments.filter(e=>(e.data.pay_type||'regular')===type);
        cards.push(panel(type==='regular'?'Regular pay':'Overtime pay',
          entries.slice().reverse().map(e=>row(String(friendly(e.data.worker)),e.data.external_reference,status(cash(e.data.amount_paise),'neutral'))).join('')||empty('No payments recorded.'),
          cmdButton('record_payment','Record payment',{pay_type:type},'small'),
          cash(entries.reduce((total,e)=>total+e.data.amount_paise,0))+' recorded'));
      }
      for(const [category,label] of [['lunch','Lunch costs'],['medical','Medical treatment costs']]){
        const entries=records.filter(e=>e.kind==='record_site_expense'&&e.data.category===category);
        const linked=category==='lunch'?d.provider_meals_paise||0:0;
        const linkedLine=category==='lunch'?row('Priced meal batches','Automatically calculated from provider rates',status(cash(linked),'neutral')):'';
        cards.push(panel(label,linkedLine+(entries.slice().reverse().map(e=>row(e.data.external_reference,dal(e.created),status(cash(e.data.amount_paise),'neutral'))).join('')||empty('No separate expenses recorded.')),
          cmdButton('record_site_expense','Record expense',{category},'small'),
          cash(linked+entries.reduce((total,e)=>total+e.data.amount_paise,0))+' recorded'));
      }
    }
    return '<div class="stack">'+cards.join('')+'</div>';
  }
  if(key==='history'){
    const categories=Object.entries(tabs()).filter(([k])=>!['overview','history','settings','help'].includes(k));
    cards.push(panel(tr('Activity history'),'<label class="field">Category<select id="history-category"><option value="">All categories</option>'+categories.map(([k,v])=>'<option value="'+k+'" '+(k===state.history?'selected':'')+'>'+esc(v)+'</option>').join('')+'</select></label>'));
  }
  const actions=Object.entries(state.catalog).filter(([kind,x])=>x.screen===key && kind!=='update_equipment');
  if(actions.length&&key!=='history'){
    const priority={equipment:['register_equipment','inspect_equipment','set_equipment_status','report_equipment_fault'],
      reports:['request_report','verify_activity'],plans:['draft_plan','add_activity','assign_work'],food:['select_meal','decline_meal','approve_meal_batch'],
      overtime:['request_overtime','offer_overtime'],purchases:['draft_purchase','record_material']};
    const primary=(priority[key]||[]).filter(k=>state.catalog[k]);
    const primaryHTML=primary.map(k=>cmdButton(k,'',k==='request_report'?{day:dateAt()}:{}, k===primary[0]?'primary':'')).join('');
    const more=actions.filter(([kind])=>!primary.includes(kind)).map(([kind])=>cmdButton(kind)).join('');
    const wisprReport=key==='reports'&&state.catalog.request_report?
      tbtn('Import Notetaker transcript','data-wispr data-report-import','report'):'';
    cards.push(panel('Actions','<div class="actions">'+primaryHTML+wisprReport+'</div>'+(more?'<details class="command-menu" '+(!primary.length?'open':'')+'><summary>Available actions</summary><div class="actions">'+more+'</div></details>':'')));
  }
  if(key==='equipment'&&state.catalog.set_equipment_status&&d.equipment?.length)
    cards.push(panel('Asset actions',d.equipment.map(asset=>row(asset.name,asset.tag,
      cmdButton('set_equipment_status','Update',{asset:asset.id,location:asset.location},'small')+
      cmdButton('inspect_equipment','Inspect',{asset:asset.id},'small'))).join('')));
  const keyStatus={...d.meal_statuses,...d.overtime_statuses};
  const visibleRows=records.slice().reverse().map(e=>{
    const data=e.data;
    const label=e.kind==='request_report'?('Daily site report · '+dal(data.day)):(data.title||data.task||data.name||data.choice||data.item||eventTitle(e));
    const details= (keyStatus[e.id]?status(cap(keyStatus[e.id]),['pending','expired','rejected'].includes(keyStatus[e.id])?'warn':''):'')+
      (e.kind==='request_report'?button('Open report','data-report="'+esc(e.id)+'"','report','small'):'');
    const contextual=key==='history'?'':(relatedActions[e.kind]||[]).filter(k=>state.catalog[k]&&
      !records.some(r=>r.kind===k&&(r.data.target===e.id||r.data.assignment===e.id))&&
      (k!=='decide_attendance'||records.some(r=>r.kind==='check_out'&&r.data.target===e.id)))
      .map(kind=>cmdButton(kind,'',kind==='add_activity'?{plan:e.id}:kind==='verify_work'?{assignment:e.id}:{target:e.id},'small')).join('');
    return '<article class="row"><div><b>'+esc(label)+'</b><p>'+esc(eventTitle(e)+' · '+dal(e.created))+'</p>'+
      '<details class="entry-details"><summary>Details</summary>'+recordDetails(data)+'</details></div><div class="actions">'+details+contextual+'</div></article>';
  }).join('');
  cards.push(panel(key==='history'?'Records':(tabs()[key]||cap(key))+' records',visibleRows||empty()));
  return '<div class="stack">'+cards.join('')+'</div>';
}

function budgetCharts(data,balance){
  const committed=data.committed_paise;
  const approved=data.budget_paise;
  const ratio=approved?committed/approved:0;
  const formatted=new Intl.NumberFormat(uiLanguage(),{style:'percent',maximumFractionDigits:2}).format(ratio);
  const percent=Math.max(0,Math.min(100,ratio*100));
  const overview='<div class="budget-summary"><div class="budget-donut" style="--committed:'+percent+'%" aria-hidden="true">'+
    '<div><strong>'+esc(formatted)+'</strong><small>'+esc(tr('Committed'))+'</small></div></div><div class="budget-values">'+
    row('Approved budget',cash(approved))+row('Recorded and committed',cash(committed))+
    row('Uncommitted balance',cash(balance))+'</div></div>';
  const labels={materials:'Materials',regular_pay:'Regular pay',overtime_pay:'Overtime pay',lunch:'Lunch costs',
    medical:'Medical treatment costs',equipment:'Equipment'};
  const breakdown=Object.entries(data.breakdown||{});
  const max=Math.max(1,...breakdown.map(([,amount])=>amount));
  const bars=breakdown.map(([key,amount])=>'<div class="cost-bar"><div><b>'+esc(tr(labels[key]||cap(key)))+
    '</b><span>'+esc(cash(amount))+'</span></div><div class="cost-track" aria-hidden="true">'+
    '<span style="width:'+(100*amount/max)+'%"></span></div></div>').join('');
  return '<div class="grid budget-charts">'+panel('Project budget',overview)+
    (breakdown.length?panel('Cost breakdown',bars,'','Commitments grouped by category'):'')+'</div>';
}
function settings(){
  const options=[['en-IN','English'],['hi-IN','हिन्दी'],['kn-IN','ಕನ್ನಡ'],['ta-IN','தமிழ்'],['te-IN','తెలుగు']];
  document.documentElement.lang=state.me.language;
  return '<div class="stack">'+panel(state.me.name,row(cap(state.me.role),state.me.trade||'')+
    (state.me.region?row('Region',state.me.region):'')+row('Profile ID',state.me.id),
    button('Edit profile','data-edit-profile','people','small'))+
    panel(tr('Language'),row(options.find(([id])=>id===state.me.language)?.[1]||state.me.language,''),
    button('Change language','data-edit-profile','','small'))+
    (state.me.role==='contractor'?panel('Project access','<p class="muted small">Create a new project or add a provisioned worker or engineer to the current project.</p><div class="actions">'+button('New project','data-create','plus')+(state.project?button('Add member','data-member','people'):'')+'</div>'):'')+
    (state.me.role==='worker'?panel('Worker directory',row(state.me.directory_listed?'Profile is listed':'Profile is private',
      'Share your name, trade and region with contractors who are looking for workers.',
      button(state.me.directory_listed?'Hide profile':'List profile','data-directory-toggle','','small'))):'')+
    panel('Voice and playback',row('Voice input',usesDesktopDictation()?'Wispr Flow desktop':'Browser microphone',
      tbtn(usesDesktopDictation()?'Use browser microphone':'Use Wispr Flow desktop','data-voice-input','','small'))+
      row('Spoken replies','Play confirmations with a device voice or the configured speech service.',
      button(audioRepliesEnabled()?'Turn off spoken replies':'Turn on spoken replies','data-audio-replies','','small')))+
    panel('Wispr Flow MCP',row('Notetaker','Connect your account to search meeting notes from this browser.',
      button('Manage connection','data-wispr','','small')))+
    panel('Account',row(state.me.name,cap(state.me.role),button(state.demo?'Switch preview role':'Sign out','data-account')))+'</div>';
}
async function wisprDialog(query='',report=false){
  const integration=await api('/integrations/wispr');
  const body=integration.connected?
    '<p class="notice">Wispr Flow MCP connected.</p><form id="wispr-search" class="form-grid">'+
    '<label class="field">Search meetings<input name="query" maxlength="120" required autocomplete="off"></label>'+
    '<div class="actions"><button type="submit" class="button primary">Search</button>'+
    button('Disconnect Wispr Flow','data-wispr-disconnect')+'</div><p class="error" role="alert"></p>'+
    '<div id="wispr-summary" role="status"></div><div id="wispr-meetings" class="stack"></div>'+
    '<pre id="wispr-results" class="wispr-results" hidden></pre></form>':
    '<p class="muted small">'+(integration.enabled?'Wispr Flow grants account-wide read access to available Notetaker content.':
      'Wispr Flow needs a configured callback URL.')+'</p>'+
    (integration.enabled?'<div class="actions">'+button('Connect Wispr Flow','data-wispr-connect','','primary')+'</div>':'');
  showDialog(report?tr('Import Notetaker transcript'):'Wispr Flow MCP',body);
  const connect=dialog.querySelector('[data-wispr-connect]');
  if(connect){connect.dataset.query=query;if(report)connect.dataset.reportImport='';}
  const form=dialog.querySelector('#wispr-search');
  if(report&&form)form.dataset.reportImport='';
  if(query&&integration.connected){
    form.elements.query.value=query;
    await searchWisprMeetings(form);
  }else if(query)speakReply('Connect Wispr Flow before searching meetings.');
}
async function searchWisprMeetings(form){
  await withForm(form,async()=>{
    const output=form.querySelector('#wispr-results');
    const summary=form.querySelector('#wispr-summary');
    const list=form.querySelector('#wispr-meetings');
    output.hidden=true;
    summary.replaceChildren();
    list.replaceChildren();
    try{
      const result=await api('/integrations/wispr/meetings/search',{method:'POST',body:{query:form.elements.query.value.trim()}});
      if(!form.isConnected)return;
      let meetings=result.meetings?.length??null;
      try{
        const parsed=JSON.parse(result.result);
        if(Array.isArray(parsed?.meetings))meetings=parsed.meetings.length;
      }catch{ /* Wispr also returns plain text. */ }
      const empty=!result.result||meetings===0;
      const answer=empty?tr('No matching meetings.'):meetings===null?tr('Meeting search complete.'):
        tr('Matching meetings')+' · '+new Intl.NumberFormat(uiLanguage()).format(meetings);
      summary.innerHTML='<p class="notice">'+esc(answer)+'</p>';
      if(form.hasAttribute('data-report-import')){
        const choices=(result.meetings||[]).filter(meeting=>meeting.has_transcript);
        list.innerHTML=choices.map(meeting=>row(meeting.title,'',tbtn('Draft report',
          'data-wispr-meeting="'+esc(meeting.id)+'" aria-label="'+esc(tr('Draft report')+' '+meeting.title)+'"','report','small'))).join('');
        if(!empty&&!choices.length)list.innerHTML='<p class="muted small">No accessible transcripts were found.</p>';
      }else{
        output.textContent=empty?'':result.result;
        output.hidden=empty;
      }
      speakReply(answer);
    }catch(error){
      if(form.isConnected)speakReply(error.message);
      throw error;
    }
  });
}
async function importWisprReport(meeting,control){
  const project=state.project;
  if(!project||!state.catalog.request_report)return;
  control.disabled=true;
  try{
    const result=await api('/integrations/wispr/projects/'+project.id+'/report-draft',{
      method:'POST',body:{meeting_id:meeting},
    });
    if(!control.isConnected||!dialog.open||state.project?.id!==project.id)return;
    openCommand('request_report',result.draft,true);
    if(result.partial)dialog.querySelector('#command-form').insertAdjacentHTML('afterbegin',
      '<p class="notice">'+esc(tr('The transcript was shortened. Review the draft before confirming.'))+'</p>');
    speakReply('Review your daily report.');
  }finally{control.disabled=false;}
}

async function beginWispr(query,report){
  const result=await api('/integrations/wispr/connect',{method:'POST'});
  showDialog('Wispr Flow MCP','<p class="muted small">Sign in and approve access in the Wispr Flow tab. Then return here.</p>'+
    '<div class="actions"><a class="button primary" data-wispr-continue target="_blank" rel="noopener noreferrer" href="'+
    esc(result.authorization_url)+'">'+esc(tr('Continue to Wispr Flow'))+'</a>'+
    button('Check connection','data-wispr')+'</div>');
  const continuation=dialog.querySelector('[data-wispr-continue]');
  dialog.querySelector('[data-wispr]').dataset.query=query;
  if(report)dialog.querySelector('[data-wispr]').dataset.reportImport='';
  continuation.addEventListener('click',async()=>{
    for(let attempt=0;attempt<30;attempt++){
      await new Promise(resolve=>setTimeout(resolve,3000));
      if(!continuation.isConnected||!dialog.open)return;
      try{
        const integration=await api('/integrations/wispr');
        if(integration.connected&&continuation.isConnected&&dialog.open){await wisprDialog(query,report);return;}
      }catch{ /* The manual check stays available after network failures. */ }
    }
  },{once:true});
}
const profileSchema={
  properties:{name:{type:'string',minLength:1,maxLength:100},trade:{type:'string',maxLength:120},
    region:{type:'string',maxLength:120},language:{type:'string',enum:['en-IN','hi-IN','kn-IN','ta-IN','te-IN']}},
};
function editProfile(initial={}){
  const me=state.me;
  formDialog('Edit profile',{...profileSchema,required:['name','language']},{...me,...initial},'update_profile',async data=>{
    state.me=await api('/me',{method:'PATCH',body:{trade:null,region:null,...data}});
    document.documentElement.lang=state.me.language;
    dialog.close();
    flash(tr('Saved'));
    await go('profile');
  });
}
function registerProfile(){
  formDialog('Create worker profile',{...profileSchema,required:['name','language']},{language:uiLanguage()},'register',async body=>{
    const result=await api('/onboarding/worker',{method:'POST',body,token:''});
    sessionStorage.removeItem('sonic-preview-role');
    await signIn(result.token);
    await go('profile');
    showDialog('Save your access token','<p class="muted small">Keep this token private. Use it to sign in again.</p>'+
      '<label class="field">Access token<input value="'+esc(result.token)+'" readonly autocomplete="off"></label>'+
      button('Done','data-close','','primary'));
  });
}
function help(){
  return '<div class="stack">'+panel('First aid · SOS','<p class="notice">For serious injury or immediate danger in India, call 112 now. Give the exact site location and follow the dispatcher’s instructions.</p><div class="actions"><a class="button urgent" href="tel:112">Call 112</a><a class="button" href="https://www.mha.gov.in/emergency-response-support-system-erss" target="_blank" rel="noopener">Emergency service</a></div>')+
    panel('Describe what happened','<form id="aid-form" class="form-grid"><label class="field">Describe the injury<textarea name="description" placeholder="Dictate with Wispr Flow or type what happened"></textarea></label>'+
      '<label class="field">Attach a photo for your reference<input id="aid-photo" type="file" accept="image/*" capture="environment"></label>'+
      '<div id="aid-preview"></div><p id="aid-photo-question" class="notice" hidden aria-live="polite"></p>'+
      '<p class="muted small">Describe what you see for first-aid guidance.</p>'+
      (state.me?.first_aid_photo_review?'<div class="actions">'+button('Send photo to Groq for review','data-aid-photo-review','image','small')+'</div>':'')+
      '<div class="actions"><button type="submit" class="button primary">Show first-aid guidance</button></div></form>'+
      '<div class="actions aid-topics">'+button('Heavy bleeding','data-aid="bleeding"','','small')+
      button('Unresponsive','data-aid="unresponsive"','','small')+'</div><div id="aid-answer" aria-live="polite"></div>')+'</div>';
}
function showAid(topic){
  const copy=firstAidCopy(uiLanguage());
  const [title,text]=copy[topic]||copy.general;
  const answer=document.querySelector('#aid-answer');
  if(answer){
    answer.innerHTML='<div class="notice"><strong>'+esc(title)+'</strong><p>'+esc(text)+'</p><div class="actions">'+
      '<a href="'+aidSources[topic]+'" target="_blank" rel="noopener">'+esc(copy.source)+'</a></div></div>';
    speakReply(text);
  }
}

function askAboutPhoto(hint='check_in_person',speak=false){
  const question=document.querySelector('#aid-photo-question');
  if(!question)return;
  question.hidden=false;
  question.textContent=aidPhotoQuestion(uiLanguage(),hint);
  if(speak)speakReply(question.textContent);
}

async function reviewAidPhoto(){
  const photo=document.querySelector('#aid-photo')?.files[0];
  if(!photo){flash('Attach a photo to review it.');return;}
  const response=await fetch('/first-aid/photo-prompt',{method:'POST',body:photo,
    headers:{Authorization:'Bearer '+state.token,'Content-Type':photo.type,'X-Sonic-Photo-Consent':'yes'}});
  const result=await response.json();
  if(document.querySelector('#aid-photo')?.files[0]!==photo)return;
  askAboutPhoto(result.prompt,true);
  if(!response.ok)flash(result.detail);
}
function showDialog(title,html,{voiceOnly=false}={}){
  if(dialog.open)dialog.close();
  delete dialog.dataset.quickConfirm;
  const shortcut=voiceOnly||!state.me?'':'<form id="voice-inline" class="voice-form-controls" data-voice-utility>'+
    '<input class="speech-status" name="instruction" aria-label="Voice instruction" tabindex="-1" required>'+
    '<p id="mic-status" role="status"></p><p class="error" role="alert"></p>'+
    micButton('inline','data-voice-toggle')+'</form>';
  const close=voiceOnly?'':button('','data-close aria-label="Close dialog"','close','icon-only ghost');
  dialog.innerHTML='<div class="dialog-inner"><div class="dialog-head"><h2>'+esc(title)+'</h2>'+close+'</div>'+html+shortcut+'</div>';
  dialog.showModal();
  const inline=dialog.querySelector('#voice-inline');
  if(inline)watchDictation(inline.elements.instruction);
}

function watchDictation(input){
  const form=input.form;
  let timer;
  input.addEventListener('input',event=>{
    clearTimeout(timer);
    if(event.isComposing||!input.value.trim())return;
    timer=setTimeout(()=>{
      if(form.isConnected&&dialog.open&&!form.querySelector('button[type=submit]')?.disabled)
        form.requestSubmit();
    },850);
  });
  form.addEventListener('submit',()=>clearTimeout(timer));
}

function focusDesktopDictation(form){
  const input=voiceField(form);
  input.classList.replace('speech-status','desktop-dictation');
  input.value='';
  updateVoiceStatus(form,desktopDictationHint);
  input.focus({preventScroll:true});
}

async function runVoiceInstruction(text){
  const commandDialog=dialog.open&&!dialog.querySelector('#voice-form');
  if(!commandDialog&&['enable hands free','enable hands-free'].includes(normalizeVoice(text))){
    if(usesDesktopDictation()){
      speakReply(desktopDictationHint);
      flash(desktopDictationHint);
      return true;
    }
    if(dialog.open)dialog.close();
    if(!state.wakeEnabled)toggleWake();
    return true;
  }
  const instruction=voiceInstruction(text,uiLanguage(),{shortConfirmation:commandDialog&&dialog.dataset.quickConfirm==='yes'});
  if(!instruction)return false;
  const root=commandDialog?dialog:app;
  const dismissVoice=()=>{if(dialog.open&&!commandDialog)dialog.close();};
  if(instruction.kind==='confirm'){
    const form=commandDialog?dialog.querySelector('form:not(#voice-inline)'):null;
    const confirm=commandDialog?dialog.querySelector('[data-confirm-candidate]'):null;
    if(form?.querySelector('button[type=submit]')?.disabled)return true;
    if(form){form.requestSubmit();return true;}
    if(confirm){confirm.click();return true;}
    flash('There is no action waiting for confirmation.');
    return true;
  }
  if(instruction.kind==='cancel'){
    if(dialog.open)dialog.close();
    return true;
  }
  if(instruction.kind==='read'){
    const main=commandDialog?dialog:app.querySelector('main');
    const fragments=Array.from(main?.querySelectorAll('h1,h2,.status')||[]).slice(0,9)
      .map(node=>node.textContent.trim()).filter(Boolean);
    const summary=(!commandDialog&&state.voiceAnswer)||fragments.join('. ');
    if(!summary){flash('Nothing to read on this screen.');return true;}
    try{await listen(summary);}
    catch(error){flash(error.message);}
    return true;
  }
  const {target,ambiguous}=findVoiceTarget(root,instruction);
  if(!target){
    flash(ambiguous?'More than one control matches. Use the visible control you want.':'I could not find that control on this screen.');
    return true;
  }
  if(instruction.kind==='set'){
    if(applyVoiceValue(target,instruction.value)){
      dismissVoice();
      success('Field updated');
    }else flash('That value is unavailable. Use a value shown in the field.');
    return true;
  }
  dismissVoice();
  target.focus();
  target.click();
  return true;
}
function refChoices(key,kind){
  const refKinds={sign_off_plan:'draft_plan',decide_plan:'draft_plan',decide_attendance:'check_in',decide_meal:'select_meal',
    decide_overtime_request:'request_overtime',respond_overtime:'offer_overtime',decide_purchase:'draft_purchase',record_arrival:'draft_purchase',
    update_meal_batch:'approve_meal_batch',allocate_activity:'add_activity',verify_activity:'allocate_activity',cancel_allocation:'allocate_activity',
    cancel_equipment_booking:'book_equipment'};
  if(key==='asset'||key==='equipment')return state.assets.map(x=>[x.id,x.tag+' · '+x.name]);
  if(key==='worker'||key==='workers')return state.members.filter(x=>x.role==='worker').map(x=>[x.id,x.name]);
  const targets={target:refKinds[kind],plan:'draft_plan',assignment:'assign_work',selections:'select_meal',resolves:'report_equipment_fault',predecessors:'add_activity'};
  return targets[key]?state.audit.filter(e=>e.kind===targets[key]).slice().reverse().map(e=>[e.id,
    (e.data.title||e.data.choice||e.data.item||e.data.task||friendly(e.actor)||eventTitle(e))+' · '+(e.data.day?dal(e.data.day):e.id.slice(0,8))]):[];
}
const labelField={day:'Site date',executive_summary:'Summary',work_performed:'Work done',resources_used:'Materials and equipment used',
  dictated_notes:'Additional site notes',start_minute:'Start time',end_minute:'End time',target:'Record',data:'Data'};
function fieldMarkup(key,raw,required,initial,kind){
  const schema=raw.anyOf?.find(x=>x.type!=='null')||raw;
  const type=schema.type||'string';
  const currency=key.endsWith('_paise');
  const value=initial??raw.default??(schema.format==='date'?(key==='planned_day'?state.scheduleDay:dateAt()):'');
  const name=esc(key);
  const label=esc(tr(labelField[key]||(currency?cap(key.replace('_paise','')):cap(key)))+(currency?' (₹)':''));
  const meta=' name="'+name+'" '+(required?'required':'');
  const choices=refChoices(key,kind);
  let field='';
  let note='';
  const isReference=schema.format==='uuid'||schema.items?.format==='uuid';
  const resolvedReference=isReference&&choices.length&&(type==='array'||!value||choices.some(([id])=>id===value));
  if(schema.enum||resolvedReference){
    const languageNames={'en-IN':'English','hi-IN':'हिन्दी','kn-IN':'ಕನ್ನಡ','ta-IN':'தமிழ்','te-IN':'తెలుగు'};
    const options=schema.enum?.map(x=>[x,x===null?'None':languageNames[x]||cap(x)])||choices;
    field='<select '+meta+' '+(type==='array'?'multiple':'')+'>'+(type==='array'?'':'<option value="">Select</option>')+
      options.map(([key,label])=>'<option value="'+esc(key)+'" '+((Array.isArray(value)?value.includes(key):value===key)?'selected':'')+'>'+esc(label)+'</option>').join('')+'</select>';
  }else if(type==='boolean'){
    field='<select '+meta+'><option value="true" '+(value===true?'selected':'')+'>Yes</option><option value="false" '+(value===false?'selected':'')+'>No</option>'+
      (value!==true&&value!==false?'<option value="" selected>Select</option>':'')+'</select>';
  }else if(type==='array'||type==='object'||key==='rental'||key==='executive_summary'||schema.maxLength>=250){
    const rendered=type==='array'?(Array.isArray(value)?value.join('\n'):''):type==='object'||key==='rental'?(value&&typeof value==='object'?JSON.stringify(value,null,2):''):value;
    field='<textarea '+meta+' maxlength="'+(schema.maxLength||5000)+'">'+esc(rendered)+'</textarea>';
    note=type==='array'?'One entry per line':type==='object'||key==='rental'?'Enter a JSON object.': '';
  }else{
    const uiType=key.endsWith('_minute')?'time':schema.format==='date'?'date':type==='integer'||type==='number'?'number':'text';
    const inputValue=uiType==='time'&&value!==''?time(value):currency&&value!==''?value/100:value;
    const unit=currency?100:1;
    field='<input '+meta+' type="'+uiType+'" value="'+esc(inputValue)+'" '+(currency?'step="0.01"':type==='number'?'step="any"': '')+
      (uiType==='number'&&schema.minimum!==undefined?' min="'+schema.minimum/unit+'"':'')+(uiType==='number'&&schema.maximum!==undefined?' max="'+schema.maximum/unit+'"':'')+
      (schema.maxLength?' maxlength="'+schema.maxLength+'"':'')+'>';
    if(schema.format==='uuid')note='Paste a record ID';
  }
  return '<label class="field">'+label+field+(note?'<small>'+esc(note)+'</small>':'')+'</label>';
}
function collectFields(form,properties){
  const data={};
  for(const [key,raw] of Object.entries(properties)){
    const schema=raw.anyOf?.find(x=>x.type!=='null')||raw;
    const input=form.elements.namedItem(key);
    let val=input.value;
    if(schema.type==='array'){
      val=input.multiple?Array.from(input.selectedOptions,x=>x.value):val.split('\n').map(x=>x.trim()).filter(Boolean);
      if(val.length)data[key]=val;
    }else if(val!==''){
      if(input.type==='time'){
        const [h,m]=val.split(':').map(Number);
        data[key]=h*60+m;
      }else if(key.endsWith('_paise'))data[key]=Math.round(Number(val)*100);
      else if(schema.type==='boolean')data[key]=val==='true';
      else if(['integer','number'].includes(schema.type))data[key]=Number(val);
      else if(schema.type==='object'||schema.$ref)data[key]=JSON.parse(val);
      else data[key]=val.trim();
    }
  }
  return data;
}
function formDialog(title,schema,initial,kind,onSubmit){
  const properties=schema.properties||{};
  const field=([key,value])=>fieldMarkup(key,value,schema.required?.includes(key),initial[key],kind);
  let fields=Object.entries(properties).map(field).join('');
  if(kind==='request_report'){
    const primary=new Set(['day','work_performed','resources_used','dictated_notes']);
    const other=Object.entries(properties).filter(([key])=>!primary.has(key));
    const hasDetails=other.some(([key])=>Array.isArray(initial[key])?initial[key].length:initial[key]);
    fields='<p class="notice">Describe the work done and what the crew used.</p>'+
      Object.entries(properties).filter(([key])=>primary.has(key)).map(field).join('')+
      '<details '+(hasDetails?'open ':'')+'class="command-menu"><summary>Other report details</summary>'+
      '<div class="form-grid">'+other.map(field).join('')+'</div></details>';
  }
  showDialog(title,'<form id="command-form" class="form-grid">'+
    fields+
    (!Object.keys(properties).length?'<p class="muted small">Confirm to record this action.</p>':'')+
    '<p class="error" role="alert"></p><div class="actions"><button class="button primary" type="submit">'+esc(tr('Confirm'))+'</button>'+
    tbtn('Cancel','data-close')+'</div></form>');
  const form=dialog.querySelector('form');
  form.addEventListener('submit', async e=>{
    e.preventDefault();
    await withForm(form,async()=>onSubmit(collectFields(form,properties)));
  });
}
async function withForm(form,work){
  const submit=form.querySelector('button[type=submit]');
  const output=form.querySelector('.error');
  if(submit.disabled)return;
  submit.disabled=true;
  output.textContent='';
  try{await work();}catch(e){output.textContent=e.message;}
  finally{submit.disabled=false;}
}
function openCommand(kind,initial={},fromVoice=false){
  if(!state.project||!state.catalog[kind])return;
  const request_id=crypto.randomUUID();
  if(state.tab==='equipment'&&kind==='register_equipment')initial={location:state.project.site,...initial};
  const rate=(state.payload.provider_rates||[]).concat(state.audit).find(e=>e.id===initial.rate&&e.kind==='record_provider_rate');
  const schema=state.catalog[kind].schema;
  const pricedPurchase=kind==='draft_purchase'&&rate;
  const actualSchema=pricedPurchase?{required:['quantity'],properties:{quantity:schema.properties.quantity}}:schema;
  formDialog(actionName(kind),actualSchema,initial,kind,async(data)=>{
    if(pricedPurchase)data={rate:rate.id,quantity:data.quantity};
    const created=await api(projectURL('/commands'),{method:'POST',body:{kind,data,request_id,confirmed:true}});
    dialog.close();
    if(kind==='check_out')stopLocation();
    if(state.me.role==='worker'&&workerConfirmations[kind])state.voiceAnswer=workerConfirmations[kind];
    success(kind==='request_report'?'Report queued':workerConfirmations[kind]||'Action recorded');
    await (kind==='request_report'?go('reports'):kind==='request_engineering_roadmap'?go('roadmap'):load());
    if(kind==='request_report')await openReport(created.id);
  });
  if(workerConfirmations[kind])dialog.dataset.quickConfirm='yes';
  if(pricedPurchase){
    const form=dialog.querySelector('form');
    const note=document.createElement('p');
    note.className='notice';
    form.prepend(note);
    const refresh=()=>{
      const qty=Number(form.elements.quantity.value)||0;
      note.textContent=rate.data.provider+' · '+rate.data.item+' · '+cash(rate.data.unit_paise)+' / '+rate.data.unit+
        ' · '+tr('Total')+' '+cash(rate.data.unit_paise*qty);
    };
    form.addEventListener('input',refresh);
    refresh();
  }
  if(kind==='approve_meal_batch'){
    const form=dialog.querySelector('form');
    const quotes=state.payload.provider_rates||[];
    if(quotes.length){
      const note=document.createElement('p');
      note.className='notice';
      form.prepend(note);
      const update=()=>{
        const data=collectFields(form,schema.properties);
        const provider=data.hotel?.toLowerCase();
        const prices=new Map(quotes.filter(e=>e.data.provider.toLowerCase()===provider)
          .map(e=>[e.data.item.toLowerCase(),e.data.unit_paise]));
        const rows=state.audit.filter(e=>e.kind==='select_meal'&&data.selections?.includes(e.id));
        const priced=rows.length&&rows.every(e=>prices.has(e.data.choice.toLowerCase()));
        note.textContent=priced?tr('Estimated total')+' '+cash(rows.reduce((sum,e)=>sum+
          prices.get(e.data.choice.toLowerCase())*e.data.quantity,0)):tr('Choose a provider and meal selections to see the total.');
      };
      form.addEventListener('input',update);
      update();
    }
  }
  if(fromVoice){
    const input=dialog.querySelector('#voice-inline input');
    if(input&&usesDesktopDictation())focusDesktopDictation(input.form);
    else input?.focus({preventScroll:kind==='request_report'});
  }
}
function createProject(initial={}){
  const schema={required:['name','site','budget_paise'],properties:{name:{type:'string'},site:{type:'string'},budget_paise:{type:'integer',minimum:0}}};
  formDialog('New project',schema,initial,'create_project',async body=>{
    selectProject(await api('/projects',{method:'POST',body}));
    state.projects=await api('/projects');
    dialog.close();
    await go('staffing');
  });
}
function addMember(){
  formDialog('Add project member',{required:['account'],properties:{account:{type:'string',format:'uuid'}}},{},'',async data=>{
    await api(projectURL('/members/'+encodeURIComponent(data.account)),{method:'PUT'});
    dialog.close();
    flash('Member added.');
  });
}
async function openReport(id){
  const root=projectURL('/reports/'+id);
  let result=await api(root);
  if(result.status!=='ready'){
    showDialog('Daily site report','<p class="muted" data-report-pending>The report worker is preparing the file.</p>'+
      button('Check again','data-report="'+esc(id)+'"','','primary'));
    const pending=dialog.querySelector('[data-report-pending]');
    for(let attempt=0;attempt<8;attempt++){
      await new Promise(resolve=>setTimeout(resolve,700));
      if(!pending.isConnected||!dialog.open)return;
      result=await api(root);
      if(!pending.isConnected||!dialog.open)return;
      if(result.status==='ready')break;
    }
    if(result.status!=='ready')return;
  }
  const r=result.report;
  const diary=r.site_diary||{};
  const spokenSections=[['Work done',diary.work_performed],['Materials and equipment used',diary.resources_used],
    ['Additional site notes',diary.dictated_notes?[diary.dictated_notes]:null]];
  const spoken=spokenSections.filter(([,values])=>values?.length).map(([label,values])=>
    '<div class="report-diary"><h3>'+esc(tr(label))+'</h3>'+values.map(value=>'<p>'+esc(value)+'</p>').join('')+'</div>').join('');
  showDialog('Daily site report','<p class="muted">'+esc(dal(r.day))+'</p><p>'+esc(diary.executive_summary||'')+'</p>'+spoken+
    row('Verified work records',String(r.verified_work.length))+row('Approved shifts',String(r.worker_attendance?.approved_shifts??0))+
    row('Equipment holds',String(r.equipment_features?.assets_with_readiness_blocks??0))+
    '<div class="actions">'+button('Open PDF','data-pdf="'+esc(id)+'"','report','primary')+'</div>');
}
async function downloadPDF(id){
  const content=await api(projectURL('/reports/'+id+'/pdf'),{blob:true});
  const url=URL.createObjectURL(content);
  const anchor=document.createElement('a');
  anchor.href=url;
  anchor.download='sonic-daily-report.pdf';
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(()=>URL.revokeObjectURL(url),30000);
}

function interpretVoice(text){
  return api(state.project?projectURL('/voice/interpret'):'/voice/interpret',{method:'POST',body:{text}});
}
async function openVoiceAnswer(intent,reply){
  const {screen,day,balance_paise,description}=intent.data;
  if(day)state.scheduleDay=day;
  let answer=screen==='help'?'First aid opened':reply||'Screen opened';
  if(Number.isSafeInteger(balance_paise)){
    const heading=tr(balance_paise<0?'Over budget by':'Uncommitted budget');
    answer=heading+' · '+money(Math.abs(balance_paise),uiLanguage(),{spoken:true});
  }
  await go(screen,answer);
  const aid=screen==='help'&&description&&document.querySelector('#aid-form');
  if(aid){
    aid.elements.description.value=description;
    aid.requestSubmit();
    return;
  }
  success(answer);
}
function remoteSpeechAvailable(){
  return state.me?.microphone_transcription&&window.MediaRecorder&&navigator.mediaDevices?.getUserMedia;
}

function microphoneRecorder(stream){
  const mimeType=['audio/webm','audio/mp4','audio/ogg'].find(type=>MediaRecorder.isTypeSupported(type));
  return mimeType?new MediaRecorder(stream,{mimeType}):new MediaRecorder(stream);
}

async function transcribeRecording(parts, mimeType, signal){
  const recording=await recordingToPcm(new Blob(parts,{type:mimeType}));
  const response=await fetch('/voice/transcribe',{method:'POST',signal,
    headers:{Authorization:'Bearer '+state.token,'Content-Type':recording.type},body:recording});
  const result=await response.json();
  if(!response.ok){
    const error=new Error(result.detail||'Transcription failed.');
    error.status=response.status;
    throw error;
  }
  return result.text;
}

function voiceDialog({start=false, transcript='', auto=false}={}){
  const desktop=usesDesktopDictation();
  showDialog(tr('Voice command'),'<form id="voice-form" class="voice-form-controls">'+
    '<p class="muted small" id="mic-status" role="status">'+esc(tr('Speak now'))+'</p>'+
    '<textarea class="speech-status" required name="text" aria-label="Transcript" tabindex="-1" maxlength="4000" autocomplete="off" spellcheck="false"></textarea>'+
    '<p id="heard-text" class="voice-reply"></p><p class="error" role="alert"></p>'+
    '<button type="submit" hidden tabindex="-1" aria-label="Submit voice command"></button>'+
    (desktop?'':micButton('inline','data-voice-toggle'))+'</form><div id="proposals" aria-live="polite"></div>',{voiceOnly:true});
  const form=dialog.querySelector('form');
  form.elements.text.value=transcript;
  watchDictation(form.elements.text);
  form.addEventListener('submit',async e=>{
    e.preventDefault();
    await withForm(form,async()=>{
      const text=form.elements.text.value.trim();
      form.querySelector('#heard-text').textContent=text;
      if(await runVoiceInstruction(text))return;
      const aid=state.tab==='help'&&document.querySelector('#aid-form');
      if(aid&&isInjuryDescription(text)){
        dialog.close();
        aid.elements.description.value=text;
        aid.requestSubmit();
        return;
      }
      updateVoiceStatus(form,'Finding your answer…');
      let result;
      try{result=await interpretVoice(text);}
      catch(error){
        updateVoiceStatus(form,'Speak now');
        if(error.status!==502&&error.status!==503)throw error;
        const message='Try a short question or command.';
        speakReply(message);
        throw new Error(tr(message));
      }
      const resultBox=dialog.querySelector('#proposals');
      if(!form.isConnected||!dialog.open||!resultBox)return;
      updateVoiceStatus(form,'Speak now');
      if(result.intents.length===1&&result.intents[0].kind==='navigate'){
        dialog.close();
        await openVoiceAnswer(result.intents[0],result.reply);
        return;
      }
      if(result.intents.length===1){
        const intent=result.intents[0];
        if(intent.kind==='request_report'&&state.project&&state.catalog.request_report){
          openCommand(intent.kind,intent.data,true);
          speakReply('Review your daily report.');
          return;
        }
        if(workerConfirmations[intent.kind]&&state.project){
          openCommand(intent.kind,intent.data,true);
          speakReply('Say confirm or cancel.');
          if(state.wakeEnabled)wakeUntil=Date.now()+14000;
          return;
        }
        const route={
          leave_project:async()=>{await leaveCurrentProject();success('Project workspace closed');},
          choose_project:()=>chooseProjectByName(intent.data.name),
          start_project_creation:createProject,
          start_staffing_call:()=>state.project?publishCall():go('projects'),
          start_roadmap_request:()=>state.project?openCommand('request_engineering_roadmap'):go('projects'),
          start_roadmap_submission:()=>go('roadmap'),
          open_wispr_flow:wisprDialog,
          search_wispr_meetings:()=>wisprDialog(intent.data.query),
          wispr_report:async()=>{
            if(!state.project){await go('projects');return;}
            await wisprDialog(intent.data.query,true);
          },
          create_project:()=>createProject(intent.data),
          set_language:()=>editProfile(intent.data),
          update_profile:()=>editProfile(intent.data),
        }[intent.kind];
        if(route){dialog.close();await route();return;}
        if(state.project&&state.catalog[intent.kind]){
          openCommand(intent.kind,intent.data,true);
          speakReply('Review the action before confirming.');
          return;
        }
      }
      const reply=result.intents.length>1?'Please ask for one action at a time.':result.reply;
      resultBox.textContent=tr(reply);
      speakReply(reply);
    });
  });
  if(auto&&transcript)form.requestSubmit();
  else if(desktop)focusDesktopDictation(form);
  else if(start)void toggleVoiceCapture(form.querySelector('[data-voice-toggle]'));
  else form.elements.text.focus();
}
function audioRepliesEnabled(){
  return !!state.me&&localStorage.getItem('sonic-spoken:'+state.me.id)!=='no';
}
function speakReply(message){
  if(message&&audioRepliesEnabled()){
    void listen(message).catch(error=>flash(error.message));
  }
}
let speechPlayback=0;
let spokenAudio=null;
let blockedReply=null;
function announceSpeech(message){
  document.body.classList.toggle('reply-playing',message==='Speaking reply…');
  speechStatus.textContent=message?tr(message):'';
}
function stopSpeech(){
  speechPlayback++;
  window.speechSynthesis?.cancel();
  if(spokenAudio){spokenAudio.pause();spokenAudio=null;}
  blockedReply=null;
  announceSpeech('');
}
async function deviceVoices(synth){
  if(!synth)return [];
  const voices=synth.getVoices();
  if(voices.length)return voices;
  return new Promise(resolve=>{
    const finish=()=>{
      clearTimeout(timer);
      synth.removeEventListener('voiceschanged',finish);
      resolve(synth.getVoices());
    };
    const timer=setTimeout(finish,550);
    synth.addEventListener('voiceschanged',finish,{once:true});
  });
}
async function playSpeechAudio(text,request){
  const allow_cloud=localStorage.getItem('sonic-spoken:'+state.me.id)==='yes';
  const result=await api('/voice/speech',{method:'POST',body:{text,allow_cloud}});
  if(request!==speechPlayback)return;
  const audio=new Audio('data:'+result.media_type+';base64,'+result.audio_base64);
  spokenAudio=audio;
  audio.onplaying=()=>{if(spokenAudio===audio)announceSpeech('Speaking reply…');};
  audio.onended=()=>{
    if(spokenAudio!==audio)return;
    spokenAudio=null;
    announceSpeech('Spoken reply played.');
  };
  try{await audio.play();}
  catch(error){
    if(request!==speechPlayback)return;
    announceSpeech('');
    if(error.name==='NotAllowedError'){
      blockedReply=audio;
      throw new Error(tr('Tap the microphone to hear the reply.'));
    }
    spokenAudio=null;
    throw new Error(tr('Speech playback is unavailable.'));
  }
}
async function replayBlockedSpeech(){
  if(!blockedReply)return false;
  const audio=blockedReply;
  blockedReply=null;
  try{await audio.play();}
  catch{if(spokenAudio===audio)spokenAudio=null;flash('Speech playback is unavailable.');}
  return true;
}
async function listen(text){
  text=tr(text).slice(0,500);
  stopSpeech();
  const request=speechPlayback;
  const lang=uiLanguage().toLowerCase();
  const synth=window.speechSynthesis;
  const voices=(await deviceVoices(synth)).filter(voice=>voice.localService);
  if(request!==speechPlayback)return;
  const voice=voices.find(x=>x.lang.toLowerCase()===lang)||
    voices.find(x=>x.lang.toLowerCase().startsWith(lang.slice(0,2)+'-'));
  if(voice){
    const phrase=new SpeechSynthesisUtterance(text);
    phrase.lang=uiLanguage();
    phrase.voice=voice;
    phrase.onstart=()=>{if(request===speechPlayback)announceSpeech('Speaking reply…');};
    phrase.onend=()=>{if(request===speechPlayback)announceSpeech('Spoken reply played.');};
    phrase.onerror=()=>{
      if(request===speechPlayback){
        announceSpeech('');
        void playSpeechAudio(text,request).catch(error=>flash(error.message));
      }
    };
    synth.speak(phrase);
    return;
  }
  await playSpeechAudio(text,request);
}
let directCapture=null;
let wakeCapture=null;
let handsFreeCapture=null;
let wakeUntil=0;
let voiceRecording=null;
function updateVoiceStatus(form,message){
  const status=form.isConnected&&form.closest('dialog')?.querySelector('#mic-status');
  if(status)status.textContent=tr(message);
}
const voiceField=form=>form.elements.text||form.elements.instruction;
function micState(button,listening){
  button.setAttribute('aria-pressed',String(listening));
  button.querySelector('span').textContent=tr(listening?'Listening':'Speak');
}
function voiceCaptureError(form,error){
  const message=tr(error.name==='NotAllowedError'?'Microphone permission is required.':error.message);
  updateVoiceStatus(form,'Speak now');
  const output=form.querySelector('.error');
  if(output)output.textContent=message;
  else flash(message);
  voiceField(form).focus();
}
async function toggleVoiceCapture(trigger,form=trigger.closest('form')){
  if(await replayBlockedSpeech())return;
  if(usesDesktopDictation()){focusDesktopDictation(form);return;}
  const input=voiceField(form);
  try{
    if(directCapture){directCapture.stop();return;}
    if(voiceRecording){
      if(voiceRecording.recorder?.state==='recording')voiceRecording.recorder.stop();
      return;
    }
    input.value='';
    input.focus({preventScroll:true});
    form.querySelector('.error')?.replaceChildren();
    if(remoteSpeechAvailable())await recordAudio(trigger,form);
    else if(window.SpeechRecognition||window.webkitSpeechRecognition)dictate(form,trigger);
    else voiceCaptureError(form,new Error('Microphone input is unavailable. You can dictate with Wispr Flow into the text field.'));
  }catch(error){voiceCaptureError(form,error);}
}
async function recordAudio(trigger,form){
  stopSpeech();
  stopWake();
  const input=voiceField(form);
  trigger.disabled=true;
  const capture={form,request:new AbortController()};
  voiceRecording=capture;
  try{
    const stream=await navigator.mediaDevices.getUserMedia(browserRecordingOptions);
    capture.stream=stream;
    if(!form.isConnected||voiceRecording!==capture){stream.getTracks().forEach(track=>track.stop());return;}
    const recorder=microphoneRecorder(stream);
    capture.recorder=recorder;
    const chunks=[];
    recorder.ondataavailable=e=>{if(e.data.size)chunks.push(e.data);};
    recorder.onstop=async()=>{
      clearTimeout(capture.timer);
      capture.stopMonitoring?.();
      stream.getTracks().forEach(track=>track.stop());
      try{
        if(voiceRecording!==capture||!form.isConnected)return;
        trigger.disabled=true;
        micState(trigger,false);
        updateVoiceStatus(form,'Transcribing…');
        const transcript=await transcribeRecording(chunks,recorder.mimeType,capture.request.signal);
        if(voiceRecording!==capture||!form.isConnected)return;
        input.value=transcript;
        form.requestSubmit();
      }catch(e){
        if(form.isConnected&&voiceRecording===capture)voiceCaptureError(form,e);
      }
      finally{if(voiceRecording===capture)voiceRecording=null;trigger.disabled=false;micState(trigger,false);}
    };
    recorder.start();
    trigger.disabled=false;
    micState(trigger,true);
    updateVoiceStatus(form,'Listening…');
    const finish=()=>{if(recorder.state==='recording')recorder.stop();};
    capture.timer=setTimeout(finish,12000);
    try{capture.stopMonitoring=finishOnSilence(stream,finish);}catch{ /* The timer still stops recording. */ }
  }catch(e){
    capture.stream?.getTracks().forEach(track=>track.stop());
    if(voiceRecording===capture)voiceRecording=null;
    trigger.disabled=false;
    throw e;
  }
}
function dictate(form,button){
  const Recognition=window.SpeechRecognition||window.webkitSpeechRecognition;
  if(!Recognition||!form||directCapture||voiceRecording)return;
  const input=voiceField(form);
  stopWake();
  stopSpeech();
  const recognizer=new Recognition();
  recognizer.voiceForm=form;
  directCapture=recognizer;
  recognizer.lang=state.me.language;
  recognizer.onstart=()=>{
    micState(button,true);
    const output=form.querySelector('.error');
    if(output)output.textContent='';
    updateVoiceStatus(form,'Listening…');
  };
  recognizer.onresult=e=>{
    if(!form.isConnected)return;
    producedTranscript=true;
    input.value=e.results[0][0].transcript;
    form.requestSubmit();
  };
  let producedTranscript=false, captureFailed=false;
  const finish=()=>{
    if(directCapture===recognizer)directCapture=null;
    micState(button,false);
    if(!producedTranscript&&!captureFailed&&form.isConnected&&dialog.open){
      voiceCaptureError(form,new Error('I did not hear anything. Try speaking again.'));
    }
  };
  recognizer.onerror=event=>{
    captureFailed=true;
    if(!form.isConnected||event.error==='aborted')return;
    const message=event.error==='no-speech'?'I did not hear anything. Try speaking again.':
      'Microphone input is unavailable. You can dictate with Wispr Flow into the text field.';
    voiceCaptureError(form,new Error(message));
  };
  recognizer.onend=finish;
  try{recognizer.start();}catch(e){finish();throw e;}
}
function stopWake(){
  state.wakeEnabled=false;
  wakeUntil=0;
  const active=wakeCapture;
  wakeCapture=null;
  if(active)active.abort();
  const capture=handsFreeCapture;
  handsFreeCapture=null;
  if(capture){
    capture.request.abort();
    capture.monitor?.();
    clearTimeout(capture.timer);
    if(capture.recorder?.state==='recording')capture.recorder.stop();
    capture.stream?.getTracks().forEach(track=>track.stop());
  }
}

async function handleWakeTranscript(heard){
  if(window.speechSynthesis?.speaking||spokenAudio&&!spokenAudio.paused)return;
  const match=heard.match(wakePrefix);
  if(match)wakeUntil=Date.now()+9000;
  else if(Date.now()>wakeUntil)return;
  const command=match?heard.slice(match[0].length).trim():heard;
  if(!command){flash('Listening for your command…');return;}
  if(!match&&dialog.dataset.quickConfirm==='yes'){
    const confirmation=voiceInstruction(command,uiLanguage(),{shortConfirmation:true});
    if(!['confirm','cancel'].includes(confirmation?.kind))return;
  }
  wakeUntil=0;
  if(normalizeVoice(command)==='stop listening'){stopWake();render();return;}
  if(await runVoiceInstruction(command))return;
  if(dialog.open&&!dialog.querySelector('#voice-form')){
    flash('Use an instruction for this form, or say cancel.');
    return;
  }
  voiceDialog({transcript:command,auto:true});
}

async function recordHandsFree(){
  const capture={request:new AbortController()};
  handsFreeCapture=capture;
  state.wakeEnabled=true;
  render();
  const active=()=>handsFreeCapture===capture;
  const failed=()=>{
    if(!active())return;
    stopWake();
    render();
    flash('Wake phrase paused. Check microphone access or use Wispr Flow to dictate.');
  };
  try{
    capture.stream=await navigator.mediaDevices.getUserMedia(browserRecordingOptions);
    if(!active()){capture.stream.getTracks().forEach(track=>track.stop());return;}
    capture.stream.getAudioTracks().forEach(track=>track.addEventListener('ended',failed,{once:true}));
    const nextClip=()=>{
      if(!active())return;
      const recorder=microphoneRecorder(capture.stream);
      capture.recorder=recorder;
      const chunks=[];
      let heardVoice=false;
      const startingPlayback=speechPlayback;
      const finish=()=>{if(recorder.state==='recording')recorder.stop();};
      recorder.ondataavailable=event=>{if(event.data.size)chunks.push(event.data);};
      recorder.onerror=failed;
      recorder.onstop=async()=>{
        clearTimeout(capture.timer);
        capture.monitor?.();
        capture.monitor=null;
        if(!active())return;
        try{
          if(heardVoice&&startingPlayback===speechPlayback&&chunks.length){
            const transcript=await transcribeRecording(chunks,recorder.mimeType,capture.request.signal);
            if(active())await handleWakeTranscript(transcript.trim());
          }
        }catch(error){
          if(error.status!==422&&error.name!=='AbortError'){failed();return;}
        }
        try{nextClip();}catch{failed();}
      };
      recorder.start();
      capture.monitor=finishOnSilence(capture.stream,finish,()=>{
        if(!spokenAudio&&!window.speechSynthesis?.speaking)heardVoice=true;
      });
      capture.timer=setTimeout(finish,8000);
    };
    nextClip();
  }catch{failed();}
}

function toggleWake(){
  if(state.wakeEnabled){stopWake();render();return;}
  if(remoteSpeechAvailable()){stopSpeech();void recordHandsFree();return;}
  const Recognition=window.SpeechRecognition||window.webkitSpeechRecognition;
  if(!Recognition){flash('Wake phrase is unavailable in this browser. Use Wispr Flow in the transcript field.');return;}
  stopSpeech();
  const recognizer=new Recognition();
  recognizer.lang=state.me.language;
  recognizer.continuous=true;
  wakeCapture=recognizer;
  state.wakeEnabled=true;
  recognizer.onresult=async e=>{
    for(let index=e.resultIndex;index<e.results.length;index++){
      const result=e.results[index];
      if(result.isFinal&&state.wakeEnabled)await handleWakeTranscript(result[0].transcript.trim());
    }
  };
  recognizer.onerror=e=>{
    if(wakeCapture!==recognizer)return;
    if(e.error==='no-speech')return;
    flash('Wake phrase paused. Check microphone access or use Wispr Flow to dictate.');
    stopWake();
    render();
  };
  recognizer.onend=()=>{
    if(state.wakeEnabled&&wakeCapture===recognizer){
      try{recognizer.start();}
      catch{stopWake();render();}
    }
  };
  try{recognizer.start();render();}
  catch(e){stopWake();throw e;}
}
dialog.addEventListener('close',()=>{
  if(directCapture&&(!directCapture.voiceForm.isConnected||!dialog.open&&dialog.contains(directCapture.voiceForm)))directCapture.abort();
  if(voiceRecording&&(!voiceRecording.form.isConnected||!dialog.open&&dialog.contains(voiceRecording.form))){
    const capture=voiceRecording;
    voiceRecording=null;
    capture.request.abort();
    clearTimeout(capture.timer);
    capture.stopMonitoring?.();
    if(capture.recorder?.state==='recording')capture.recorder.stop();
    capture.stream?.getTracks().forEach(track=>track.stop());
  }
});
dialog.addEventListener('click',event=>{
  if(event.target===dialog&&dialog.querySelector('#voice-form'))dialog.close();
});
async function changeLanguage(language){
  state.me=await api('/me',{method:'PATCH',body:{language}});
  document.documentElement.lang=language;
  flash(tr('Saved'));
  await load();
}
function shareLocation(){
  if(!navigator.geolocation){flash('Location is unavailable on this device.');return;}
  showDialog(tr('Share location'),'<p class="muted small">Share your current location with the contractor while you are checked in. The last reading expires after 15 minutes.</p>'+
    '<div class="actions">'+button('Start sharing','data-start-location','pin','primary')+tbtn('Cancel','data-close')+'</div>');
}
function stopLocation(){
  const project=state.locationProject;
  if(state.locationWatch!==null)navigator.geolocation.clearWatch(state.locationWatch);
  state.locationWatch=null;
  state.locationProject=null;
  if(project&&state.token)void api('/projects/'+project+'/shift-location',{method:'DELETE'}).catch(()=>{});
}
function startLocation(){
  if(!state.project||state.locationWatch!==null)return;
  const project=state.project.id;
  state.locationProject=project;
  let sent=0;
  state.locationWatch=navigator.geolocation.watchPosition(async ({coords})=>{
    if(state.locationProject!==project||Date.now()-sent<45000)return;
    sent=Date.now();
    try{
      await api('/projects/'+project+'/shift-location',{method:'PUT',body:{consent:true,latitude:coords.latitude,longitude:coords.longitude}});
      if(state.tab==='today')render();
    }catch(e){stopLocation();flash(e.message);render();}
  },()=>{stopLocation();flash('Location sharing could not start.');render();},{maximumAge:15000,timeout:16000});
  dialog.close();
  render();
}
async function uiClick(event){
  const el=event.target.closest('button');
  if(!el)return;
  const d=el.dataset;
  try{
    if(d.close!==undefined)dialog.close();
    else if(d.login)await demoSignIn(d.login);
    else if(d.tab)await go(d.tab);
    else if(d.leave!==undefined)await leaveCurrentProject();
    else if(d.project){selectProject(state.projects.find(p=>p.id===d.project)||null);await go(defaultFor(state.me));}
    else if(d.candidate)showCandidate(d.candidate,d.call);
    else if(d.addCandidate){
      const worker=d.addCandidate,project=d.projectId;
      showDialog('Add to project','<p class="muted">'+esc(tr('This gives the worker access to the project workspace.'))+'</p>'+
        button('Confirm','data-confirm-candidate="'+esc(worker)+'" data-project-id="'+esc(project)+'"','','primary'));
    }
    else if(d.confirmCandidate){
      await api('/projects/'+d.projectId+'/members/'+d.confirmCandidate,{method:'PUT'});
      dialog.close();success('Worker added to project');await load();
    }
    else if(d.publishCall!==undefined)publishCall();
    else if(d.interest){await api('/staffing/'+d.interest+'/interest',{method:'PUT'});success('Interest sent');await load();}
    else if(d.closeCall){await api('/staffing/'+d.closeCall+'/close',{method:'PUT'});success('Call closed');await load();}
    else if(d.directoryToggle!==undefined){
      await api('/me/directory',{method:'PUT',body:{listed:!state.me.directory_listed}});
      state.me=await api('/me');render();
    }
    else if(d.engineering)submitEngineering(d.engineering);
    else if(d.newMilestone!==undefined)appendMilestone();
    else if(d.document){
      const blob=await api(projectURL('/documents/'+d.document),{blob:true});
      const url=URL.createObjectURL(blob);
      const anchor=document.createElement('a');
      anchor.href=url;anchor.download=d.filename;
      document.body.append(anchor);anchor.click();anchor.remove();
      setTimeout(()=>URL.revokeObjectURL(url),30000);
    }
    else if(d.sos!==undefined){stopWake();await go('help');success('First aid opened');}
    else if(d.aidPhotoReview!==undefined){
      el.disabled=true;
      try{await reviewAidPhoto();}finally{el.disabled=false;}
    }
    else if(d.aid)showAid(d.aid);
    else if(d.calendarDate){state.calendarDay=d.calendarDate;render();}
    else if(d.worker!==undefined){state.workerFilter=d.worker;render();}
    else if(d.account!==undefined){
      stopSpeech();
      await api('/integrations/wispr',{method:'DELETE'}).catch(()=>{});
      state.seq++;stopWake();stopLocation();state.token='';state.me=null;sessionStorage.removeItem('sonic-preview-role');loginPage();
    }
    else if(d.wispr!==undefined)await wisprDialog(d.query||'',d.reportImport!==undefined);
    else if(d.wisprConnect!==undefined){
      el.disabled=true;
      try{await beginWispr(d.query||'',d.reportImport!==undefined);}finally{el.disabled=false;}
    }
    else if(d.wisprMeeting)await importWisprReport(d.wisprMeeting,el);
    else if(d.wisprDisconnect!==undefined){
      const result=await api('/integrations/wispr',{method:'DELETE'});
      await wisprDialog();
      flash(result.revoked?'Wispr Flow disconnected.':'Local access removed. Review grants in Wispr Flow.');
    }
    else if(d.voice!==undefined){
      if(await replayBlockedSpeech())return;
      voiceDialog({start:true});
    }
    else if(d.voiceToggle!==undefined)await toggleVoiceCapture(el);
    else if(d.voiceInput!==undefined){
      localStorage.setItem('sonic-voice-input',usesDesktopDictation()?'browser':'desktop');
      if(usesDesktopDictation()&&state.wakeEnabled)toggleWake();
      render();
    }
    else if(d.question){
      const seq=state.seq;
      el.disabled=true;
      try{
        const result=await interpretVoice(d.question);
        if(seq===state.seq&&result.intents.length===1&&result.intents[0].kind==='navigate')
          await openVoiceAnswer(result.intents[0],result.reply);
      }finally{el.disabled=false;}
    }
    else if(d.provider){state.provider=d.provider;await load();}
    else if(d.editProfile!==undefined)editProfile();
    else if(d.register!==undefined)registerProfile();
    else if(d.command)openCommand(d.command,JSON.parse(d.fields||'{}'));
    else if(d.create!==undefined)createProject();
    else if(d.member!==undefined)addMember();
    else if(d.report)await openReport(d.report);
    else if(d.pdf)await downloadPDF(d.pdf);
    else if(d.refresh!==undefined)await load();
    else if(d.menu!==undefined){
      const rail=document.querySelector('#rail');
      el.setAttribute('aria-expanded',String(rail.classList.toggle('open')));
    }
    else if(d.audioReplies!==undefined){
      const enabled=!audioRepliesEnabled();
      localStorage.setItem('sonic-spoken:'+state.me.id,enabled?'yes':'no');
      render();
      if(enabled)await listen('Spoken replies are on.').catch(e=>flash(e.message));
      else stopSpeech();
    }
    else if(d.shareLocation!==undefined)shareLocation();
    else if(d.startLocation!==undefined)startLocation();
    else if(d.stopLocation!==undefined){stopLocation();render();flash('Location sharing stopped.');}
  }catch(e){flash(e.message);}
}
document.addEventListener('click',uiClick);
document.addEventListener('change',async e=>{
  const el=e.target;
  if(el.id==='entry-language'){state.entryLanguage=el.value;loginPage();}
  else if(el.id==='document-files'){
    document.querySelector('#document-selection').textContent=Array.from(el.files,file=>file.name).join(', ')||tr('No documents selected');
  }
  else if(el.id==='project-picker'){selectProject(state.projects.find(p=>p.id===el.value));state.history='';await load();}
  else if(el.id==='calendar-day'&&el.value){state.calendarDay=el.value;await load();}
  else if(el.id==='worker-filter'){state.workerFilter=el.value;render();}
  else if(el.id==='aid-photo'){
    if(state.aidPhoto)URL.revokeObjectURL(state.aidPhoto);
    const image=el.files?.[0];
    const preview=document.querySelector('#aid-preview');
    state.aidPhoto=image?.type.startsWith('image/')?URL.createObjectURL(image):null;
    if(preview)preview.innerHTML=state.aidPhoto?'<img class="aid-photo" src="'+esc(state.aidPhoto)+'" alt="Selected incident photo">':'';
    if(state.aidPhoto)askAboutPhoto();
    else document.querySelector('#aid-photo-question').hidden=true;
  }
  else if(el.id==='history-category'){state.history=el.value;await load();}
  else if(el.matches('.schedule-day')&&el.value){state.scheduleDay=el.value;await load();}
});
document.addEventListener('submit',async e=>{
  const form=e.target;
  if(form.id==='token-form'){e.preventDefault();await withForm(form,()=>signIn(form.elements.token.value.trim()));}
  if(form.id==='wispr-search'){
    e.preventDefault();
    await searchWisprMeetings(form);
  }
  if(form.id==='voice-inline'){
    e.preventDefault();
    const input=form.elements.instruction;
    const text=input.value.trim();
    input.value='';
    if(text&&!await runVoiceInstruction(text))
      flash('Use an instruction for this form, or say cancel.');
  }
  if(form.id==='document-form'){
    e.preventDefault();
    await withForm(form,async()=>{
      const files=Array.from(form.elements.document.files);
      if(!files.length)return;
      if(files.some(file=>file.size>8*1024*1024))throw new Error(tr('Each project document must be 8 MB or smaller'));
      const completed=[];
      try{
        for(const file of files){
          const response=await fetch(projectURL('/documents?name='+encodeURIComponent(file.name)),{
            method:'POST',headers:{Authorization:'Bearer '+state.token,'Content-Type':'application/octet-stream'},body:file,
          });
          if(!response.ok)throw new Error(tr((await response.json()).detail||'Upload failed'));
          completed.push(file.name);
        }
      }catch(error){
        if(completed.length)error.message+=' · '+tr('Uploaded')+': '+completed.join(', ');
        throw error;
      }
      success('Documents uploaded');await load();
    });
  }
  if(form.id==='aid-form'){
    e.preventDefault();
    const text=form.elements.description.value.trim();
    if(!text&&state.aidPhoto)askAboutPhoto('check_in_person',true);
    else showAid(firstAidTopic(text));
  }
  if(form.id==='language-form'){e.preventDefault();await withForm(form,()=>changeLanguage(form.elements.language.value));}
});
async function boot(){
  try{
    const response=await fetch('/preview');
    state.demo=response.ok&&(await response.json()).enabled;
    if(state.demo)await demoSignIn(sessionStorage.getItem('sonic-preview-role')||'contractor');
    else loginPage();
  }catch(e){loginPage();flash(e.message);}
}
const interfaceObserver=new MutationObserver(()=>{
  const locale=uiLanguage();
  document.title=tr('SonicAI · Site workspace');
  localize(app,locale,translate);
  if(dialog.open)localize(dialog,locale,translate);
});
interfaceObserver.observe(app,{childList:true,subtree:true});
interfaceObserver.observe(dialog,{childList:true,subtree:true});
void boot();
setInterval(()=>{
  const clock=document.querySelector('[data-site-clock]');
  if(clock&&state.me)clock.textContent=siteClock(new Date().toISOString());
},15000);
