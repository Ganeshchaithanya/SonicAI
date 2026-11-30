const languageCommands = {
  'en-IN': {press:'press|tap|click', set:'set|fill', join:'to|with|=', read:'read screen|read this screen|what is on this screen|say that again|repeat the answer', confirm:'confirm', cancel:'cancel|close dialog'},
  'hi-IN': {press:'दबाएँ|दबाओ|क्लिक करें', set:'भरें|सेट करें', join:'में|से|=', read:'स्क्रीन पढ़ें|यह स्क्रीन पढ़ें|फिर से बताओ', confirm:'पुष्टि करें', cancel:'रद्द करें'},
  'kn-IN': {press:'ಒತ್ತಿ|ಕ್ಲಿಕ್ ಮಾಡಿ', set:'ತುಂಬಿ|ಹೊಂದಿಸಿ', join:'ಗೆ|ಮೂಲಕ|=', read:'ಪರದೆ ಓದಿ|ಈ ಪರದೆ ಓದಿ|ಮತ್ತೆ ಹೇಳಿ', confirm:'ದೃಢೀಕರಿಸಿ', cancel:'ರದ್ದುಮಾಡಿ'},
  'ta-IN': {press:'அழுத்து|தட்டு', set:'நிரப்பு|அமை', join:'என|ஆக|=', read:'திரையைப் படி|இந்தத் திரையைப் படி|மீண்டும் சொல்லுங்கள்', confirm:'உறுதிப்படுத்து', cancel:'ரத்து செய்'},
  'te-IN': {press:'నొక్కండి|క్లిక్ చేయండి', set:'పూరించండి|సెట్ చేయండి', join:'గా|తో|=', read:'తెర చదవండి|ఈ తెరను చదవండి|మళ్లీ చెప్పండి', confirm:'నిర్ధారించండి', cancel:'రద్దు చేయండి'},
};

export function normalizeVoice(text){
  return text.normalize('NFKC').trim().replace(/\s+/g,' ').replace(/[.?!।]+$/u,'').toLowerCase();
}

export const wakePrefix = /^(?:hey|hay)[\s,，]+sonic\b[\s,，:：.!！?？–—-]*/i;

const shortAnswers={
  'en-IN':['yes','no'], 'hi-IN':['हाँ','नहीं'], 'kn-IN':['ಹೌದು','ಇಲ್ಲ'],
  'ta-IN':['ஆம்','இல்லை'], 'te-IN':['అవును','లేదు'],
};

export function voiceInstruction(text,locale,{shortConfirmation=false}={}){
  const original=text.trim().replace(wakePrefix,'');
  const cleaned=normalizeVoice(original);
  if(shortConfirmation){
    for(const language of new Set([locale,'en-IN'])){
      const [yes,no]=shortAnswers[language]||[];
      if(cleaned===yes)return {kind:'confirm'};
      if(cleaned===no)return {kind:'cancel'};
    }
  }
  for(const language of new Set([languageCommands[locale],languageCommands['en-IN']])){
    if(!language)continue;
    for(const name of ['read','confirm','cancel']){
      if(new RegExp('^(?:'+language[name]+')$','u').test(cleaned))return {kind:name};
    }
    const press=cleaned.match(new RegExp('^(?:'+language.press+')\\s+(.+)$','u'));
    if(press)return {kind:'press',label:press[1]};
    const set=original.match(new RegExp('^(?:'+language.set+')\\s+(.+?)\\s+(?:'+language.join+')\\s+(.+)$','iu'));
    if(set)return {kind:'set',label:normalizeVoice(set[1]),value:set[2].trim()};
  }
  return null;
}

const visible=element=>element.getClientRects().length>0&&!element.disabled;
const controlLabel=element=>normalizeVoice(element.getAttribute('aria-label')||
  element.dataset.voiceLabel||element.textContent||'');
function fieldLabel(field){
  const labels=[...(field.labels||[])];
  for(const label of labels){
    for(const node of label.childNodes){
      if(node.nodeType===Node.TEXT_NODE&&node.textContent.trim())return normalizeVoice(node.textContent);
    }
  }
  return normalizeVoice(field.getAttribute('aria-label')||'');
}

export function findVoiceTarget(root,instruction){
  if(instruction.kind==='press'){
    const buttons=Array.from(root.querySelectorAll('button')).filter(button=>visible(button)&&
      !button.closest('[data-voice-utility]')&&!button.matches('[data-voice],[data-voice-toggle],[data-audio-replies]'));
    const targets=buttons.filter(button=>controlLabel(button)===instruction.label);
    return {target:targets.length===1?targets[0]:null, ambiguous:targets.length>1};
  }
  if(instruction.kind==='set'){
    const fields=Array.from(root.querySelectorAll('input,select,textarea')).filter(field=>visible(field)&&
      !field.readOnly&&!field.closest('[data-voice-utility]')&&!['password','file','hidden','submit'].includes(field.type));
    const targets=fields.filter(field=>fieldLabel(field)===instruction.label);
    return {target:targets.length===1?targets[0]:null,ambiguous:targets.length>1};
  }
  return {target:null,ambiguous:false};
}

export function applyVoiceValue(field,value){
  if(field.tagName==='SELECT'){
    const normalized=normalizeVoice(value);
    const matches=Array.from(field.options).filter(option=>
      normalizeVoice(option.value)===normalized||normalizeVoice(option.textContent)===normalized);
    if(matches.length!==1)return false;
    field.value=matches[0].value;
  }else if(['checkbox','radio'].includes(field.type)){
    const boolean=normalizeVoice(value);
    if(!['yes','no','true','false'].includes(boolean))return false;
    field.checked=['yes','true'].includes(boolean);
  }else{
    const old=field.value;
    field.value=value;
    if(field.value!==value&&!field.value){
      field.value=old;
      return false;
    }
  }
  field.dispatchEvent(new Event('input',{bubbles:true}));
  field.dispatchEvent(new Event('change',{bubbles:true}));
  return true;
}
