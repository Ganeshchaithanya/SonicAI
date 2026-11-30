import {catalogText} from './locales.js';

const icons = {
  brand:'<path d="M4 13v-2M8 17V7m4 14V3m4 14V7m4 6v-2"/>',
  home:'<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
  building:'<path d="M3 21h18M5 21V8l8-5v18m0-10h6v10M8 10v1m2 2v1m-2 3v1m8-3v2"/>',
  calendar:'<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 3v4m10-4v4M3 11h18"/>',
  people:'<circle cx="9" cy="8" r="3"/><path d="M3 20v-2a6 6 0 0 1 12 0v2m1-15a3 3 0 0 1 0 6m5 9v-2a6 6 0 0 0-4-5"/>',
  plan:'<rect x="5" y="4" width="14" height="17" rx="2"/><path d="M9 4V2h6v2m-6 6 2 2 4-4m-6 8h6"/>',
  tool:'<path d="M14 7a5 5 0 0 0-6-4l3 3-2 3-4-1-2-3a6 6 0 0 0 7 8l7 7a2.2 2.2 0 0 0 3-3l-7-7z"/>',
  box:'<path d="m3 7 9-4 9 4v10l-9 4-9-4zM3 7l9 4 9-4m-9 4v10m-4.5-16 9 4"/>',
  money:'<rect x="3" y="5" width="18" height="14" rx="2"/><circle cx="12" cy="12" r="2"/><path d="M6 12h.1m11.9 0h.1"/>',
  food:'<path d="M3 3v6a3 3 0 0 0 6 0V3M6 3v18m12 0V3c-5 3-5 9 0 9"/>',
  time:'<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  report:'<path d="M6 3h8l4 4v14H6zm8 0v5h4M9 12h6m-6 4h6"/>',
  history:'<path d="M3 12a9 9 0 1 1 3 7M3 5v7h7m2-5v5l4 2"/>',
  gear:'<circle cx="12" cy="12" r="3"/><path d="m10 3-1 3-3 1-3 3v4l3 3 3 1 1 3h4l1-3 3-1 3-3v-4l-3-3-3-1-1-3z"/>',
  help:'<circle cx="12" cy="12" r="9"/><path d="M12 8v8m-4-4h8"/>',
  mic:'<rect x="9" y="3" width="6" height="12" rx="3"/><path d="M5 11v1a7 7 0 0 0 14 0v-1m-7 8v3m-3 0h6"/>',
  pin:'<path d="M19 10c0 5-7 11-7 11S5 15 5 10a7 7 0 1 1 14 0Z"/><circle cx="12" cy="10" r="2"/>',
  more:'<path d="M5 12h.1m6.9 0h.1m6.9 0h.1" stroke-width="3"/>',
  menu:'<path d="M4 6h16M4 12h16M4 18h16"/>',
  close:'<path d="m6 6 12 12M18 6 6 18"/>',
  plus:'<path d="M12 5v14M5 12h14"/>',
  lock:'<rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/>',
  chip:'<path d="M4 6h16M4 12h16M4 18h10"/>',
  audio:'<path d="M4 9h4l5-4v14l-5-4H4zm12 0a4 4 0 0 1 0 6m2-9a8 8 0 0 1 0 12"/>',
}
export const icon=(name)=>'<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'+(icons[name]||icons.chip)+'</svg>'
export const navIcons={overview:'home',today:'calendar',attendance:'people',plans:'plan',equipment:'tool',purchases:'box',budget:'money',salary:'money',food:'food',overtime:'time',reports:'report',history:'history',settings:'gear',help:'help'}
export const esc=(text)=>String(text??'').replace(/[&<>"']/g,x=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[x]))
export const words=(str)=>String(str??'').replaceAll('_',' ').replace(/^./,c=>c.toUpperCase())
const rupeeTerms={
  'en-IN':['crore','lakh','thousand',['rupee','rupees'],['paisa','paise'],'and'],
  'hi-IN':['करोड़','लाख','हज़ार',['रुपया','रुपये'],['पैसा','पैसे'],'और'],
  'kn-IN':['ಕೋಟಿ','ಲಕ್ಷ','ಸಾವಿರ','ರೂಪಾಯಿ','ಪೈಸೆ','ಮತ್ತು'],
  'ta-IN':['கோடி','லட்சம்','ஆயிரம்','ரூபாய்','பைசா','மற்றும்'],
  'te-IN':[['కోటి','కోట్లు'],['లక్ష','లక్షలు'],['వెయ్యి','వేలు'],['రూపాయి','రూపాయలు'],['పైసా','పైసలు'],'మరియు'],
};
export function money(amount,locale='en-IN',{spoken=false}={}){
  if(!Number.isFinite(amount))return '—';
  const paise=Math.round(Math.abs(amount));
  if(!spoken&&paise<100000){
    return new Intl.NumberFormat(locale,{style:'currency',currency:'INR',maximumFractionDigits:2,
      minimumFractionDigits:0}).format((amount<0?-paise:paise)/100);
  }
  const [crore,lakh,thousand,rupee,paisa,and]=rupeeTerms[locale]||rupeeTerms['en-IN'];
  const number=new Intl.NumberFormat(locale);
  const unit=(count,label)=>number.format(count)+' '+(Array.isArray(label)?label[count===1?0:1]:label);
  const rupees=Math.floor(paise/100);
  let remaining=rupees;
  const parts=[];
  for(const [size,label] of [[10000000,crore],[100000,lakh],[1000,thousand]]){
    const count=Math.floor(remaining/size);
    if(count)parts.push(unit(count,label));
    remaining%=size;
  }
  if(remaining||!parts.length)parts.push(number.format(remaining));
  const whole=parts.join(' ');
  const fraction=paise%100;
  const sign=amount<0&&paise? '−' : '';
  if(!spoken)return sign+'₹'+whole+(fraction?' · '+unit(fraction,paisa):'');
  const wholeWithUnit=whole+' '+(Array.isArray(rupee)?rupee[rupees===1?0:1]:rupee);
  if(!fraction)return sign+wholeWithUnit;
  return sign+(rupees?wholeWithUnit+' '+and+' ':'')+unit(fraction,paisa);
}
export const time=(minute)=>String(Math.floor(minute/60)).padStart(2,'0')+':'+String(minute%60).padStart(2,'0')
export const dateAt=(offset=0)=>new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Kolkata',year:'numeric',month:'2-digit',day:'2-digit'}).format(Date.now()+offset*86400000)
export const dateLabel=(date,locale='en-IN')=>date?new Intl.DateTimeFormat(locale,{dateStyle:'medium',timeZone:'Asia/Kolkata'}).format(new Date(date.length===10?date+'T09:00:00+05:30':date)): ''
export const actionLabels={check_in:'Check in',check_out:'Check out',draft_plan:'Draft plan',decide_plan:'Review plan',sign_off_plan:'Record engineering sign-off',set_equipment_status:'Update asset status',inspect_equipment:'Record inspection',report_equipment_fault:'Report equipment fault',record_material:'Record stock movement',request_report:'Create daily report',decide_attendance:'Review attendance',select_meal:'Choose a meal',respond_overtime:'Respond to offer',request_overtime:'Ask for overtime',record_arrival:'Record delivery',draft_purchase:'Draft purchase order',decide_purchase:'Review purchase',add_activity:'Add activity',allocate_activity:'Confirm allocation',verify_activity:'Verify work',record_payment:'Record payment'}
const strings={
 'hi-IN':{'Site overview':'साइट का अवलोकन','Workspace':'कार्यस्थान','Project':'परियोजना','Voice command':'आवाज़ से निर्देश','Open voice':'आवाज़ से निर्देश दें','Settings':'सेटिंग्स','Activity history':'गतिविधि इतिहास','Equipment readiness':'उपकरण की तैयारी','Check in':'उपस्थिति दर्ज करें','Check out':'प्रस्थान दर्ज करें','Create daily report':'दैनिक रिपोर्ट बनाएँ','Choose a meal':'भोजन चुनें','Ask for overtime':'ओवरटाइम माँगें','Share location':'स्थान साझा करें','Save':'सहेजें','Confirm':'पुष्टि करें','Cancel':'रद्द करें','Available':'उपलब्ध','On hold':'रोक पर','Language':'भाषा','Ready':'तैयार','Today':'आज','Reports':'रिपोर्ट'},
 'kn-IN':{'Site overview':'ಸೈಟ್ ಅವಲೋಕನ','Workspace':'ಕಾರ್ಯಸ್ಥಳ','Project':'ಯೋಜನೆ','Voice command':'ಧ್ವನಿ ಆದೇಶ','Open voice':'ಧ್ವನಿ ಬಳಸಿ','Settings':'ಸೆಟ್ಟಿಂಗ್‌ಗಳು','Activity history':'ಚಟುವಟಿಕೆ ಇತಿಹಾಸ','Equipment readiness':'ಉಪಕರಣ ಸಿದ್ಧತೆ','Check in':'ಹಾಜರಾತಿ ದಾಖಲಿಸಿ','Check out':'ನಿರ್ಗಮನ ದಾಖಲಿಸಿ','Create daily report':'ದಿನದ ವರದಿ ರಚಿಸಿ','Choose a meal':'ಊಟ ಆರಿಸಿ','Ask for overtime':'ಹೆಚ್ಚುವರಿ ಕೆಲಸ ಕೇಳಿ','Share location':'ಸ್ಥಳ ಹಂಚಿಕೊಳ್ಳಿ','Save':'ಉಳಿಸಿ','Confirm':'ದೃಢೀಕರಿಸಿ','Cancel':'ರದ್ದುಮಾಡಿ','Available':'ಲಭ್ಯ','On hold':'ತಡೆಹಿಡಿಯಲಾಗಿದೆ','Language':'ಭಾಷೆ','Ready':'ಸಿದ್ಧ','Today':'ಇಂದು','Reports':'ವರದಿಗಳು'},
 'ta-IN':{'Site overview':'தளக் கண்ணோட்டம்','Workspace':'பணியிடம்','Project':'திட்டம்','Voice command':'குரல் கட்டளை','Open voice':'குரலைப் பயன்படுத்து','Settings':'அமைப்புகள்','Activity history':'செயல்பாட்டு வரலாறு','Equipment readiness':'கருவிகளின் தயார் நிலை','Check in':'வருகை பதிவு','Check out':'வெளியேற்றப் பதிவு','Create daily report':'தினசரி அறிக்கையை உருவாக்கு','Choose a meal':'உணவைத் தேர்ந்தெடு','Ask for overtime':'கூடுதல் பணி கோரு','Share location':'இருப்பிடத்தைப் பகிர்','Save':'சேமி','Confirm':'உறுதிப்படுத்து','Cancel':'ரத்து செய்','Available':'கிடைக்கிறது','On hold':'நிறுத்தி வைக்கப்பட்டது','Language':'மொழி','Ready':'தயார்','Today':'இன்று','Reports':'அறிக்கைகள்'},
 'te-IN':{'Site overview':'సైట్ అవలోకనం','Workspace':'పని ప్రదేశం','Project':'ప్రాజెక్ట్','Voice command':'వాయిస్ ఆదేశం','Open voice':'వాయిస్ ఉపయోగించండి','Settings':'సెట్టింగ్‌లు','Activity history':'కార్యాచరణ చరిత్ర','Equipment readiness':'పరికరాల సిద్ధత','Check in':'హాజరు నమోదు','Check out':'నిష్క్రమణ నమోదు','Create daily report':'రోజువారీ నివేదిక రూపొందించండి','Choose a meal':'భోజనం ఎంచుకోండి','Ask for overtime':'అదనపు పని అడగండి','Share location':'స్థానం పంచుకోండి','Save':'సేవ్ చేయండి','Confirm':'నిర్ధారించండి','Cancel':'రద్దు చేయండి','Available':'అందుబాటులో ఉంది','On hold':'నిలిపివేయబడింది','Language':'భాష','Ready':'సిద్ధం','Today':'ఈ రోజు','Reports':'నివేదికలు'},
}
export const translate=(locale,text)=>strings[locale]?.[text]||catalogText(locale,text)
export const eventTitle=(e)=>actionLabels[e.kind]||words(e.kind)
export const initials=(name)=>name.split(' ').filter(Boolean).slice(0,2).map(x=>x[0]).join('').toUpperCase()
export const status=(label,type='')=>'<span class="status '+type+'">'+esc(label)+'</span>'
export const button=(label,meta='',symbol='',theme='')=>'<button type="button" class="button '+theme+'" '+meta+'>'+(symbol?icon(symbol):'')+esc(label)+'</button>'
export const row=(title,detail='',right='')=>'<div class="row"><div><b>'+esc(title)+'</b>'+(detail?'<p>'+esc(detail)+'</p>':'')+'</div><div class="actions">'+right+'</div></div>'
export const panel=(title,body,action='',hint='')=>'<section class="panel"><div class="panel-head"><div><h2>'+esc(title)+'</h2>'+(hint?'<p>'+esc(hint)+'</p>':'')+'</div>'+action+'</div>'+body+'</section>'
export const empty=(label='No records yet.')=>'<p class="empty">'+esc(label)+'</p>'
