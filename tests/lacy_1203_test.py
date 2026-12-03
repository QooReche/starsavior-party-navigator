"""27103103 클라 직행 레이시: 서로 다른 unit ID, 실제 스킬·잠재력 실행."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
from battlesim.api import _norm_party, simulate
from battlesim.mc import Battle, Ctx, support_report
from battlesim.starsavior.data import get_db
from battlesim.starsavior.savior_ids import CLIENT_KEYS, PENDING_CLIENT_IDS, uid_resolver
from simkit import battle, unit, give

KEY = CLIENT_KEYS[1064]


def definition(key=KEY, pots=(), level=10):
    slots = dict(zip(('기본기','특수기','궁극기','고유 패시브'), ('basic','special','ultimate','passive')))
    levels = {slots[s['sl']]: min(level,s['mx']) for s in get_db().units[key]['sk'] if s['sl'] in slots}
    return _norm_party([dict(key=key, build='standard', myinfo_combat=dict(
        skills=levels, potentials=list(pots)))],
        get_db(), 'fixed', 'standard', {})[0][0]


def setup(pots=()):
    return battle([definition(pots=pots), unit('partner', skills=[dict(slot='궁극기', dm=100)])],
                  [unit('foe', hp=10**9)], opts={'coop': False, 'nova': False})


class LacyTest(unittest.TestCase):
    def test_identity(self):
        db = get_db()
        self.assertEqual([db.units[k]['id'] for k in ('lacy', KEY)], [1049, 1064])
        self.assertEqual(db.units[KEY]['a'], '태양')
        # 미공개 1065는 준비 브랜치에서 명시적으로 표시한 채 활성화함.
        self.assertEqual(bool(db.units[CLIENT_KEYS[1065]].get('client_pending')),1065 in PENDING_CLIENT_IDS)
        resolve = uid_resolver(json.loads((ROOT / 'data/saviors_index.json').read_text(encoding='utf8')))
        self.assertEqual([resolve(k, '레이시') for k in ('lacy', KEY)], [1049, 1064])
        old, new = definition('lacy'), definition()
        self.assertIn('버터플라이 드림', new.name)
        self.assertNotEqual(old.skills['특수기'].name, new.skills['특수기'].name)
        self.assertFalse(any('파토스' in ln.raw for ln in old.lines))
        self.assertEqual(support_report([old, new]), [])
        arcs = {a['id']: a for a in db.main['arcana']}
        self.assertEqual(arcs[7106401]['n'], '그대에게 헌사를')
        self.assertEqual(arcs[7104901]['n'], '노 페인, 노 게인')
        self.assertEqual([p['id'] for p in arcs[7106401]['pt']], [11064])

    def test_special_and_ally_hyper(self):
        b = setup(); a, partner = b.allies
        a.cd['궁극기'] = 5
        b.cast(a, a.d.skills['특수기'], target=a)
        self.assertEqual(a.cd['궁극기'], 0)
        self.assertTrue(a.has('파토스(해제불가)'))
        self.assertEqual(a.stack('점화'), 2)
        self.assertTrue(a.extra_turn)
        b.cast(partner, partner.d.skills['궁극기'], target=b.foes[0])
        self.assertEqual(a.stack('점화'), 5)
        b.fire(a, 'enemy_ts', Ctx(a, b.foes[0], None))
        self.assertEqual(a.stack('점화'), 0)
        self.assertEqual(a.stack('카타르시스(해제불가)'), 1)
        self.assertFalse(b.unsup)

    def test_passive_stat_by_learned_level(self):
        for level,expected in ((1,0),(2,.05),(3,.1),(4,.15)):
            self.assertAlmostEqual(definition(level=level).passive['atkp'],expected)

    def test_hyper_heal_poetica_and_defense(self):
        b = setup(); a, ally = b.allies
        ally.hp = 1
        give(a, '파토스(해제불가)')
        for count in range(1, 5):
            b.cast(a, a.d.skills['궁극기'], target=b.foes[0])
            self.assertEqual(a.stack('포에티카'), min(count, 3))
        self.assertGreater(ally.hp, 1)
        self.assertGreater(a.healed, 0)
        self.assertTrue(b.foes[0].has('방어력 감소'))
        self.assertTrue(ally.has('속도 증가'))
        self.assertFalse(b.unsup)

    def test_catharsis_consumption(self):
        for stacks in (1, 2, 3):
            b = setup(); a = b.allies[0]
            give(a, '카타르시스(해제불가)', stacks=stacks).maxs = 3
            a.cd['궁극기'] = 7
            b.cast(a, a.d.skills['기본기'], target=b.foes[0])
            self.assertEqual(a.cd['궁극기'], 7 - stacks)
            self.assertEqual(a.stack('카타르시스(해제불가)'), 0)

    def test_arcana_potential_executes_only_when_learned(self):
        b = setup([(11064, 1)]); a = b.allies[0]
        b.cast(a, a.d.skills['궁극기'], target=b.foes[0])
        self.assertEqual(a.stack('멈추지 않는 펜'), 1)
        self.assertFalse(b.unsup)
        plain = setup(); p = plain.allies[0]
        plain.cast(p, p.d.skills['궁극기'], target=plain.foes[0])
        self.assertEqual(p.stack('멈추지 않는 펜'), 0)

    def test_second_potential_other_ally_only(self):
        b=setup([(11065,1)]);a,partner=b.allies
        b.cast(a,a.d.skills['궁극기'],target=b.foes[0])
        self.assertEqual(a.stack('삶의 감각'),0)
        for _ in range(6):b.cast(partner,partner.d.skills['궁극기'],target=b.foes[0])
        self.assertEqual(a.stack('삶의 감각'),5)
        self.assertFalse(b.unsup)

    def test_nova_slot_effects_execute(self):
        outcomes=[]
        for enabled in (False,True):
            b=battle([definition()], [unit('foe',hp=10**9,sa=20)],
                     mc={'manual_burst':'any_attack'},
                     opts={'coop':False,'nova':enabled,'nova_policy':'manual','nova_pool':'team'})
            a=b.allies[0];b.nova_add(a,4)
            b.cast(a,a.d.skills['궁극기'],target=b.foes[0])
            outcomes.append((a.dmg,b.foes[0].sa,sum(b.nova_bursts.values())))
            self.assertFalse(b.unsup)
        self.assertGreater(outcomes[1][0],outcomes[0][0])
        self.assertEqual(outcomes[1][1],outcomes[0][1]-1)
        self.assertEqual(outcomes[1][2],1)

    def test_both_in_live_party(self):
        r = simulate([dict(key=k, build='standard') for k in ['lacy',KEY,'gwen','amora']],
                     {'stage':'clo/달 회랑/FLOOR 100'}, {'n_runs':1,'seed':7})
        self.assertGreater(r['prog_runs'][0], 0)
        self.assertGreater(r['per_unit']['레이시 · 버터플라이 드림#1']['actions'], 0)
        self.assertGreater(r['per_unit']['레이시#0']['actions'], 0)
        self.assertFalse(r['unsupported']['runtime'])

    def test_mutations_are_detected(self):
        original=Battle.exec_line
        for kind,check in [('extra_turn','test_special_and_ally_hyper'),('cdr','test_catharsis_consumption')]:
            def disabled(b,owner,ln,ctx,kind=kind):
                if ln.eff['kind']!=kind:return original(b,owner,ln,ctx)
            with patch.object(Battle,'exec_line',disabled):
                result=unittest.TestResult();LacyTest(check).run(result)
            self.assertTrue(result.failures,kind)


if __name__ == '__main__':
    unittest.main()
