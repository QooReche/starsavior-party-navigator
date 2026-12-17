"""PC 27438453의 수호·방어 관통·구원자 효과 회귀."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
from simkit import battle, give, unit
from battlesim.api import _norm_party, simulate
from battlesim.mc import Battle, Ctx
from battlesim.starsavior.data import get_db
from battlesim.starsavior.savior_ids import CLIENT_KEYS


def savior(uid):
    key = CLIENT_KEYS[uid]
    return _norm_party([dict(key=key, build='standard', myinfo_combat=dict(
        skills=dict(basic=10, special=10, ultimate=10, passive=4)))],
        get_db(), 'fixed', 'standard', {})[0][0]


def guarded():
    b = battle([unit('a', skills=[dict(slot='궁극기', dm=100, all=True)])],
               [unit('guard', df=0), unit('v', df=0), unit('w', df=0)],
               mc={'toughness':'off'}, break_skill={'name':'행성 정화','level':1})
    give(b.foes[0], '수호', {'피해 분담(수호)':50})
    return b


class Patch1217(unittest.TestCase):
    def test_client_rows(self):
        from tools.runtime import static_path_or_none
        from tools.tables import table
        static = static_path_or_none()
        if static is None:
            self.skipTest('STARSAVIOR_STATIC 필요')
        dt = {s['DTStrID']:s for s in table(static,'DAMAGE_TEMPLET')}
        for uid, name in ((1064,'DRAGON'), (1065,'LANTERN')):
            row = dt[f'DT_NKM_UNIT_S_DRESS_{name}_HYPER']
            self.assertEqual(savior(uid).skills['궁극기'].cf[0], row['AtkFactor'])
        se = {s['m_SEID']:s for s in table(static,'SE_TEMPLET_SKILL_1')}
        self.assertEqual(se[10643012]['HealRate'],13000)
        self.assertEqual(se[10643011]['m_BuffLifeTurn'],2)
        self.assertEqual(se[10643011]['m_Condition']['m_ActiveType'],'NSEAT_SKILL_END')
        nova = {s['m_SEID']:s for s in table(static,'SE_TEMPLET_NOVA_BURST')}
        self.assertEqual(nova[10650001]['m_BuffStrID'],'BI_STAT_NST_RATE_PENETRATE_DEF')
        self.assertEqual(nova[10650001]['Stats'][0]['NKM_STAT_TYPE_RATE'],2000)
        amp = nova[10640001]
        self.assertEqual((amp['m_BuffStrID'],amp['m_BuffLifeTurn']),('BI_ATTACK_AMPLIFICATION',1))
        self.assertNotIn('Stats',amp)
        self.assertEqual(amp['m_Condition']['m_ActiveType'],'NSEAT_SKILL_START')
        buff = next(r for r in table(static,'BUFF_TEMPLET') if r['m_BuffStrID']==amp['m_BuffStrID'])
        self.assertEqual(buff['Stats'],[{'NKM_STAT_TYPE':'NST_NV_RATE_ATK','NKM_STAT_TYPE_RATE':5000}])

    def test_lacy_turns_and_heal(self):
        b = battle([savior(1064), unit('ally', hp=10**7)], [unit('foe', hp=10**9, sa=50, df=0)],
                   opts={'coop':False, 'nova':True, 'nova_policy':'manual', 'nova_pool':'team'})
        a, p = b.allies
        p.hp = 1
        b.nova_add(a, 4)
        self.assertEqual(a.d.skills['궁극기'].cf[0], 11500)
        # NKM:19077-19088. 버프 전 2단의 소수부를 유지하고 +50% 적용 뒤 정수화.
        base, rate, flat = a.d.stat_stage['atk']
        pre_buff = base + flat + base * (rate + a.d.passive['atkp'] + a.d.gear_atkp)
        expected_atk = int(pre_buff * 1.50)
        seen = []
        deal = b.deal
        def record(u, ctx):
            seen.append((u.mods()['spdp'], u.eff['상급 공격력 증가'].props if u.has('상급 공격력 증가') else {}))
            return deal(u, ctx)
        with patch.object(b, 'deal', record), patch.object(b, 'heal', wraps=b.heal) as heal:
            with patch.dict(a.d.stats, cr=0), \
                 patch.object(b, 'choose_skill', return_value=(a.d.skills['궁극기'], b.foes[0])):
                b._act_turn(a)
            self.assertEqual(b.nova_bursts[a.pos, '궁극기'], 1)
            self.assertEqual(seen[0], (0, {'공격력%':50}))
            with self.subTest(effect='피해'):
                # 방어·치명 0, 난수 1, 궁극기 피해 증가 15% + 노바 공통 15%.
                self.assertEqual(b.foes[0].taken, int(expected_atk * 1.15 * 1.85 * (1 + .15 + .15)))
            with self.subTest(effect='회복'):
                self.assertIs(heal.call_args.args[1], p)
                self.assertAlmostEqual(heal.call_args.args[2], expected_atk * 1.30)
                self.assertEqual(p.hp - 1, int(expected_atk * 1.30))
            self.assertFalse(a.has('상급 공격력 증가'))
            self.assertEqual([u.eff['속도 증가'].dur for u in (a,p)], [2,2])
            # 시전자와 다른 아군 모두 각자의 다음 두 행동에만 적용됨.
            for u in (a,p):
                with patch.object(b, 'choose_skill', return_value=(u.d.skills['기본기'], b.foes[0])):
                    for _ in range(3):
                        b._act_turn(u)
                self.assertEqual([x[0] for x in seen[-3:]], [.2,.2,0])
            self.assertFalse(b.unsup)

    def test_carnelia_nova_penetration(self):
        b = battle([savior(1065)], [unit('foe', hp=10**9, sa=50)],
                   opts={'coop':False,'nova':True,'nova_policy':'manual','nova_pool':'team'})
        a = b.allies[0]
        self.assertEqual(a.d.skills['궁극기'].cf[0], 19000)
        b.nova_add(a, 4)
        with patch.object(b, 'final_dmg', wraps=b.final_dmg) as calc:
            for slot in ('궁극기','기본기'):
                b.cast(a, a.d.skills[slot], target=b.foes[0])
        self.assertEqual(b.nova_bursts[a.pos, '궁극기'], 1)
        self.assertEqual([c.args[6] for c in calc.call_args_list], [.2,0])
        self.assertFalse(b.unsup)

    def test_merged_evade_and_order(self):
        b = guarded()
        a, (g,v,w) = b.allies[0], b.foes
        ctx = Ctx(a,a,a.d.skills['궁극기'])
        ctx.targets, ctx.target = [v,w], v
        with patch.object(b, 'evade_rate', side_effect=lambda a,x,c: int(x is g)), \
             patch.object(b, 'final_dmg', wraps=b.final_dmg) as calc:
            b.deal(a,ctx)
        self.assertEqual([c.args[1] for c in calc.call_args_list], [v,w,g])
        self.assertEqual([c.args[2] for c in calc.call_args_list], [231.25,231.25,925])
        self.assertEqual(g.taken,462)
        self.assertTrue(g.hit_evaded)
        self.assertEqual(b.rule_hits['guard_1217_shared'],1)

    def test_one_nullification_for_full_amount(self):
        for orbital in (False,True):
            b = guarded()
            a,g = b.allies[0], b.foes[0]
            give(g,'스킬 피해 무효',stacks=2)
            if orbital:
                b.break_points = 3
                b._use_break_skill(a)
                self.assertEqual(b.rule_hits['break_skill_guard'],2)
            else:
                b.cast(a,a.d.skills['궁극기'],target=g)
                self.assertEqual(b.rule_hits['guard_1217_shared'],1)
            self.assertEqual((g.taken,g.stack('스킬 피해 무효')), (0,1))

    def test_reselect_and_keep_previous_share(self):
        b = guarded()
        a, (g,v,w) = b.allies[0], b.foes
        apply = b.apply_damage
        def change(src, x, dmg, kind, **kw):
            result = apply(src, x, dmg, kind, **kw)
            if x is v and kind == 'hit':
                g.eff.pop('수호')
                b.dirty(g)
                give(v,'수호',{'피해 분담(수호)':20})
            return result
        with patch.object(b, 'apply_damage', change):
            b.cast(a,a.d.skills['궁극기'],target=g)
        # v는 1/2 본 타격, w와 g에서 따로 20%씩 받음. g의 원값은 462.5+231.25.
        self.assertEqual([u.taken for u in (v,w,g)], [231+92+138,370,555])
        self.assertEqual(b.rule_hits['guard_1217_direct'],2)

    def test_reselected_guard_normal_hit(self):
        # 타격 순서는 v → w → g. v 또는 w의 피격 직전에 다른 한 명이 수호를 넘겨받음.
        for before, evade in ((False, True), (False, False), (True, True), (True, False)):
            with self.subTest(share_before_main=before, initially_evaded=evade):
                b = guarded()
                a, (g, v, w) = b.allies[0], b.foes
                ctx = Ctx(a, a, a.d.skills['궁극기'])
                ctx.targets, ctx.target = [v, w, g], v
                trigger, receiver = (v, w) if before else (w, v)
                ctx.local_by[receiver]['cr'] = 1
                a.d.stats['cd'] = 10000
                fire = b.fire
                rolled = []
                at_change = []
                def rate(src, x, c):
                    rolled.append(x)
                    return int(x is receiver and evade)
                def change(x, event, c):
                    fire(x, event, c)
                    if x is trigger and event == 'prehit_self':
                        at_change.extend(rolled)
                        g.eff.pop('수호')
                        b.dirty(g)
                        give(receiver, '수호', {'피해 분담(수호)':20})
                with patch.object(b, 'fire', change), patch.object(b, 'evade_rate', rate), \
                     patch.object(b, 'reaction_skills', wraps=b.reaction_skills) as react:
                    b.deal(a, ctx)
                self.assertEqual(b.rule_hits['guard_1217_direct'], 2)
                # 먼저 맞았으면 본 타격 피해는 유지. 뒤에 맞으면 회피·치명 모두 NormalHit로 교체.
                prior_hit = 115 if evade else 462
                self.assertEqual(receiver.taken, 92 + 462 + 92 if before else prior_hit + 92 + 138)
                self.assertFalse(receiver.hit_evaded)
                self.assertFalse(b._evade_rejects(a, receiver, ctx))
                self.assertNotIn(receiver, ctx.evaded)
                self.assertEqual([c.args[3:] for c in react.call_args_list if c.args[0] is receiver],
                                 [(False, False)])
                self.assertEqual(at_change, [v, w, g])
                self.assertEqual(rolled, at_change)

    def test_single_normal_recipient(self):
        b = battle([unit('a', cr=10000)], [unit('v',df=0),unit('g',df=0)])
        a,(v,g) = b.allies[0],b.foes
        a.d.stats['cd'] = 10000
        give(g,'수호',{'피해 분담(수호)':50})
        calc = b.final_dmg
        results = []
        def record(src, victim, *args):
            results.append((victim, victim.hit_evaded))
            return calc(src, victim, *args)
        with patch.object(b,'rand',side_effect=[1.0,.96]) as roll, patch.object(b,'final_dmg',record):
            b.cast(a,a.d.skills['기본기'],target=v)
        self.assertEqual(results,[(v,False),(g,False)])
        self.assertEqual(roll.call_count,2)
        self.assertEqual((v.taken,g.taken,g.hit_evaded),(1850,888,False))

    def test_resistance_and_floor(self):
        def damage(pen,res,kind='skill',mode='client'):
            b = battle([unit('a')], [unit('v',df=3000)], mc={'penetration_1217':mode})
            a,v = b.allies[0], b.foes[0]
            give(a,'관통',{'방어 관통':pen})
            give(v,'저항',{'방어 관통 저항':res})
            if kind == 'skill':
                b.cast(a,a.d.skills['기본기'],target=v)
            elif kind == 'dot':
                e = give(v,'연소',src=a,harmful=True)
                e.dot,e.inst = ('atk',1),[[a,2]]
                b._tick_dot_hot(v)
            else:
                b._apply_chain_amount(a,v,1850,False)
            return v.taken
        for kind in ('skill','dot'):
            self.assertEqual(damage(40,20,kind),1110)
            self.assertEqual(damage(10,20,kind),925)
            self.assertEqual(damage(120,20,kind),1850)
            self.assertEqual(damage(40,20,kind,'legacy'),1295)
        self.assertEqual(damage(40,20,'chain'),925)
        self.assertEqual(damage(40,-20,'chain'),925)

    def test_public_guard_in_battle(self):
        counts = []
        run = Battle.run
        def record(b):
            r = run(b)
            counts.append(b.rule_hits['guard_1217_shared'])
            return r
        with patch.object(Battle,'run',record):
            r = simulate([dict(key=k,build='standard') for k in ('haydee','wedding-carmen','gwen','amora')],
                         {'stage':'clo/태양 회랑/FLOOR 250'}, {'n_runs':1,'seed':7})
        self.assertGreater(r['prog_runs'][0],0)
        self.assertGreater(sum(counts),0)
        self.assertFalse(r['unsupported']['runtime'])


if __name__ == '__main__':
    unittest.main()
