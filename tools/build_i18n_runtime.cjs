// Rebuild only the shared dictionary/runtime. Do not rerun the original HTML migration.
const fs = require('fs');
const path = require('path');
const root = path.join(__dirname,'..');
const catalog = JSON.parse(fs.readFileSync(path.join(__dirname,'ui_translation_catalog.json'),'utf8'));
const runtime = fs.readFileSync(path.join(__dirname,'i18n_runtime.js'),'utf8');
fs.writeFileSync(path.join(root,'static/i18n.js'),'/* VisionCore interface and event display translations. Local CPU event translation. */\n(() => {\nconst EN = '+JSON.stringify(catalog,null,2)+';\n'+runtime+'\n})();\n');
