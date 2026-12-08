// Farmer result card text in Indian languages, and local names for the conditions the AI reports.
// AUTO-TRANSLATED DRAFT: these translations were drafted by AI and have NOT yet been checked by native-speaker
// agronomists. The app always shows the English condition name next to a local name, and marks local text as
// a draft (see FARMER_TRANSLATION_REVIEWED). Product names and doses are never translated.

import { SCREEN_STRINGS } from './screen-strings.js';

export const FARMER_TRANSLATION_REVIEWED = { en: true };

export const SPEECH_LANG = { en: 'en-IN', hi: 'hi-IN', gu: 'gu-IN', mr: 'mr-IN', ta: 'ta-IN', te: 'te-IN', kn: 'kn-IN', bn: 'bn-IN', pa: 'pa-IN', ml: 'ml-IN', or: 'or-IN', ur: 'ur-IN' };

const en = {
  fr_cta_title: 'Check my crop', fr_cta_body: 'Take a photo of a sick leaf and get help in a few seconds.', fr_camera: 'Take a photo of the crop',
  fr_tab_home: 'Home', fr_tab_check: 'Check crop', fr_tab_fields: 'My fields', fr_tab_alerts: 'Alerts',
  fr_healthy_title: 'Your crop looks healthy',
  fr_healthy_body: 'No disease or pest was found in this photo.',
  fr_problem_title: 'Problem found: {name}',
  fr_problem_body: 'The AI sees signs of {name}. Check a few more plants before you spend money on any treatment.',
  fr_unsure_title: 'Not sure – please take another photo',
  fr_unsure_body: 'The AI could not decide from this photo. Take a close, sharp photo of one affected leaf in daylight, filling the frame.',
  fr_unhealthy_title: 'The crop looks unwell',
  fr_unhealthy_body: 'The AI sees a problem but cannot name it from this photo. Take a closer photo of the affected part.',
  fr_sure_high: 'AI is fairly sure', fr_sure_medium: 'AI is somewhat sure', fr_sure_low: 'AI is not very sure',
  fr_steps_title: 'What to do now',
  fr_step_check: 'Walk the field and check 5–10 more plants for the same signs.',
  fr_step_treat: 'Open the treatment options and confirm the product and dose with your KVK or agriculture officer.',
  fr_step_followup: 'Take a new photo of the same plants after 7 days to see if it is improving.',
  fr_step_healthy_watch: 'Keep checking your field every week, especially after rain or humid weather.',
  fr_step_retake: 'Take the photo again in daylight, close to one affected leaf, without shadow or blur.',
  fr_step_expert: 'If unsure, call the Kisan Call Centre (free) and describe the signs.',
  fr_listen: 'Listen', fr_stop: 'Stop', fr_call: 'Call Kisan Call Centre', fr_share: 'Share on WhatsApp', fr_treat: 'See treatment options',
  fr_details: 'Details for experts', fr_draft_note: 'Local-language text is an automatic draft that has not yet been checked by an expert.',
  fr_share_text: 'AgriGuardian crop check: {title}. {body}',
};

