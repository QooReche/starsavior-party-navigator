const assert = require('node:assert/strict');
const Stats = require('../myinfo_stats'), Reco = require('../myinfo_reco');
const growth = require('../data/growth.json'), index = require('../data/saviors_index.json');
const source = require('./fixtures/myinfo_synthetic.json');
const book = require('../rawdata/databook_main.json');
for (const [a,b,category] of [[1049,1064,1049],[1034,1060,1034],[1033,1059,1033]]) {
  assert.equal(book.units.find(u=>u.id===a).cc,category);
  assert.equal(book.units.find(u=>u.id===b).cc,category);
}
assert.equal(book.arcana.find(a=>a.id===7106401).cc,1049);
assert.equal(book.dict.pot.find(p=>p.id===11064).wcc,1049);
for (const id of [1049,1064]) {
  const info=structuredClone(source), u=structuredClone(info.units[0]);
  u.id=id; u.gauntlet.potentials=[[11064,1,0,0]]; info.units=[u];
  const roster=[{uid:id,key:index[id].key,name:index[id].profile.name,el:id===1064?'sun':'chaos'}];
  const profile=Reco.profile(info,roster,growth,'op');
  assert.deepEqual(profile.results[index[id].key].combat.potentials,[[11064,1]]);
  const learned=Stats.final_stats(u,info,growth);
  u.gauntlet.potentials=[];
  const plain=Stats.final_stats(u,info,growth);
  assert(learned.stats.atk>plain.stats.atk);
  assert.deepEqual(Reco.profile(info,roster,growth,'op').results[index[id].key].combat.potentials,[]);
}
console.log('PASS shared categories, both learned Lacy potentials, no automatic grant');
