const danger = {
  unresponsive: [
    /\b(?:unresponsive|unconscious|not breathing|can(?:not|'t) (?:breathe|wake)|difficulty breathing|won't wake)\b/i,
    /बेहोश|साँस नहीं|सांस नहीं|दम घुट|जवाब नहीं दे/u,
    /ಪ್ರಜ್ಞೆ ಇಲ್ಲ|ಪ್ರಜ್ಞೆ ತಪ್ಪಿ|ಉಸಿರಾಡುತ್ತಿಲ್ಲ|ಉಸಿರಾಟವಿಲ್ಲ|ಪ್ರತಿಕ್ರಿಯೆ ಇಲ್ಲ/u,
    /மயக்கம்|நினைவிழ|மூச்சு இல்லை|மூச்சு விடவில்லை|சுவாசிக்கவில்லை/u,
    /స్పృహ లేదు|స్పృహ కోల్పో|ఊపిరి తీసుకోవడం లేదు|శ్వాస తీసుకోవడం లేదు|శ్వాస లేదు/u,
  ],
  bleeding: [
    /\b(?:bleeding heavily|bleeding a lot|heavy bleeding|severe bleeding|blood spurting|a lot of blood)\b/i,
    /(?:बहुत|ते[ज़ज]|ज्यादा|ज़्यादा|लगातार|अधिक).{0,16}(?:खून|रक्तस्राव)|(?:खून|रक्तस्राव).{0,14}(?:बहुत|ज़्यादा|ज्यादा|नहीं रुक)/u,
    /(?:ತುಂಬಾ|ಬಹಳ|ಹೆಚ್ಚು|ತೀವ್ರ).{0,16}(?:ರಕ್ತ|ರಕ್ತಸ್ರಾವ)|ರಕ್ತ.{0,22}(?:ಹೆಚ್ಚು|ನಿಲ್ಲುತ್ತಿಲ್ಲ)/u,
    /(?:அதிக|நிறைய|கடுமையான).{0,16}(?:இரத்த|ரத்த)|(?:இரத்த|ரத்த).{0,20}(?:அதிக|நிற்கவில்லை)/u,
    /(?:చాలా|ఎక్కువ|తీవ్ర).{0,16}(?:రక్తం|రక్తస్రావం)|(?:రక్తం|రక్తస్రావం).{0,20}(?:ఎక్కువ|ఆగడం లేదు|ఆగట్లేదు)/u,
  ],
};

const injury = /\b(?:bleeding|injur(?:ed|y)|wound|hurt|burn)\b|खून|चोट|ರಕ್ತ|ಗಾಯ|இரத்தம்|ரத்தம்|காயம்|రక్తం|గాయం/iu;
const englishNegation = /^\s*(?:no|not|denies|without)\s+.{0,12}(?:unresponsive|unconscious|heavy bleeding|severe bleeding)/i;

export function firstAidTopic(description) {
  const phrases = description.normalize('NFKC').split(/[.!?।;\n]+/u)
    .filter(phrase => !englishNegation.test(phrase));
  for (const topic of ['unresponsive','bleeding']) {
    if (phrases.some(phrase => danger[topic].some(pattern => pattern.test(phrase)))) return topic;
  }
  return 'general';
}

export function isInjuryDescription(description) {
  return firstAidTopic(description) !== 'general' || injury.test(description);
}

export const aidSources = {
  bleeding: 'https://www.redcross.org/take-a-class/resources/learn-first-aid/bleeding-life-threatening-external',
  unresponsive: 'https://www.redcross.org/take-a-class/cpr/performing-cpr/cpr-steps',
  general: 'https://www.mha.gov.in/emergency-response-support-system-erss',
};

const guidance = {
  'en-IN': {
    bleeding: ['Heavy bleeding', 'Call 112 now if the bleeding is heavy. If the area is safe, apply firm, direct pressure with a clean cloth or dressing. Follow the dispatcher’s instructions.'],
    unresponsive: ['Unresponsive person', 'Call 112 now. Tell the dispatcher whether the person responds and whether they are breathing normally. Follow the dispatcher’s instructions.'],
    general: ['Get first-aid help', 'Call 112 now for a serious injury, breathing trouble, loss of consciousness, or heavy bleeding. Make sure the scene is safe.'],
    photo: 'Check in person. Is the person responding? Are they breathing normally? Is there heavy bleeding?',
    source: 'First-aid source',
  },
  'hi-IN': {
    bleeding: ['बहुत ज़्यादा खून बह रहा है', 'अगर बहुत ज़्यादा खून बह रहा है, तो तुरंत 112 पर फ़ोन करें। जगह सुरक्षित हो तो साफ़ कपड़े या पट्टी से घाव पर सीधे और मज़बूती से दबाव दें। आपातकालीन ऑपरेटर के निर्देश मानें।'],
    unresponsive: ['व्यक्ति प्रतिक्रिया नहीं दे रहा है', 'तुरंत 112 पर फ़ोन करें। ऑपरेटर को बताएं कि व्यक्ति प्रतिक्रिया दे रहा है या नहीं और उसकी साँस सामान्य है या नहीं। ऑपरेटर के निर्देश मानें।'],
    general: ['प्राथमिक उपचार की मदद लें', 'गंभीर चोट, साँस लेने में दिक्कत, बेहोशी या बहुत ज़्यादा खून बहने पर तुरंत 112 पर फ़ोन करें। पहले देखें कि जगह सुरक्षित है।'],
    photo: 'खुद देखकर बताएं। क्या व्यक्ति जवाब दे रहा है? क्या उसकी साँस सामान्य है? क्या बहुत ज़्यादा खून बह रहा है?',
    source: 'प्राथमिक उपचार का स्रोत',
  },
  'kn-IN': {
    bleeding: ['ತೀವ್ರ ರಕ್ತಸ್ರಾವ', 'ರಕ್ತಸ್ರಾವ ತೀವ್ರವಾಗಿದ್ದರೆ ತಕ್ಷಣ 112 ಗೆ ಕರೆ ಮಾಡಿ. ಸ್ಥಳ ಸುರಕ್ಷಿತವಾಗಿದ್ದರೆ ಸ್ವಚ್ಛ ಬಟ್ಟೆ ಅಥವಾ ಪಟ್ಟಿಯಿಂದ ಗಾಯದ ಮೇಲೆ ನೇರವಾಗಿ ಗಟ್ಟಿಯಾಗಿ ಒತ್ತಿ. ತುರ್ತು ಸೇವೆಯ ಸೂಚನೆಗಳನ್ನು ಪಾಲಿಸಿ.'],
    unresponsive: ['ವ್ಯಕ್ತಿ ಪ್ರತಿಕ್ರಿಯಿಸುತ್ತಿಲ್ಲ', 'ತಕ್ಷಣ 112 ಗೆ ಕರೆ ಮಾಡಿ. ವ್ಯಕ್ತಿ ಪ್ರತಿಕ್ರಿಯಿಸುತ್ತಿದ್ದಾರೆಯೇ ಮತ್ತು ಸಹಜವಾಗಿ ಉಸಿರಾಡುತ್ತಿದ್ದಾರೆಯೇ ಎಂದು ತುರ್ತು ಸೇವೆಗೆ ತಿಳಿಸಿ. ಅವರ ಸೂಚನೆಗಳನ್ನು ಪಾಲಿಸಿ.'],
    general: ['ಪ್ರಥಮ ಚಿಕಿತ್ಸೆಯ ಸಹಾಯ ಪಡೆಯಿರಿ', 'ಗಂಭೀರ ಗಾಯ, ಉಸಿರಾಟದ ತೊಂದರೆ, ಪ್ರಜ್ಞೆ ತಪ್ಪುವುದು ಅಥವಾ ತೀವ್ರ ರಕ್ತಸ್ರಾವ ಇದ್ದರೆ ತಕ್ಷಣ 112 ಗೆ ಕರೆ ಮಾಡಿ. ಸ್ಥಳ ಸುರಕ್ಷಿತವೇ ಎಂದು ನೋಡಿ.'],
    photo: 'ಸ್ಥಳದಲ್ಲೇ ಪರಿಶೀಲಿಸಿ. ವ್ಯಕ್ತಿ ಪ್ರತಿಕ್ರಿಯಿಸುತ್ತಿದ್ದಾರೆಯೇ? ಸಹಜವಾಗಿ ಉಸಿರಾಡುತ್ತಿದ್ದಾರೆಯೇ? ತೀವ್ರ ರಕ್ತಸ್ರಾವ ಇದೆಯೇ?',
    source: 'ಪ್ರಥಮ ಚಿಕಿತ್ಸೆಯ ಮೂಲ',
  },
  'ta-IN': {
    bleeding: ['அதிக இரத்தப்போக்கு', 'அதிக இரத்தப்போக்கு இருந்தால் உடனே 112ஐ அழைக்கவும். இடம் பாதுகாப்பாக இருந்தால் சுத்தமான துணி அல்லது கட்டைப் பயன்படுத்தி காயத்தின் மீது நேரடியாக உறுதியாக அழுத்தவும். அவசர உதவியாளரின் வழிமுறைகளைப் பின்பற்றவும்.'],
    unresponsive: ['நபர் பதிலளிக்கவில்லை', 'உடனே 112ஐ அழைக்கவும். நபர் பதிலளிக்கிறாரா, இயல்பாக மூச்சு விடுகிறாரா என்பதை அவசர உதவியாளரிடம் தெரிவிக்கவும். அவர்களின் வழிமுறைகளைப் பின்பற்றவும்.'],
    general: ['முதலுதவி பெறுங்கள்', 'கடுமையான காயம், மூச்சுத் திணறல், நினைவிழப்பு அல்லது அதிக இரத்தப்போக்கு இருந்தால் உடனே 112ஐ அழைக்கவும். அந்த இடம் பாதுகாப்பானதா என்று பாருங்கள்.'],
    photo: 'நேரில் பார்த்துச் சொல்லுங்கள். நபர் பதிலளிக்கிறாரா? இயல்பாக மூச்சு விடுகிறாரா? அதிக இரத்தப்போக்கு உள்ளதா?',
    source: 'முதலுதவி ஆதாரம்',
  },
  'te-IN': {
    bleeding: ['తీవ్రమైన రక్తస్రావం', 'అధికంగా రక్తం కారుతుంటే వెంటనే 112కు కాల్ చేయండి. ప్రదేశం సురక్షితంగా ఉంటే శుభ్రమైన గుడ్డ లేదా కట్టుతో గాయంపై నేరుగా గట్టిగా ఒత్తండి. అత్యవసర సేవల సూచనలు పాటించండి.'],
    unresponsive: ['వ్యక్తి స్పందించడం లేదు', 'వెంటనే 112కు కాల్ చేయండి. వ్యక్తి స్పందిస్తున్నారా, సాధారణంగా శ్వాస తీసుకుంటున్నారా అని అత్యవసర సేవలకు చెప్పండి. వారి సూచనలు పాటించండి.'],
    general: ['ప్రథమ చికిత్స సహాయం పొందండి', 'తీవ్రమైన గాయం, శ్వాస తీసుకోవడంలో ఇబ్బంది, స్పృహ కోల్పోవడం లేదా అధిక రక్తస్రావం ఉంటే వెంటనే 112కు కాల్ చేయండి. ప్రదేశం సురక్షితంగా ఉందో చూడండి.'],
    photo: 'దగ్గరికి వెళ్లడం సురక్షితమైతే తనిఖీ చేయండి. వ్యక్తి స్పందిస్తున్నారా? సాధారణంగా శ్వాస తీసుకుంటున్నారా? ఎక్కువగా రక్తం కారుతోందా?',
    source: 'ప్రథమ చికిత్స మూలం',
  },
};

export function firstAidCopy(locale) {
  return guidance[locale] || guidance['en-IN'];
}

const photoQuestions = {
  'en-IN': ['Do you see a wound? Tell me what happened and whether there is heavy bleeding.', 'Did heat, a chemical, or electricity cause an injury? Tell me what happened.'],
  'hi-IN': ['क्या घाव दिख रहा है? बताएं क्या हुआ और क्या बहुत ज़्यादा खून बह रहा है।', 'क्या गर्मी, किसी रसायन या बिजली से चोट लगी? बताएं क्या हुआ।'],
  'kn-IN': ['ಗಾಯ ಕಾಣಿಸುತ್ತಿದೆಯೇ? ಏನಾಯಿತು ಮತ್ತು ತೀವ್ರ ರಕ್ತಸ್ರಾವ ಇದೆಯೇ ಎಂದು ತಿಳಿಸಿ.', 'ಬಿಸಿ, ರಾಸಾಯನಿಕ ಅಥವಾ ವಿದ್ಯುತ್‌ನಿಂದ ಗಾಯವಾಯಿತೇ? ಏನಾಯಿತು ಎಂದು ತಿಳಿಸಿ.'],
  'ta-IN': ['காயம் தெரிகிறதா? என்ன நடந்தது, அதிக இரத்தப்போக்கு உள்ளதா என்று சொல்லுங்கள்.', 'வெப்பம், வேதிப்பொருள் அல்லது மின்சாரம் காயத்தை ஏற்படுத்தியதா? என்ன நடந்தது என்று சொல்லுங்கள்.'],
  'te-IN': ['గాయం కనిపిస్తోందా? ఏం జరిగిందో, ఎక్కువగా రక్తం కారుతోందో చెప్పండి.', 'వేడి, రసాయనం లేదా విద్యుత్తు వల్ల గాయమైందా? ఏం జరిగిందో చెప్పండి.'],
};

export function aidPhotoQuestion(locale, hint) {
  const questions = photoQuestions[locale] || photoQuestions['en-IN'];
  if (hint === 'check_wound') return questions[0];
  if (hint === 'check_burn') return questions[1];
  return firstAidCopy(locale).photo;
}
