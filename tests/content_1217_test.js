'use strict';
const assert = require('node:assert/strict');
const C = require('../cosmo_raid'), S = require('../cosmo_search');
const archived = require('../data/cosmo_seasons/1025.json');
const current = require('../data/cosmo_raid.json');
const raid = current.season.id === archived.season.id ? current : archived;
assert.deepEqual(raid.season, archived.season);
assert.equal(raid.season.id, 1025);
assert.deepEqual(raid.season.bossOrder, ['demoraigis_alpha', 'olbers', 'tyria']);
const party = ['wedding-carmen', 'bunny-charlotte', 'amora', 'tyria'];
const classes = Object.fromEntries(party.map(k => [k, '캐스터']));
const results = Object.fromEntries(party.map(k => [k, {power:1000, stats:{atk:1000}, combat:{}}]));
function verify(bosses) {
  const steps = Object.fromEntries(bosses.map(b => [b.key, b.defaultStep]));
  for (const [i, b] of bosses.entries()) {
    assert.equal(b.key, raid.season.bossOrder[i]);
    assert.equal(b.raidGroupId, 10564 + i);
    assert.equal(b.difficultyGroupId, [1015, 1010, 1008][i]);
    assert.equal(b.sim, true);
    assert.equal(b.requiresStarChallengeUnlock, true);
    assert.equal(C.stepRow(b).stage, 3);
    assert.equal(C.stepRow(b).step, 1);
    const [job] = S.bossJobs({...raid.search, steps}, b.key, 18, [party], results, classes);
    assert.deepEqual(job.options.cosmo_raid, {boss:b.key, step:1, level:18});
    const score = lv => C.cosmoScore(raid, lv, .5, 0, 4, false, b.key, 1);
    assert(score(18) > score(0));
  }
}
verify(raid.bosses);
assert.throws(() => verify(raid.bosses.map(b => ({...b, defaultStep:3}))));
console.log('PASS 1025 current season, EX search jobs and score');
