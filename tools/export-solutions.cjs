// 관리용 전체 답지 생성기. 저장된 par와 탐색 길이를 비교하고 입력을 재생한 뒤 결과를 쓴다.
// index.html의 함수 경계 문자열로 코드를 추출하므로 함수명·배치 변경 시 slice 구간도 확인한다.
// 출력은 저장소 상위의 REBOUND-answers.*이며 공개 런타임 패키지에는 포함하지 않는다.
const fs=require('fs'),vm=require('vm'),path=require('path'),crypto=require('crypto');
const root=path.resolve(__dirname,'..');const html=fs.readFileSync(path.join(root,'index.html'),'utf8');
const slice=(a,b)=>html.slice(html.indexOf(a),html.indexOf(b));
const c=vm.createContext({});vm.runInContext([slice('const DIRS = {','const LOCAL_EXTRA_STAGES'),slice('const CHAPTER_DEFS = [','function stageKey('),slice('function buildStaticMap(','function loadMapData('),slice('function solveStageBFS(','let activeSolverTask'),'globalThis.g={STAGES,CHAPTER_DEFS,buildStaticMap,stepState,solveLargeStageAStar}'].join('\n'),c);
const g=c.g,arrows={U:'↑',D:'↓',L:'←',R:'→'},out=[];
for(let i=0;i<g.STAGES.length;i++){
 const stage=g.STAGES[i],r=g.solveLargeStageAStar(stage.map,2000000);
 if(r.status!=='solved')throw Error(`Stage ${i}: ${r.status}`);
 if(r.moves!==stage.par)throw Error(`Stage ${i}: solved=${r.moves} storedPar=${stage.par}`);
 let s={px:-1,py:-1,crs:[],cks:[],rts:[],rsts:[],locks:{U:false,D:false,L:false,R:false}},goal;
 stage.map.forEach((row,y)=>[...row].forEach((ch,x)=>{const p=`${x},${y}`;if(ch==='@'){s.px=x;s.py=y;}if(ch==='★')goal=[x,y];if(ch==='□'||ch==='■')s.crs.push([x,y,ch==='■']);if(ch==='▤')s.cks.push(p);if(ch==='↻')s.rts.push(p);if(ch==='◇')s.rsts.push(p);}));
 const map=g.buildStaticMap(stage.map);
 for(const k of r.path){const n=g.stepState(s.px,s.py,s.crs,s.cks,s.rts,s.rsts,s.locks,k,map);s={px:n.px,py:n.py,crs:n.crs,cks:n.cks,rts:n.rts,rsts:n.rsts,locks:n.locks};}
 if(s.px!==goal[0]||s.py!==goal[1])throw Error(`Replay failed ${i}`);
 const ch=g.CHAPTER_DEFS.find(ch=>i>=ch.start&&i<ch.end);const label=`${ch.label}-${String(i-ch.start+1).padStart(2,'0')}`;
 const answer=r.path.map(k=>arrows[k]).join('').match(/.{1,4}/gu).join(' ');
 out.push({chapter:ch.label,label,moves:r.moves,answer,path:r.path,map:stage.map});console.log(label,r.moves);
 fs.writeFileSync(path.join(root,'..','REBOUND-answers.json'),JSON.stringify(out,null,2));
}
let text='REBOUND 전체 챕터 최단 입력 답지\n\n화살표는 실제 이동 방향이 아니라 누를 방향키입니다.\n각 맵을 초기화한 상태에서 입력하세요. 벽에 막히는 입력도 생략하지 마세요.\n4개 입력마다 공백으로 구분했습니다.\n\n';let last='';
for(const r of out){if(r.chapter!==last){last=r.chapter;text+=`\n[${last}]\n\n`;}text+=`${r.label} · ${r.moves}수\n${r.answer}\n\n`;}
fs.writeFileSync(path.join(root,'..','REBOUND-answers.txt'),'\uFEFF'+text,'utf8');
console.log('DONE',out.length,'maps, all optimal lengths and replays verified.');