const hi = {
  fr_cta_title: 'मेरी फसल जाँचें', fr_cta_body: 'बीमार पत्ती की फ़ोटो लें और कुछ ही सेकंड में मदद पाएं।', fr_camera: 'फसल की फ़ोटो लें',
  fr_tab_home: 'होम', fr_tab_check: 'फसल जाँच', fr_tab_fields: 'मेरे खेत', fr_tab_alerts: 'सूचनाएं',
  fr_healthy_title: 'आपकी फसल स्वस्थ दिख रही है',
  fr_healthy_body: 'इस फ़ोटो में कोई रोग या कीट नहीं मिला।',
  fr_problem_title: 'समस्या मिली: {name}',
  fr_problem_body: 'AI को {name} के लक्षण दिख रहे हैं। किसी भी दवा पर पैसा खर्च करने से पहले कुछ और पौधे देख लें।',
  fr_unsure_title: 'पक्का नहीं – कृपया दूसरी फ़ोटो लें',
  fr_unsure_body: 'इस फ़ोटो से AI तय नहीं कर पाया। दिन की रोशनी में एक प्रभावित पत्ती की पास से साफ़ फ़ोटो लें।',
  fr_unhealthy_title: 'फसल बीमार लग रही है',
  fr_unhealthy_body: 'AI को समस्या दिख रही है पर इस फ़ोटो से नाम नहीं बता पा रहा। प्रभावित हिस्से की और पास से फ़ोटो लें।',
  fr_sure_high: 'AI काफ़ी हद तक पक्का है', fr_sure_medium: 'AI कुछ हद तक पक्का है', fr_sure_low: 'AI ज़्यादा पक्का नहीं है',
  fr_steps_title: 'अभी क्या करें',
  fr_step_check: 'खेत में घूमकर 5–10 और पौधों में यही लक्षण देखें।',
  fr_step_treat: 'उपचार के विकल्प खोलें और दवा व मात्रा अपने KVK या कृषि अधिकारी से पक्का करें।',
  fr_step_followup: '7 दिन बाद उन्हीं पौधों की नई फ़ोटो लें ताकि पता चले कि सुधार हो रहा है या नहीं।',
  fr_step_healthy_watch: 'हर हफ़्ते खेत देखते रहें, ख़ासकर बारिश या उमस के बाद।',
  fr_step_retake: 'दिन की रोशनी में, एक प्रभावित पत्ती के पास से, बिना छाया या धुंधलेपन के फ़ोटो दोबारा लें।',
  fr_step_expert: 'शक हो तो किसान कॉल सेंटर (मुफ़्त) पर फ़ोन करके लक्षण बताएं।',
  fr_listen: 'सुनें', fr_stop: 'रोकें', fr_call: 'किसान कॉल सेंटर को फ़ोन करें', fr_share: 'WhatsApp पर भेजें', fr_treat: 'उपचार के विकल्प देखें',
  fr_details: 'विशेषज्ञों के लिए विवरण', fr_draft_note: 'स्थानीय भाषा का पाठ स्वचालित अनुवाद है, विशेषज्ञ ने अभी जाँचा नहीं है।',
  fr_share_text: 'AgriGuardian फसल जाँच: {title}. {body}',
};

const gu = {
  fr_cta_title: 'મારો પાક તપાસો', fr_cta_body: 'બીમાર પાનનો ફોટો લો અને થોડી સેકન્ડમાં મદદ મેળવો.', fr_camera: 'પાકનો ફોટો લો',
  fr_tab_home: 'હોમ', fr_tab_check: 'પાક તપાસ', fr_tab_fields: 'મારાં ખેતર', fr_tab_alerts: 'ચેતવણીઓ',
  fr_healthy_title: 'તમારો પાક તંદુરસ્ત દેખાય છે',
  fr_healthy_body: 'આ ફોટામાં કોઈ રોગ કે જીવાત મળી નથી.',
  fr_problem_title: 'સમસ્યા મળી: {name}',
  fr_problem_body: 'AI ને {name} ના લક્ષણો દેખાય છે. કોઈ દવા પર ખર્ચ કરતાં પહેલાં બીજા થોડા છોડ તપાસો.',
  fr_unsure_title: 'ખાતરી નથી – કૃપા કરીને બીજો ફોટો લો',
  fr_unsure_body: 'આ ફોટા પરથી AI નક્કી કરી શક્યું નથી. દિવસના પ્રકાશમાં અસરગ્રસ્ત પાનનો નજીકથી સ્પષ્ટ ફોટો લો.',
  fr_unhealthy_title: 'પાક બીમાર લાગે છે',
  fr_unhealthy_body: 'AI ને સમસ્યા દેખાય છે પણ આ ફોટા પરથી નામ કહી શકતું નથી. અસરગ્રસ્ત ભાગનો વધુ નજીકથી ફોટો લો.',
  fr_sure_high: 'AI ઘણું ખાતરીપૂર્વક છે', fr_sure_medium: 'AI થોડું ખાતરીપૂર્વક છે', fr_sure_low: 'AI બહુ ખાતરીપૂર્વક નથી',
  fr_steps_title: 'હવે શું કરવું',
  fr_step_check: 'ખેતરમાં ફરીને બીજા 5–10 છોડમાં આ જ લક્ષણો તપાસો.',
  fr_step_treat: 'સારવારના વિકલ્પો ખોલો અને દવા તથા માત્રા તમારા KVK અથવા ખેતીવાડી અધિકારી પાસે પાકી કરો.',
  fr_step_followup: '7 દિવસ પછી એ જ છોડનો નવો ફોટો લો જેથી સુધારો દેખાય.',
  fr_step_healthy_watch: 'દર અઠવાડિયે ખેતર તપાસતા રહો, ખાસ કરીને વરસાદ કે ભેજ પછી.',
  fr_step_retake: 'દિવસના પ્રકાશમાં, એક અસરગ્રસ્ત પાનની નજીકથી, છાંયો કે ધૂંધળાપણું વગર ફરી ફોટો લો.',
  fr_step_expert: 'શંકા હોય તો કિસાન કોલ સેન્ટર (મફત) પર ફોન કરીને લક્ષણો જણાવો.',
  fr_listen: 'સાંભળો', fr_stop: 'બંધ કરો', fr_call: 'કિસાન કોલ સેન્ટરને ફોન કરો', fr_share: 'WhatsApp પર મોકલો', fr_treat: 'સારવારના વિકલ્પો જુઓ',
  fr_details: 'નિષ્ણાતો માટે વિગતો', fr_draft_note: 'સ્થાનિક ભાષાનું લખાણ સ્વચાલિત અનુવાદ છે, હજી નિષ્ણાતે તપાસ્યું નથી.',
  fr_share_text: 'AgriGuardian પાક તપાસ: {title}. {body}',
};

