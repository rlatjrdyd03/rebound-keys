// 공개 배포 파일의 허용 목록. 답지·검증기·작업 파일을 포함하지 않도록 폴더 전체를 복사하지 않는다.
// 출력은 저장소 밖에 두고 기존 .opengame 연결 정보를 유지한다. 새 런타임 의존성은 이 목록에 추가한다.
const fs=require('fs'),path=require('path');
const root=path.resolve(__dirname,'..'),out=path.join(process.env.LOCALAPPDATA,'rebound-opengame','build');
fs.mkdirSync(path.join(out,'vendor'),{recursive:true});
for(const name of ['index.html','daily-puzzles.js','rebound-audio.js','opengame-integration.js','opengame.json','vendor/opengame.js','vendor/OPENGAME-LICENSE.txt','vendor/README.md'])fs.copyFileSync(path.join(root,name),path.join(out,name));
console.log('Packaged runtime and SDK files only; deployment link preserved.');
