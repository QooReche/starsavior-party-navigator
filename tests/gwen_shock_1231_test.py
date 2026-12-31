# -*- coding: utf-8 -*-
"""그웬 전기 충격 소비 시점(27790297, mc.gwen_shock_1231).

python -X utf8 -I tests/gwen_shock_1231_test.py

예약할 때가 아니라 추가 발동 특수기가 시작될 때 5중첩을 소비함(SE 10404015·16·27~30·51, 조건 51158·51159·60424).
대기 표지는 그 전역 턴이 끝나면 사라지므로 발동하지 못하면 중첩이 남고, 같은 턴에는 다시 예약하지 않음."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
from battlesim.mc import Ctx  # noqa: E402
from battlesim.metrics import unit_def  # noqa: E402
from simkit import battle, give, unit  # noqa: E402

SHOCK, HIDE = '전기 충격(해제불가)', '현장 대기'
SPECIAL = '특수기(추가)'


class GwenShockTest(unittest.TestCase):
    def setup(self, stacks, rule='client', foes=1):
        b = battle([unit_def('gwen'), unit('ally', skills=[dict(slot='기본기', dm=100), dict(slot='특수기', dm=100)])],
                   [unit('foe%d' % i, hp=10 ** 9) for i in range(foes)],
                   mc={'toughness': 'off', 'gwen_shock_1231': rule}, opts={'coop': False, 'nova': False})
        g, ally = b.allies
        give(g, SHOCK, stacks=stacks, dur=float('inf')).maxs = 10
        give(g, HIDE, dur=99)
        b.dirty(g)
        self.open_turn(b)
        self.seen = []
        original = b.deal

        def deal(a, ctx):
            if a is g and ctx.extra:
                self.seen.append(g.stack(SHOCK))     # 추가 발동 특수기의 타격 시점 중첩
            return original(a, ctx)
        b.deal = deal
        return b, g, ally

    @staticmethod
    def open_turn(b):
        b.global_turns += 1
        b._react_q, b._react_seen, b._revenged, b._hit_log = [], set(), set(), None

    @staticmethod
    def ally_hit(b, ally, slot='기본기'):
        b.cast(ally, ally.d.skills[slot], target=b.alive(1)[0])

    def test_wait_reaches_cap(self):
        # (a) 예약(9중첩) 뒤 대기 중에 특수기 공격이 2중첩을 더 주면 상한 10에 걸림: 10 - 5 = 5 -> 그 시전 끝에 다시 예약 -> 0
        b, g, ally = self.setup(8)
        self.ally_hit(b, ally)
        self.assertEqual((g.stack(SHOCK), len(b._react_q)), (9, 1))
        self.ally_hit(b, ally, '특수기')
        self.assertEqual((g.stack(SHOCK), len(b._react_q)), (10, 1))      # 11이 아니라 10, 대기 중 재예약 없음
        self.assertEqual(b.rule_hits['gwen_shock_wait'], 1)
        b._run_reactions()
        self.assertEqual((self.seen, g.stack(SHOCK)), ([5, 0], 0))        # 타격 전에 소비, 남은 5중첩은 다시 예약
        self.assertEqual(b.rule_hits['gwen_shock_1231'], 2)
        # 옛 동작: 9-5=4, +2=6, 두 번째 예약으로 1 — 상한에 닿지 않아 1중첩이 더 남음
        b, g, ally = self.setup(8, 'legacy')
        self.ally_hit(b, ally)
        self.ally_hit(b, ally, '특수기')
        b._run_reactions()
        self.assertEqual((len(self.seen), g.stack(SHOCK)), (2, 1))

    def test_stunned_while_waiting_keeps_stacks(self):
        # (b) 대기 중 기절: 발동하지 못하고 중첩이 남음. 같은 턴에는 재예약하지 않고 다음 턴 아군 공격 뒤 다시 예약
        b, g, ally = self.setup(4)
        self.ally_hit(b, ally)
        self.assertEqual((g.stack(SHOCK), len(b._react_q)), (5, 1))
        give(g, '기절')
        b.dirty(g)
        b._run_reactions()
        self.assertEqual((self.seen, g.stack(SHOCK), len(b._react_q)), ([], 5, 0))
        del g.eff['기절']
        b.dirty(g)
        self.ally_hit(b, ally)
        self.assertEqual((g.stack(SHOCK), len(b._react_q)), (6, 0))
        self.open_turn(b)
        self.ally_hit(b, ally)
        self.assertEqual((g.stack(SHOCK), len(b._react_q)), (7, 1))
        b._run_reactions()
        self.assertEqual((self.seen, g.stack(SHOCK)), ([2], 2))
        b, g, ally = self.setup(4, 'legacy')
        self.ally_hit(b, ally)
        give(g, '기절')
        b.dirty(g)
        b._run_reactions()
        self.assertEqual((self.seen, g.stack(SHOCK)), ([], 0))

    def test_no_enemy_left_keeps_stacks(self):
        # 예약 뒤 적이 전멸하면 큐가 끊김(NKM:15502-15506) -> 중첩은 다음 웨이브로 남음
        b, g, ally = self.setup(4)
        self.ally_hit(b, ally)
        self.assertEqual(len(b._react_q), 1)
        for f in b.foes:
            f.dead = True
        b._run_reactions()
        self.assertEqual((self.seen, g.stack(SHOCK)), ([], 5))

    def test_ultimate_extra_does_not_pay(self):
        # 궁극기(+2)가 건 추가 발동은 소비하지 않고, 뒤이은 전기 충격 몫만 소비함(조건 51158 NotSelf·51159)
        b, g, _ = self.setup(4)
        b.cast(g, g.d.skills['궁극기'], target=b.foes[0])
        self.assertEqual((g.stack(SHOCK), len(b._react_q)), (6, 2))
        b._run_reactions()
        self.assertEqual((self.seen, g.stack(SHOCK)), ([6, 1], 1))
        self.assertEqual(g.cast_count[SPECIAL], 2)

    def test_others_enforce_and_own_turn_do_not_pay(self):
        # IsEnforceSkill·IsSelfEnforceTrigger: 직접 쓴 특수기와 남이 시킨 추가 발동은 소비하지 않음
        b, g, ally = self.setup(4)
        self.ally_hit(b, ally)
        sk = g.d.skills['특수기']
        b.cast(g, sk, target=b.foes[0])
        b.cast(g, sk, extra=True, target=b.foes[0], parent=Ctx(ally, ally, sk))
        self.assertEqual((g.stack(SHOCK), g.wait_stack), (5, b.global_turns))

    def test_real_battle_reaches_path(self):
        # 실전: 표준 육성으로 소비·대기 중 재예약 차단·불발 뒤 잔류가 실제로 일어나는지(진행도 > 0)
        from battlesim.api import simulate
        from battlesim.mc import Battle
        paid, hits = [], []
        pay, run = Battle._pay_enforce_stack, Battle.run

        def spy_pay(b, u, sk, ctx):
            before = u.stack(SHOCK)
            pay(b, u, sk, ctx)
            paid.append(before - u.stack(SHOCK))

        def spy_run(b):
            out = run(b)
            hits.append(b.rule_hits['gwen_shock_wait'])
            return out
        with patch.object(Battle, '_pay_enforce_stack', spy_pay), patch.object(Battle, 'run', spy_run):
            r = simulate(['gwen', 'professor-m', 'frey', 'amora'], {'stage': 'clo/달 회랑/FLOOR 100'},
                         {'n_runs': 3, 'seed': 7, 'build': 'standard'})
        self.assertGreater(min(r['prog_runs']), 0)
        self.assertEqual(r['unsupported']['runtime'], {})
        self.assertEqual(set(paid), {0, 5})      # 0 = 궁극기 몫, 5 = 전기 충격 몫
        self.assertGreater(sum(hits), 0)


if __name__ == '__main__':
    unittest.main()