const mr = {
  fr_cta_title: 'माझे पीक तपासा', fr_cta_body: 'आजारी पानाचा फोटो घ्या आणि काही सेकंदात मदत मिळवा.', fr_camera: 'पिकाचा फोटो घ्या',
  fr_tab_home: 'मुख्य', fr_tab_check: 'पीक तपासणी', fr_tab_fields: 'माझी शेती', fr_tab_alerts: 'सूचना',
  fr_healthy_title: 'तुमचे पीक निरोगी दिसते',
  fr_healthy_body: 'या फोटोत कोणताही रोग किंवा कीड आढळली नाही.',
  fr_problem_title: 'समस्या आढळली: {name}',
  fr_problem_body: 'AI ला {name} ची लक्षणे दिसत आहेत. कोणत्याही औषधावर खर्च करण्यापूर्वी आणखी काही झाडे तपासा.',
  fr_unsure_title: 'खात्री नाही – कृपया दुसरा फोटो घ्या',
  fr_unsure_body: 'या फोटोवरून AI ठरवू शकले नाही. दिवसाच्या उजेडात एका बाधित पानाचा जवळून स्पष्ट फोटो घ्या.',
  fr_unhealthy_title: 'पीक आजारी दिसते',
  fr_unhealthy_body: 'AI ला समस्या दिसते पण या फोटोवरून नाव सांगता येत नाही. बाधित भागाचा आणखी जवळून फोटो घ्या.',
  fr_sure_high: 'AI ला बऱ्यापैकी खात्री आहे', fr_sure_medium: 'AI ला थोडी खात्री आहे', fr_sure_low: 'AI ला फारशी खात्री नाही',
  fr_steps_title: 'आता काय करावे',
  fr_step_check: 'शेतात फिरून आणखी 5–10 झाडांवर हीच लक्षणे तपासा.',
  fr_step_treat: 'उपचाराचे पर्याय उघडा आणि औषध व मात्रा तुमच्या KVK किंवा कृषी अधिकाऱ्याकडून निश्चित करा.',
  fr_step_followup: '7 दिवसांनी त्याच झाडांचा नवीन फोटो घ्या म्हणजे सुधारणा कळेल.',
  fr_step_healthy_watch: 'दर आठवड्याला शेत तपासत रहा, विशेषतः पाऊस किंवा दमट हवामानानंतर.',
  fr_step_retake: 'दिवसाच्या उजेडात, एका बाधित पानाजवळून, सावली किंवा धूसरपणा न ठेवता पुन्हा फोटो घ्या.',
  fr_step_expert: 'शंका असल्यास किसान कॉल सेंटरला (मोफत) फोन करून लक्षणे सांगा.',
  fr_listen: 'ऐका', fr_stop: 'थांबवा', fr_call: 'किसान कॉल सेंटरला फोन करा', fr_share: 'WhatsApp वर पाठवा', fr_treat: 'उपचाराचे पर्याय पहा',
  fr_details: 'तज्ज्ञांसाठी तपशील', fr_draft_note: 'स्थानिक भाषेतील मजकूर स्वयंचलित भाषांतर आहे, अद्याप तज्ज्ञांनी तपासलेला नाही.',
  fr_share_text: 'AgriGuardian पीक तपासणी: {title}. {body}',
};

