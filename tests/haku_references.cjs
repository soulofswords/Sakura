// Read only local PMX geometry and material indices with Sakura's shipped parser.
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const context = vm.createContext({console, TextDecoder});
const parser = fs.readFileSync('static/vendor/three/examples/jsm/libs/mmdparser.module.js', 'utf8');
vm.runInContext(parser.replace('export { MMDParser, CharsetEncoder, Parser };',
                               'globalThis.Parser=Parser;'), context);

const root = process.argv[2];
const report = [];
function scan(dir) {
    for (const entry of fs.readdirSync(dir, {withFileTypes:true})) {
        if (entry.isSymbolicLink()) continue;
        const file = path.join(dir, entry.name);
        if (entry.isDirectory()) {
            scan(file);
            continue;
        }
        if (!entry.isFile() || !file.toLowerCase().endsWith('.pmx')) continue;
        const bytes = fs.readFileSync(file);
        const data = new context.Parser().parsePmx(
            bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength), true);
        report.push({
            file: 'models/' + path.relative(root, file).split(path.sep).join('/'),
            textures: data.textures,
            materials: data.materials.map(m => ({
                texture: m.textureIndex, sphere: m.envTextureIndex,
                sphereMode: m.envFlag, toon: m.toonFlag === 0 ? m.toonIndex : -1
            })),
            badVertices: data.vertices.filter(v => !v.position.every(Number.isFinite)).length,
            badFaces: data.faces.filter(f => f.indices.some(i => i < 0 || i >= data.vertices.length)).length
        });
    }
}
scan(root);
process.stdout.write(JSON.stringify(report));
