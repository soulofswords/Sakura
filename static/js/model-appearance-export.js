export const MAX_APPEARANCE_EXPORT_BYTES = 64 * 1024 * 1024;
export const MAX_REPLACEMENT_BYTES = 16 * 1024 * 1024;
const MAX_ENTRIES = 512;

function base64(bytes) {
    let binary = '';
    for (let offset = 0; offset < bytes.length; offset += 0x8000) {
        binary += String.fromCharCode(...bytes.subarray(offset, Math.min(offset + 0x8000, bytes.length)));
    }
    return btoa(binary);
}

export async function sha256Hex(buffer) {
    if (!(buffer instanceof ArrayBuffer) || buffer.byteLength === 0) throw Error('The loaded model file could not be read.');
    const digest = await crypto.subtle.digest('SHA-256', buffer);
    return Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('');
}

export async function createAppearanceExport({ modelKey, modelType, modelSha256, colors = {}, colorEntries = [], remapEntries = [], loadTexture }) {
    if (typeof modelKey !== 'string' || !modelKey.trim() || modelKey.length > 2048) throw Error('A model identity is required.');
    if (!['PMX', 'VRM', 'Live2D'].includes(modelType)) throw Error('Unsupported model type.');
    if (!/^[a-f0-9]{64}$/i.test(modelSha256 || '')) throw Error('The model SHA-256 identity is invalid.');
    if (!colors || typeof colors !== 'object' || Array.isArray(colors)) throw Error('Appearance settings are invalid.');
    if (colorEntries.length > MAX_ENTRIES || remapEntries.length > MAX_ENTRIES) throw Error('This model has too many editable parts to export safely.');
    const byId = new Map(colorEntries.map(entry => [entry.id, entry]));
    const parts = new Map();
    for (const [id, value] of Object.entries(colors)) {
        const entry = byId.get(id);
        if (!entry || !value || !/^#[0-9a-f]{6}$/i.test(value.color || '') || !Number.isFinite(Number(value.strength)) || !Number.isFinite(Number(value.opacity))) continue;
        const strength = Number(value.strength), opacity = Number(value.opacity);
        if (strength < 0 || strength > 1 || opacity < 0 || opacity > 2) continue;
        const sourceIndex = Number(String(id).match(/^(?:mat|art|atlas):(\d+)$/)?.[1]);
        parts.set(id, { id, sourceIndex: Number.isInteger(sourceIndex) ? sourceIndex : -1, name: String(entry.name || '').slice(0, 256), kind: entry.kind === 'art' ? 'art' : 'material', color: value.color, strength, opacity });
    }
    if (typeof loadTexture === 'function') {
        for (const entry of remapEntries) {
            if (!entry || typeof entry.id !== 'string') continue;
            const blob = await loadTexture(entry.id);
            if (!blob) continue;
            if (!(blob instanceof Blob) || blob.size < 1 || blob.size > MAX_REPLACEMENT_BYTES) throw Error('A saved replacement texture exceeds the 16 MB export limit.');
            const sourceIndex = Number(String(entry.id).match(/^(?:mat|art|atlas):(\d+)$/)?.[1]);
            const item = parts.get(entry.id) || { id: entry.id, sourceIndex: Number.isInteger(sourceIndex) ? sourceIndex : -1, name: String(entry.name || '').slice(0, 256), kind: entry.kind === 'atlas' ? 'atlas' : 'material' };
            item.textureName = String(entry.name || '').slice(0, 256);
            item.textureBase64 = base64(new Uint8Array(await blob.arrayBuffer()));
            parts.set(entry.id, item);
        }
    }
    const result = { format: 'sakura-appearance-export', version: 1, modelKey: modelKey.trim(), modelType, modelSha256: modelSha256.toLowerCase(), parts: [...parts.values()] };
    if (result.parts.length > MAX_ENTRIES) throw Error('This model has too many saved appearance overrides to export safely.');
    if (new TextEncoder().encode(JSON.stringify(result)).length > MAX_APPEARANCE_EXPORT_BYTES) throw Error('The appearance export exceeds 64 MB. Export fewer or smaller textures.');
    return result;
}