const te = {
  fr_cta_title: 'నా పంటను తనిఖీ చేయండి', fr_cta_body: 'జబ్బుపడిన ఆకు ఫోటో తీసి కొన్ని సెకన్లలో సహాయం పొందండి.', fr_camera: 'పంట ఫోటో తీయండి',
  fr_tab_home: 'హోమ్', fr_tab_check: 'పంట తనిఖీ', fr_tab_fields: 'నా పొలాలు', fr_tab_alerts: 'హెచ్చరికలు',
  fr_healthy_title: 'మీ పంట ఆరోగ్యంగా కనిపిస్తోంది', fr_healthy_body: 'ఈ ఫోటోలో ఏ వ్యాధి లేదా పురుగు కనిపించలేదు.',
  fr_problem_title: 'సమస్య కనిపించింది: {name}', fr_problem_body: 'AI కి {name} లక్షణాలు కనిపిస్తున్నాయి. మందులపై ఖర్చు చేసే ముందు మరికొన్ని మొక్కలను చూడండి.',
  fr_unsure_title: 'ఖచ్చితంగా తెలియదు – దయచేసి మరో ఫోటో తీయండి', fr_unsure_body: 'ఈ ఫోటో నుండి AI నిర్ణయించలేకపోయింది. పగటి వెలుతురులో ప్రభావిత ఆకును దగ్గరగా స్పష్టంగా ఫోటో తీయండి.',
  fr_unhealthy_title: 'పంట అనారోగ్యంగా ఉన్నట్లుంది', fr_unhealthy_body: 'AI కి సమస్య కనిపిస్తోంది కానీ ఈ ఫోటో నుండి పేరు చెప్పలేకపోతోంది. ప్రభావిత భాగాన్ని మరింత దగ్గరగా ఫోటో తీయండి.',
  fr_sure_high: 'AI కి బాగా నమ్మకం ఉంది', fr_sure_medium: 'AI కి కొంత నమ్మకం ఉంది', fr_sure_low: 'AI కి పెద్దగా నమ్మకం లేదు',
  fr_steps_title: 'ఇప్పుడు ఏమి చేయాలి',
  fr_step_check: 'పొలంలో తిరిగి మరో 5–10 మొక్కల్లో ఇవే లక్షణాలు ఉన్నాయా చూడండి.',
  fr_step_treat: 'చికిత్స ఎంపికలు తెరిచి, మందు మరియు మోతాదును మీ KVK లేదా వ్యవసాయ అధికారితో నిర్ధారించుకోండి.',
  fr_step_followup: '7 రోజుల తర్వాత అవే మొక్కల కొత్త ఫోటో తీయండి.',
  fr_step_healthy_watch: 'ప్రతి వారం పొలాన్ని గమనిస్తూ ఉండండి, ముఖ్యంగా వర్షం తర్వాత.',
  fr_step_retake: 'పగటి వెలుతురులో, నీడ లేకుండా, ఒక ప్రభావిత ఆకును దగ్గరగా మళ్లీ ఫోటో తీయండి.',
  fr_step_expert: 'సందేహం ఉంటే కిసాన్ కాల్ సెంటర్‌కు (ఉచితం) ఫోన్ చేసి లక్షణాలు చెప్పండి.',
  fr_listen: 'వినండి', fr_stop: 'ఆపండి', fr_call: 'కిసాన్ కాల్ సెంటర్‌కు ఫోన్ చేయండి', fr_share: 'WhatsApp లో పంపండి', fr_treat: 'చికిత్స ఎంపికలు చూడండి',
  fr_details: 'నిపుణుల కోసం వివరాలు', fr_draft_note: 'స్థానిక భాషా పాఠం ఆటోమేటిక్ అనువాదం, నిపుణులు ఇంకా తనిఖీ చేయలేదు.',
  fr_share_text: 'AgriGuardian పంట తనిఖీ: {title}. {body}',
};

