'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const archive=JSON.parse(fs.readFileSync(__dirname+'/../data/cosmo_seasons/1024.json','utf8'),
 (_,v)=>v&&v.$module?{...require('../data/boss_modules/'+v.$module+'.json'),...v}:v);
const G=archive,C=require('../cosmo_raid'),D=require('../cosmo_direct'),S=require('../cosmo_search');
const season={id:G.season.id,levelMax:18,bosses:G.bosses};
const keys=['gwen','fei','amora','tyria'],roster=keys.map(key=>({key,cls:'캐스터'}));
const results=Object.fromEntries(keys.map(key=>[key,{power:1000,stats:{atk:1000},combat:{}}]));
const settings={...G.search,steps:Object.fromEntries(G.bosses.map(b=>[b.key,C.stepRow(b).step]))};
const cls=Object.fromEntries(roster.map(r=>[r.key,r.cls]));
function direct(c=D){
 let state=c.create(season);
 for(const [slot,key] of keys.entries())state=c.edit(state,{type:'draft',boss:'carnelia',action:{type:'put',key,slot}});
 state=c.edit(state,{type:'level',boss:'carnelia',level:6});
 const shared=c.share(state);assert.equal(shared.seasonId,1024);
 assert(!Object.hasOwn(shared.teams.carnelia,'step'));
 state=c.restore(shared,season);
 const jobs=c.jobs(state,{roster,boss:'carnelia'});
 assert.equal(jobs.length,1);assert.deepEqual(jobs[0].options.cosmo_raid,{boss:'carnelia',step:1,level:6});
 const old=c.restore({...shared,seasonId:1023},season);
 assert(old.teams.carnelia.draft.slots.every(x=>x===null));
}
direct();
const jobs=S.bossJobs(settings,'carnelia',6,[keys],results,cls);
assert.equal(jobs[0].options.cosmo_raid.step,1);
assert.equal(jobs[0].options.cosmo_raid.level,6);
for(const b of G.bosses){
 assert.equal(b.sim,true);
 assert.equal(C.stepRow(b).step,1);assert.equal(C.stepRow(b).stage,3);
 assert.throws(()=>C.stepRow(b,3));
 assert.throws(()=>C.cosmoScore(G,6,.5,0,4,false,b.key,3));
 assert(C.cosmoScore(G,6,.5,0,4,false,b.key,1)>C.cosmoScore(G,0,.5,0,4,false,b.key,1));
}
assert.deepEqual(G.bosses.filter(b=>b.sim===false),[]);
const allBossJobs=G.bosses.flatMap(b=>S.bossJobs(settings,b.key,18,[keys],results,cls));
assert.deepEqual(new Set(allBossJobs.map(j=>j.options.cosmo_raid.boss)),new Set(G.season.bossOrder));
assert(allBossJobs.every(j=>j.options.cosmo_raid.step===1&&j.options.cosmo_raid.level===18));
// Old explicit step IDs survive order changes and sparse IDs.
const sparse={key:'sparse',steps:[{step:7},{step:11}]};
assert.equal(C.stepRow(sparse,7).step,7);assert.equal(C.stepRow(sparse).step,11);
assert.throws(()=>C.stepRow(sparse,1));
// Detect restoration of the old hard-coded direct request, without changing files.
const source=fs.readFileSync(require.resolve('../cosmo_direct'),'utf8');
const mutant=source.replace('step:seasons.get(state).bosses.find(b=>b.key===boss).step','step:3');
assert.notEqual(mutant,source);
const ctx={module:{exports:{}},require:n=>require('../'+n)};
vm.runInNewContext(mutant,ctx);
assert.throws(()=>direct(ctx.module.exports),assert.AssertionError);
const page=fs.readFileSync(require.resolve('../party_template.html'),'utf8');
const sig=page.match(/const csSig=\(\)=>[^\n]+/)[0];
assert(sig.includes('D.cosmoRaid.season')&&sig.includes('D.cosmoRaid.dataVersion'));
assert(page.includes('S.steps=Object.fromEntries(C.bosses.map(b=>[b.key,b.defaultStep]))'));
const html=S.html({phase:'idle'},{hasInfo:true,levelMax:18,level:6,mode:'top',esc:String,requiresStarChallengeUnlock:true});
assert(html.includes('EX 해금 가정'));assert(!html.includes('Step 3'));
console.log('PASS cosmo1024 JS: requests, share, score, cache signature, EX chip; hard-coded step mutation detected');
