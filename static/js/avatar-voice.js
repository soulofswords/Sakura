// Avatar gender voice helpers. Keep generic chest/spine bones from being
// mistaken for authored breast bones on either VRM or PMX rigs.
const BREAST_BONE = /(?:胸|乳|おっぱい|bust|breast|boob|oppai)/i;
const GENERIC_CHEST_BONE = /^(?:chest|spine\d*|胸|上半身\d*)$/i;

export function isBreastBoneName(name) {
    if (typeof name !== 'string') return false;
    const trimmed = name.trim();
    return !!trimmed && !GENERIC_CHEST_BONE.test(trimmed) && BREAST_BONE.test(trimmed);
}

export function detectAvatarVoiceGender(boneNames, format) {
    const kind = String(format || '').toLowerCase();
    if (kind !== 'vrm' && kind !== 'pmx') return null;
    return Array.from(boneNames || []).some(isBreastBoneName) ? 'female' : 'male';
}

export function avatarVoiceRequest(text, gender, extra = {}) {
    const payload = { ...extra, text };
    if (gender === 'female' || gender === 'male') payload.avatar_gender = gender;
    return payload;
}