const ta = {
  fr_cta_title: 'என் பயிரைச் சோதிக்கவும்', fr_cta_body: 'நோயுற்ற இலையைப் புகைப்படம் எடுத்து சில நொடிகளில் உதவி பெறுங்கள்.', fr_camera: 'பயிரைப் புகைப்படம் எடுக்கவும்',
  fr_tab_home: 'முகப்பு', fr_tab_check: 'பயிர் சோதனை', fr_tab_fields: 'என் வயல்கள்', fr_tab_alerts: 'எச்சரிக்கைகள்',
  fr_healthy_title: 'உங்கள் பயிர் ஆரோக்கியமாக உள்ளது', fr_healthy_body: 'இந்தப் புகைப்படத்தில் நோய் அல்லது பூச்சி எதுவும் காணப்படவில்லை.',
  fr_problem_title: 'பிரச்சனை கண்டறியப்பட்டது: {name}', fr_problem_body: 'AI க்கு {name} அறிகுறிகள் தெரிகின்றன. மருந்துக்கு செலவு செய்வதற்கு முன் மேலும் சில செடிகளைப் பாருங்கள்.',
  fr_unsure_title: 'உறுதியாகத் தெரியவில்லை – மற்றொரு புகைப்படம் எடுக்கவும்', fr_unsure_body: 'இந்தப் புகைப்படத்திலிருந்து AI முடிவு செய்ய முடியவில்லை. பகல் வெளிச்சத்தில் பாதிக்கப்பட்ட இலையை அருகில் தெளிவாக எடுக்கவும்.',
  fr_unhealthy_title: 'பயிர் நலமில்லாமல் தெரிகிறது', fr_unhealthy_body: 'AI க்கு பிரச்சனை தெரிகிறது ஆனால் பெயர் சொல்ல முடியவில்லை. பாதிக்கப்பட்ட பகுதியை அருகில் எடுக்கவும்.',
  fr_sure_high: 'AI க்கு நல்ல நம்பிக்கை உள்ளது', fr_sure_medium: 'AI க்கு ஓரளவு நம்பிக்கை உள்ளது', fr_sure_low: 'AI க்கு அதிக நம்பிக்கை இல்லை',
  fr_steps_title: 'இப்போது என்ன செய்வது',
  fr_step_check: 'வயலில் சுற்றி மேலும் 5–10 செடிகளில் இதே அறிகுறிகள் உள்ளதா பாருங்கள்.',
  fr_step_treat: 'சிகிச்சை விருப்பங்களைத் திறந்து, மருந்து மற்றும் அளவை உங்கள் KVK அல்லது வேளாண் அலுவலரிடம் உறுதிசெய்யுங்கள்.',
  fr_step_followup: '7 நாட்களுக்குப் பிறகு அதே செடிகளை மீண்டும் புகைப்படம் எடுக்கவும்.',
  fr_step_healthy_watch: 'ஒவ்வொரு வாரமும் வயலைக் கவனியுங்கள், குறிப்பாக மழைக்குப் பிறகு.',
  fr_step_retake: 'பகல் வெளிச்சத்தில், நிழல் இல்லாமல், ஒரு பாதிக்கப்பட்ட இலையை அருகில் மீண்டும் எடுக்கவும்.',
  fr_step_expert: 'சந்தேகம் இருந்தால் கிசான் அழைப்பு மையத்தை (இலவசம்) அழைத்து அறிகுறிகளைச் சொல்லுங்கள்.',
  fr_listen: 'கேளுங்கள்', fr_stop: 'நிறுத்து', fr_call: 'கிசான் அழைப்பு மையத்தை அழைக்கவும்', fr_share: 'WhatsApp இல் பகிரவும்', fr_treat: 'சிகிச்சை விருப்பங்களைப் பார்க்கவும்',
  fr_details: 'நிபுணர்களுக்கான விவரங்கள்', fr_draft_note: 'உள்ளூர் மொழி உரை தானியங்கி மொழிபெயர்ப்பு, நிபுணர் இன்னும் சரிபார்க்கவில்லை.',
  fr_share_text: 'AgriGuardian பயிர் சோதனை: {title}. {body}',
};

