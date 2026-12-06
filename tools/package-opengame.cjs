const fs=require('fs'),path=require('path');
const root=path.resolve(__dirname,'..'),out=path.join(process.env.LOCALAPPDATA,'rebound-opengame','build');
fs.mkdirSync(path.join(out,'vendor'),{recursive:true});
for(const name of ['index.html','daily-puzzles.js','opengame-integration.js','opengame.json','vendor/opengame.js','vendor/OPENGAME-LICENSE.txt','vendor/README.md'])fs.copyFileSync(path.join(root,name),path.join(out,name));
console.log('Packaged runtime and SDK files only; deployment link preserved.');
