export function splitSpeech(text) {
    const normalized = text.trim().replace(/\s+/gu, ' ');
    if (!normalized) return [];
    // Never merge the first short sentence with later details: a CPU status
    // answer should start speaking the CPU value while RAM/GPU speech prepares.
    // Keep the opening small so local TTS can start before the entire reply
    // finishes rendering. Prefer sentence boundaries over arbitrary cuts.
    if (normalized.length <= 48) return [normalized];
    const sentences = normalized.split(/(?<=[.!?।…])\s+/u).filter(Boolean);
    const chunks = [];
    for (const sentence of sentences) {
        // Keep a short complete thought together so Hindi/Hinglish intonation
        // does not restart halfway through it. Long thoughts still stream.
        if(sentence.length<=72){chunks.push(sentence);continue;}
        const words=sentence.split(/\s+/u);
        while(words.length){
            const limit=chunks.length===0?48:72;
            let count=0,size=0,clause=0;
            while(count<words.length){
                const next=size+(count?1:0)+words[count].length;
                if(count&&next>limit)break;
                size=next;count++;
                if(size>=limit*.45&&/[,;:—–]$/u.test(words[count-1]))clause=count;
            }
            // Prefer a real pause to an arbitrary mid-clause word boundary.
            if(count<words.length&&clause)count=clause;
            chunks.push(words.splice(0,count).join(' '));
        }
    }
    const phrases = [];
    for (const chunk of chunks) {
        const last = phrases.length - 1;
        if (last > 0 && phrases[last].length < 36 && !/[,;:—–]$/u.test(phrases[last]) && phrases[last].length + chunk.length + 1 <= 72) phrases[last] += ' ' + chunk;
        else phrases.push(chunk);
    }
    return phrases;
}

// Prepare one phrase ahead while the current phrase plays, in original order.
export async function speakPhrases(text, generate, play, isCurrent) {
    const chunks = splitSpeech(text);
    const pending = new Map();
    const prepare = index => {
        if (index < chunks.length && isCurrent()) {
            pending.set(index, Promise.resolve().then(() => generate(chunks[index]))
                .then(audio => ({ audio }), error => ({ error })));
        }
    };
    prepare(0);
    for (let index = 0; index < chunks.length && isCurrent(); index++) {
        const result = await pending.get(index);
        pending.delete(index);
        if (!isCurrent()) return;
        if (result.error) throw result.error;
        // Kokoro serializes inference to avoid CPU contention with tracking.
        // Give the first phrase priority, then synthesize one ahead as it plays.
        prepare(index + 1);
        await play(result.audio, index === 0, chunks[index]);
    }
}