const pa = {
  fr_cta_title: 'ਮੇਰੀ ਫ਼ਸਲ ਜਾਂਚੋ', fr_cta_body: 'ਬਿਮਾਰ ਪੱਤੇ ਦੀ ਫ਼ੋਟੋ ਲਓ ਅਤੇ ਕੁਝ ਸਕਿੰਟਾਂ ਵਿੱਚ ਮਦਦ ਲਓ।', fr_camera: 'ਫ਼ਸਲ ਦੀ ਫ਼ੋਟੋ ਲਓ',
  fr_tab_home: 'ਘਰ', fr_tab_check: 'ਫ਼ਸਲ ਜਾਂਚ', fr_tab_fields: 'ਮੇਰੇ ਖੇਤ', fr_tab_alerts: 'ਚੇਤਾਵਨੀਆਂ',
  fr_healthy_title: 'ਤੁਹਾਡੀ ਫ਼ਸਲ ਤੰਦਰੁਸਤ ਲੱਗਦੀ ਹੈ', fr_healthy_body: 'ਇਸ ਫ਼ੋਟੋ ਵਿੱਚ ਕੋਈ ਬਿਮਾਰੀ ਜਾਂ ਕੀੜਾ ਨਹੀਂ ਮਿਲਿਆ।',
  fr_problem_title: 'ਸਮੱਸਿਆ ਮਿਲੀ: {name}', fr_problem_body: 'AI ਨੂੰ {name} ਦੇ ਲੱਛਣ ਦਿਸ ਰਹੇ ਹਨ। ਦਵਾਈ ਉੱਤੇ ਪੈਸੇ ਖ਼ਰਚਣ ਤੋਂ ਪਹਿਲਾਂ ਹੋਰ ਬੂਟੇ ਵੇਖੋ।',
  fr_unsure_title: 'ਪੱਕਾ ਨਹੀਂ – ਕਿਰਪਾ ਕਰਕੇ ਹੋਰ ਫ਼ੋਟੋ ਲਓ', fr_unsure_body: 'ਇਸ ਫ਼ੋਟੋ ਤੋਂ AI ਫ਼ੈਸਲਾ ਨਹੀਂ ਕਰ ਸਕਿਆ। ਦਿਨ ਦੀ ਰੌਸ਼ਨੀ ਵਿੱਚ ਪ੍ਰਭਾਵਿਤ ਪੱਤੇ ਦੀ ਨੇੜਿਓਂ ਸਾਫ਼ ਫ਼ੋਟੋ ਲਓ।',
  fr_unhealthy_title: 'ਫ਼ਸਲ ਬਿਮਾਰ ਲੱਗਦੀ ਹੈ', fr_unhealthy_body: 'AI ਨੂੰ ਸਮੱਸਿਆ ਦਿਸਦੀ ਹੈ ਪਰ ਨਾਂ ਨਹੀਂ ਦੱਸ ਸਕਦਾ। ਪ੍ਰਭਾਵਿਤ ਹਿੱਸੇ ਦੀ ਹੋਰ ਨੇੜਿਓਂ ਫ਼ੋਟੋ ਲਓ।',
  fr_sure_high: 'AI ਕਾਫ਼ੀ ਪੱਕਾ ਹੈ', fr_sure_medium: 'AI ਕੁਝ ਹੱਦ ਤੱਕ ਪੱਕਾ ਹੈ', fr_sure_low: 'AI ਬਹੁਤਾ ਪੱਕਾ ਨਹੀਂ',
  fr_steps_title: 'ਹੁਣ ਕੀ ਕਰੀਏ',
  fr_step_check: 'ਖੇਤ ਵਿੱਚ ਘੁੰਮ ਕੇ 5–10 ਹੋਰ ਬੂਟਿਆਂ ਵਿੱਚ ਇਹੀ ਲੱਛਣ ਵੇਖੋ।',
  fr_step_treat: 'ਇਲਾਜ ਦੇ ਵਿਕਲਪ ਖੋਲ੍ਹੋ ਅਤੇ ਦਵਾਈ ਤੇ ਮਾਤਰਾ ਆਪਣੇ KVK ਜਾਂ ਖੇਤੀ ਅਫ਼ਸਰ ਤੋਂ ਪੱਕੀ ਕਰੋ।',
  fr_step_followup: '7 ਦਿਨਾਂ ਬਾਅਦ ਉਨ੍ਹਾਂ ਹੀ ਬੂਟਿਆਂ ਦੀ ਨਵੀਂ ਫ਼ੋਟੋ ਲਓ।',
  fr_step_healthy_watch: 'ਹਰ ਹਫ਼ਤੇ ਖੇਤ ਵੇਖਦੇ ਰਹੋ, ਖ਼ਾਸ ਕਰਕੇ ਮੀਂਹ ਤੋਂ ਬਾਅਦ।',
  fr_step_retake: 'ਦਿਨ ਦੀ ਰੌਸ਼ਨੀ ਵਿੱਚ, ਛਾਂ ਤੋਂ ਬਿਨਾਂ, ਇੱਕ ਪ੍ਰਭਾਵਿਤ ਪੱਤੇ ਦੀ ਨੇੜਿਓਂ ਮੁੜ ਫ਼ੋਟੋ ਲਓ।',
  fr_step_expert: 'ਸ਼ੱਕ ਹੋਵੇ ਤਾਂ ਕਿਸਾਨ ਕਾਲ ਸੈਂਟਰ (ਮੁਫ਼ਤ) ਨੂੰ ਫ਼ੋਨ ਕਰਕੇ ਲੱਛਣ ਦੱਸੋ।',
  fr_listen: 'ਸੁਣੋ', fr_stop: 'ਰੋਕੋ', fr_call: 'ਕਿਸਾਨ ਕਾਲ ਸੈਂਟਰ ਨੂੰ ਫ਼ੋਨ ਕਰੋ', fr_share: 'WhatsApp ਉੱਤੇ ਭੇਜੋ', fr_treat: 'ਇਲਾਜ ਦੇ ਵਿਕਲਪ ਵੇਖੋ',
  fr_details: 'ਮਾਹਿਰਾਂ ਲਈ ਵੇਰਵੇ', fr_draft_note: 'ਸਥਾਨਕ ਭਾਸ਼ਾ ਦਾ ਪਾਠ ਆਪਣੇ-ਆਪ ਅਨੁਵਾਦ ਹੈ, ਮਾਹਿਰ ਨੇ ਅਜੇ ਜਾਂਚਿਆ ਨਹੀਂ।',
  fr_share_text: 'AgriGuardian ਫ਼ਸਲ ਜਾਂਚ: {title}. {body}',
};

