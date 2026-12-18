// 1065: 같은 계정의 두 카넬리아를 ID·키로 분리함.
const assert=require('node:assert/strict'),fs=require('node:fs');
const Stats=require('../myinfo_stats'),Reco=require('../myinfo_reco'),Direct=require('../direct_party'),Share=require('../share_state');
const growth=require('../data/growth.json'),index=require('../data/saviors_index.json');
const book=require('../rawdata/databook_main.json'),skills=require('../data/savior_skills.json');
const info=structuredClone(require('./fixtures/myinfo_synthetic.json')),seed=structuredClone(info.units[0]);
const keys=['carnelia','carnelia-moon-striker'];
info.units=[1005,1065].map(id=>({...structuredClone(seed),id,gauntlet:{...structuredClone(seed.gauntlet),potentials:[]}}));
const roster=info.units.map(u=>({uid:u.id,key:index[u.id].key,name:index[u.id].profile.name,el:index[u.id].profile.element==='달'?'moon':'sun'}));
assert.deepEqual(roster.map(u=>u.key),keys);
for(const who of [0,1]) {
  info.units.forEach(u=>u.gauntlet.potentials=[]);
  info.units[who].gauntlet.potentials=[[11065,1,0,0]];
  const profile=Reco.profile(info,roster,growth,'op');
  for(let i=0;i<2;i++) {
    assert(profile.results[keys[i]].power>0);
    assert.deepEqual(profile.results[keys[i]].combat.potentials,i===who?[[11065,1]]:[]);
  }
  const learned=Stats.final_stats(info.units[who],info,growth),plain=structuredClone(info.units[who]);plain.gauntlet.potentials=[];
  assert(learned.stats.cr>Stats.final_stats(plain,info,growth).stats.cr);
}
assert.equal(book.dict.pot.find(p=>p.id===11065).wcc,1005);
assert.equal(book.arcana.find(a=>a.id===7100501).cc,1005);
assert.deepEqual(book.arcana.find(a=>a.id===7106501).pt.map(p=>p.id),[11065]);
assert.notEqual(skills[1005][0].n,skills[1065][0].n);
assert.equal(skills[1065][0].n,'달의 전령');
let d=Direct.empty();roster.forEach((u,i)=>d=Direct.edit(d,{type:'put',key:u.key,slot:i}));
assert.deepEqual(d.slots.slice(0,2).map(s=>s.key),keys);
assert(!Direct.validate(d,{roster,info}).errors.some(e=>e.code==='duplicate'));
assert.deepEqual(Share.parse(Share.stringify({dp:d}),[],[]).dp.slots.map(s=>s?.key),Direct.share(d).slots.map(s=>s?.key));
const html=fs.readFileSync(require.resolve('../index.html'),'utf8'),payload=JSON.parse(html.match(/const D=(\{[^\n]+\});/)[1]);
const old=payload.roster.find(u=>u.uid===1005),fresh=payload.roster.find(u=>u.uid===1065);
assert.equal(fresh.name,'카넬리아 · 나이트폴 이브');
assert.equal(old.name,'카넬리아');assert.equal(fresh.key,keys[1]);
assert.equal(fresh.el,'moon');assert.equal(fresh.guideStatus,'DB 미반영');
assert.equal(fresh.img,'');assert.equal(fresh.art,'');assert(old.img);
const reco=require('../data/savior_reco.json').saviors.find(s=>s.key===keys[1]);
// 12/18: 가이드 DB 가 세팅 «미정»이라 가이드 사이트 기본 구성(5칸·장비)을 임시로 쓰되 «DB 미반영» 표시·이름 구분은 유지
assert.equal(reco.slots.length,5);assert(Object.keys(reco.equipment).length>0);
assert.equal(reco.guideStatus,'DB 미반영');assert.equal(reco.clientUnitId,1065);
console.log('PASS Carnelia 1065: two IDs, learned potentials, skills, direct/share slots, names, no image, default (unconfirmed) recommendation');
