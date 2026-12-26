// Adapt the VTube Studio NDI settings request to the active capture controller.
const controllerWrites = new WeakMap();

export function buildNDICommand(controller) {
    const booleanFields = ['ndiActive', 'useNDI5', 'useCustomResolution'];

    async function readStatus() {
        const state = await controller.status();
        if (state?.ok === false) throw Error(state.error || 'NDI status is unavailable.');
        if (!state || booleanFields.some(field => typeof state[field] !== 'boolean')
            || !Number.isInteger(state.customWidthNDI) || !Number.isInteger(state.customHeightNDI)) {
            throw Error('The NDI controller could not report its current configuration.');
        }
        return {ndiActive: state.ndiActive, useNDI5: state.useNDI5,
            useCustomResolution: state.useCustomResolution,
            customWidthNDI: state.customWidthNDI, customHeightNDI: state.customHeightNDI};
    }

    return async function configureNDI(data = {}) {
        let reservedWrite = null;
        try {
            if (!controller || typeof controller.status !== 'function'
                || typeof controller.configure !== 'function') {
                throw Error('NDI capture controls are unavailable in this window.');
            }
            if (!data || typeof data !== 'object' || Array.isArray(data)) {
                throw Error('NDI configuration must be an object.');
            }
            if (data.setNewConfig !== undefined && typeof data.setNewConfig !== 'boolean') {
                throw Error('setNewConfig must be true or false.');
            }
            let current = await readStatus();
            if (data.setNewConfig) {
                for (const field of booleanFields) {
                    if (data[field] !== undefined && typeof data[field] !== 'boolean') {
                        throw Error(`${field} must be true or false.`);
                    }
                }
                const config = {...current};
                for (const field of booleanFields) {
                    if (data[field] !== undefined) config[field] = data[field];
                }
                if (config.useNDI5 !== current.useNDI5) {
                    throw Error('Switching NDI runtime versions is unavailable. Use the installed runtime version.');
                }
                const width = data.customWidthNDI;
                const height = data.customHeightNDI;
                const retainResolution = (width === undefined && height === undefined)
                    || (width === -1 && height === -1);
                if (!retainResolution) {
                    if (!Number.isInteger(width) || !Number.isInteger(height)
                        || width < 256 || width > 8192 || height < 256 || height > 8192
                        || width % 16 !== 0 || height % 8 !== 0) {
                        throw Error('NDI dimensions must be 256–8192, with width divisible by 16 and height by 8. Use -1 for both to retain the resolution.');
                    }
                    if (width > 2560 || height > 2560) {
                        throw Error('Sakura NDI output supports dimensions up to 2560 pixels.');
                    }
                    config.customWidthNDI = width;
                    config.customHeightNDI = height;
                }
                const previous = controllerWrites.get(controller);
                if (previous?.pending || (previous?.lastSuccess !== undefined
                    && Date.now() - previous.lastSuccess < 3000)) {
                    throw Error('NDIConfigCooldownNotOver. Wait 3 seconds between NDI configuration changes.');
                }
                reservedWrite = {pending: true, lastSuccess: previous?.lastSuccess};
                controllerWrites.set(controller, reservedWrite);
                const result = await controller.configure(config);
                if (result?.ok === false) throw Error(result.error || 'NDI configuration failed.');
                reservedWrite.lastSuccess = Date.now();
                current = await readStatus();
            }
            return {ok: true, data: {setNewConfig: false, ...current}};
        } catch (error) {
            return {ok: false, error: error.message || String(error)};
        } finally {
            if (reservedWrite) reservedWrite.pending = false;
        }
    };
}