export const FARMER_STRINGS = { en, hi, gu, mr, te, ta, pa };
// Overview, Crop health and Image analysis screen text (./screen-strings.js), same languages and draft status.
for (const [code, table] of Object.entries(FARMER_STRINGS)) Object.assign(table, SCREEN_STRINGS[code] || {});

// Local names for the conditions the AI reports (hi, gu, mr). Shown as "local (English)".
export const CONDITION_NAMES = {
  hi: {
    'Anthracnose': 'एन्थ्रेक्नोज़', 'Aphid': 'माहू (एफिड)', 'Bacterial Leaf Blight': 'जीवाणु पत्ती झुलसा', 'Blast': 'झोंका रोग (ब्लास्ट)',
    'Brown Spot': 'भूरा धब्बा रोग', 'Cercospora Leaf Spot': 'सर्कोस्पोरा पत्ती धब्बा', 'Curvularia Leaf Spot': 'कर्वुलेरिया पत्ती धब्बा',
    'Early Blight': 'अगेती झुलसा', 'Fall Armyworm': 'फॉल आर्मीवर्म', 'Fall Armyworm Symptoms': 'फॉल आर्मीवर्म के लक्षण', 'False Smut': 'आभासी कंड (फॉल्स स्मट)',
    'Iris Yellow Spot Virus': 'आइरिस पीला धब्बा विषाणु', 'Late Blight': 'पछेती झुलसा', 'Leaf Crinkle Virus': 'पत्ती सिकुड़न विषाणु',
    'Leaf Curl Virus': 'पत्ती मोड़क विषाणु (लीफ कर्ल)', 'Leaf Folder': 'पत्ती लपेटक', 'Leaf Miner': 'पत्ती सुरंगक (लीफ माइनर)',
    'Leaf Sheath Blight': 'पर्णच्छद झुलसा (शीथ ब्लाइट)', 'Maydis Leaf Blight': 'मेडिस पत्ती झुलसा', 'Mites': 'माइट (मकड़ी)',
    'Mosaic Virus': 'मोज़ेक विषाणु', 'Papaya Ring Spot Virus': 'पपीता रिंग स्पॉट विषाणु', 'Powdery Mildew': 'चूर्णिल आसिता (पाउडरी मिल्ड्यू)',
    'Rice Skipper': 'धान स्किपर', 'Rust': 'रतुआ (रस्ट)', 'Shoot and Fruit Borer': 'तना एवं फल छेदक', 'Sigatoka Leaf Spot': 'सिगाटोका पत्ती धब्बा',
    'Sorghum Downy Mildew': 'ज्वार मृदुरोमिल आसिता', 'Thrips': 'थ्रिप्स', 'Tikka Leaf Spot': 'टिक्का पत्ती धब्बा', 'Tungro': 'टुंग्रो विषाणु',
    'Turcicum Leaf Blight': 'टर्सिकम पत्ती झुलसा', 'White Stem Borer': 'सफ़ेद तना छेदक', 'Yellow Stem Borer': 'पीला तना छेदक',
  },
  gu: {
    'Anthracnose': 'એન્થ્રેકનોઝ', 'Aphid': 'મોલો (એફિડ)', 'Bacterial Leaf Blight': 'બેક્ટેરિયલ પાન સુકારો', 'Blast': 'કરમોડી (બ્લાસ્ટ)',
    'Brown Spot': 'બદામી ટપકાં', 'Cercospora Leaf Spot': 'સર્કોસ્પોરા પાનનાં ટપકાં', 'Curvularia Leaf Spot': 'કર્વુલારિયા પાનનાં ટપકાં',
    'Early Blight': 'આગોતરો સુકારો', 'Fall Armyworm': 'ફોલ આર્મીવોર્મ (લશ્કરી ઇયળ)', 'Fall Armyworm Symptoms': 'લશ્કરી ઇયળનાં લક્ષણો', 'False Smut': 'ખોટો અંગારિયો (ફોલ્સ સ્મટ)',
    'Iris Yellow Spot Virus': 'આઇરિસ પીળાં ટપકાં વાયરસ', 'Late Blight': 'પાછોતરો સુકારો', 'Leaf Crinkle Virus': 'પાન કરચલી વાયરસ',
    'Leaf Curl Virus': 'કોકડવા (લીફ કર્લ) વાયરસ', 'Leaf Folder': 'પાન વાળનારી ઇયળ', 'Leaf Miner': 'પાનમાં સુરંગ કરનાર (લીફ માઇનર)',
    'Leaf Sheath Blight': 'પર્ણચ્છદ સુકારો (શીથ બ્લાઇટ)', 'Maydis Leaf Blight': 'મેડિસ પાન સુકારો', 'Mites': 'પાનકથીરી (માઇટ)',
    'Mosaic Virus': 'મોઝેક વાયરસ', 'Papaya Ring Spot Virus': 'પપૈયા રિંગ સ્પોટ વાયરસ', 'Powdery Mildew': 'ભૂકી છારો (પાવડરી મિલ્ડ્યુ)',
    'Rice Skipper': 'ડાંગર સ્કિપર', 'Rust': 'ગેરુ (રસ્ટ)', 'Shoot and Fruit Borer': 'ડૂંખ અને ફળ કોરી ખાનાર ઇયળ', 'Sigatoka Leaf Spot': 'સિગાટોકા પાનનાં ટપકાં',
    'Sorghum Downy Mildew': 'જુવાર તળછારો', 'Thrips': 'થ્રિપ્સ', 'Tikka Leaf Spot': 'ટિક્કા પાનનાં ટપકાં', 'Tungro': 'ટુંગ્રો વાયરસ',
    'Turcicum Leaf Blight': 'ટર્સિકમ પાન સુકારો', 'White Stem Borer': 'સફેદ ગાભમારાની ઇયળ', 'Yellow Stem Borer': 'પીળી ગાભમારાની ઇયળ',
  },
  mr: {
    'Anthracnose': 'करपा (अँथ्रॅक्नोज)', 'Aphid': 'मावा (एफिड)', 'Bacterial Leaf Blight': 'जिवाणूजन्य करपा', 'Blast': 'करपा (ब्लास्ट)',
    'Brown Spot': 'तपकिरी ठिपके', 'Cercospora Leaf Spot': 'सर्कोस्पोरा पानावरील ठिपके', 'Curvularia Leaf Spot': 'कर्व्युलेरिया पानावरील ठिपके',
    'Early Blight': 'लवकर येणारा करपा', 'Fall Armyworm': 'लष्करी अळी (फॉल आर्मीवर्म)', 'Fall Armyworm Symptoms': 'लष्करी अळीची लक्षणे', 'False Smut': 'खोटी काणी (फॉल्स स्मट)',
    'Iris Yellow Spot Virus': 'आयरिस पिवळे ठिपके विषाणू', 'Late Blight': 'उशिरा येणारा करपा', 'Leaf Crinkle Virus': 'पान सुरकुती विषाणू',
    'Leaf Curl Virus': 'पर्णगुच्छ / पान मुरडा विषाणू', 'Leaf Folder': 'पान गुंडाळणारी अळी', 'Leaf Miner': 'पाने पोखरणारी अळी (लीफ मायनर)',
    'Leaf Sheath Blight': 'पर्णकोष करपा (शीथ ब्लाइट)', 'Maydis Leaf Blight': 'मेडिस पान करपा', 'Mites': 'कोळी (माइट)',
    'Mosaic Virus': 'मोझॅक विषाणू', 'Papaya Ring Spot Virus': 'पपई रिंग स्पॉट विषाणू', 'Powdery Mildew': 'भुरी (पावडरी मिल्ड्यू)',
    'Rice Skipper': 'भात स्किपर', 'Rust': 'तांबेरा (रस्ट)', 'Shoot and Fruit Borer': 'शेंडा व फळ पोखरणारी अळी', 'Sigatoka Leaf Spot': 'सिगाटोका पानावरील ठिपके',
    'Sorghum Downy Mildew': 'ज्वारी केवडा', 'Thrips': 'फुलकिडे (थ्रिप्स)', 'Tikka Leaf Spot': 'टिक्का पानावरील ठिपके', 'Tungro': 'टुंग्रो विषाणू',
    'Turcicum Leaf Blight': 'टर्सिकम पान करपा', 'White Stem Borer': 'पांढरी खोडकीड', 'Yellow Stem Borer': 'पिवळी खोडकीड',
  },
};
