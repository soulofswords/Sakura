export function isSpeechInterrupt(text, wakePhrase = 'hey sakura') {
    let value=String(text).toLowerCase().replace(/[,.!?।]/gu,' ').replace(/\s+/gu,' ').trim();
    const wake=String(wakePhrase).toLowerCase().trim();
    if(wake && value.startsWith(wake+' '))value=value.slice(wake.length).trim();
    const command='(?:please )?(?:stop(?: speaking| talking)?|wait(?: a second| a moment)?|hold on|pause|(?:ज़रा |जरा )?रुको(?: ज़रा| जरा)?|रुक जाओ|बस(?: करो)?|ruko(?: zara)?|ruk jao)(?: please)?';
    return new RegExp('^(?:'+command+')(?:\\s+(?:'+command+')){0,5}$','u').test(value);
}

// Keep the next question in the same utterance when the user barges in.
export function parseSpeechInterrupt(text, wakePhrase = 'hey sakura') {
    if (isSpeechInterrupt(text, wakePhrase)) return {followup:''};
    let value=String(text).trim();
    const wake=String(wakePhrase).trim();
    const separator=value.slice(wake.length).match(/^[\s,.!?।:;-]+/u);
    if(wake && value.slice(0,wake.length).toLowerCase()===wake.toLowerCase() && separator)value=value.slice(wake.length+separator[0].length);
    const command='(?:please\\s+)?(?:stop(?:\\s+(?:speaking|talking))?|wait(?:\\s+(?:a second|a moment))?|hold on|pause|(?:ज़रा\\s+|जरा\\s+)?रुको|रुक जाओ|बस करो|ruko(?: zara)?|ruk jao)(?![\\p{L}\\p{M}\\p{N}])';
    const prefix=new RegExp('^(?:'+command+')[\\s,.!?।:;—–-]*(?:(?:'+command+')[\\s,.!?।:;—–-]*){0,5}','iu').exec(value);
    if(!prefix)return null;
    const followup=value.slice(prefix[0].length).replace(/^(?:and\s+)?(?:please\s+)?/iu,'').trim();
    const repeated=new RegExp('^(?:(?:'+command+')[\\s,.!?।:;—–-]+){2}','iu').test(value);
    if(repeated)return {followup};
    if(!/^(?:what|why|how|when|where|which|who|tell me|explain|can you|could you|do you|did you|is it|are you|मुझे|बताओ|क्या|क्यों|कैसे|कब|कहाँ|kya|kyun|kaise|batao)(?![\p{L}\p{M}\p{N}])/iu.test(followup))return null;
    return {followup};
}

// A short text reference supplements browser echo cancellation. Record only
// phrases entering playback, not model output that has not been spoken.
export function createPlaybackEchoGuard(now=()=>Date.now()) {
    const phrases=[];
    const words=text=>String(text).normalize('NFKC').toLowerCase().match(/[\p{L}\p{M}\p{N}]+/gu)||[];
    return {
        remember(text){
            const tokens=words(text);
            if(tokens.length<4)return;
            const started=now(),phrase={text:tokens.join(' '),started,until:started+60000};phrases.push(phrase);
            if(phrases.length>8)phrases.shift();
            return phrase;
        },
        finish(phrase=phrases.at(-1)){if(phrase)phrase.until=Math.min(phrase.until,now()+1800);},
        matches(text,capturedAt=now()){
            const tokens=words(text);if(tokens.length<4)return false;
            const candidate=tokens.join(' ');
            return phrases.some(p=>capturedAt>=p.started&&capturedAt<=p.until&&(' '+p.text+' ').includes(' '+candidate+' '));
        },
    };
}

// Runs only while speech plays and the user has enabled/used microphone input.
// Non-command audio is discarded; it never becomes a new chat message.
export function createSpeechInterrupt({createMic,allowed,wakePhrase,interrupt,recognize,isEcho=()=>false}) {
    let mic=null,epoch=0;
    function stop(){++epoch;mic?.stop();mic=null;}
    async function start(deviceId='') {
        if(mic || !allowed())return;
        const token=++epoch;
        mic=createMic(async blob=>{
            try{
                const capturedAt=Date.now();
                const text=await recognize(blob);
                const command=parseSpeechInterrupt(text,wakePhrase());
                if(token===epoch && allowed() && command && !isEcho(text,capturedAt))await interrupt(command.followup);
            }catch(_){/* A failed command check must not interrupt playback. */}
        },()=>{}, {minimumSpeechMs:120,pauseMs:300,maximumMs:3000});
        try{await mic.start(deviceId);}catch(_){if(token===epoch)stop();}
    }
    return {start,stop};
}
