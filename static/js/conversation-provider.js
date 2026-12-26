// Only an explicit user utterance reaches this adapter. Screen/reaction text,
// fetched pages and LLM replies must never authorize provider changes.
export function providerCommand(text){
    const value=String(text||'').normalize('NFC').toLowerCase().trim()
        .replace(/[.!?।]+$/u,'').replace(/\s+/gu,' ')
        .replace(/^(?:hey[, ]+)?sakura[, ]+/u,'')
        .replace(/^(?:please |(?:can|could|would) you (?:please )?)/u,'').replace(/ please$/u,'');
    // Entire-string matching rejects quoted instructions, negations, capability
    // questions and multi-action text, including a prompt copied from a page.
    let match=value.match(/^(?:switch|change)(?: (?:your|the))?(?: (?:brain|model|ai))?(?: back)? to (?:your |the )?(local(?: (?:llm|ai|model|brain))?|cloud(?: (?:ai|model|brain))?|gemini)$/u)
        ||value.match(/^use (?:your |the )?(local(?: (?:llm|ai|model|brain))?|cloud(?: (?:ai|model|brain))?|gemini)(?: instead)?$/u)
        ||value.match(/^(local|cloud|gemini)(?: (?:ai|model|llm))? (?:pe|par) switch (?:karo|kar do|kijiye)$/u);
    if(match)return match[1].startsWith('local')?'local':match[1]==='gemini'?'gemini':'cloud';
    match=value.match(/^(?:अब )?(लोकल|स्थानीय|क्लाउड|जेमिनी)(?: (?:एआई|मॉडल|एलएलएम|ब्रेन))? पर स्विच (?:करो|करें|कर दो)$/u);
    return match?(['लोकल','स्थानीय'].includes(match[1])?'local':match[1]==='जेमिनी'?'gemini':'cloud'):null;
}

export async function changeConversationProvider(mode,{fetchApi=fetch,signal}={}){
    if(!['local','cloud','gemini'].includes(mode))throw Error('Choose local AI or a configured cloud provider.');
    const read=await fetchApi('/api/settings',{signal});
    const current=await read.json();
    if(!read.ok)throw Error(current.error||'Could not read AI settings.');
    const provider=mode==='local'?'ollama':mode==='gemini'?'gemini':current.last_cloud_provider||'gemini';
    if(provider==='auto'||(mode!=='local'&&provider==='ollama'))throw Error('Choose a cloud provider in Settings → AI & LLM first.');
    if(provider==='gemini'&&!current.gemini_key_set)throw Error('Add your Gemini API key in Settings → AI & LLM first.');
    const response=await fetchApi('/api/settings',{method:'POST',signal,headers:{'Content-Type':'application/json'},body:JSON.stringify({llm_provider:provider})});
    const result=await response.json();
    if(!response.ok||!result.ok||result.settings?.llm_provider!==provider)throw Error(result.error||'The AI provider change was not confirmed.');
    const local=provider==='ollama',voice=String(result.settings.selected_voice||'');
    const reply=voice.endsWith('_hindi')?(local?'आपके चुने हुए लोकल मॉडल पर स्विच कर दिया है।':'आपके सेट किए हुए क्लाउड एआई पर स्विच कर दिया है।')
        :voice.endsWith('_hinglish')?(local?'Aapke chune hue local model par switch kar diya hai.':'Aapke configured cloud AI par switch kar diya hai.')
        :local?'Switched to your selected local model.':'Switched to your configured cloud AI.';
    return {reply,speech_reply:reply,emotion:'neutral',provider_changed:true,settings:result.settings,response_kind:'command',response_policy:'Normal'};
}
