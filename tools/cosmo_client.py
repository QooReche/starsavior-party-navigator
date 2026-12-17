"""Client layout verification and shared monster extraction for Cosmo seasons."""
from pathlib import Path
import re
from tools.client_members import ClientMembers
from tools.build_foe_cosmo import ClientTables
from tools.build_foe_clash import SeConverter, Unconvertible, spawn_flag, clean_markup
from battlesim.starsavior.foe import load_foe, stage_waves


class CosmoMembers(ClientMembers):
    native = True
    def __init__(self, tables):
        self.static = Path(tables)
        self.tb = ClientTables(tables)
        self.raw = load_foe()

    def source(self, name, key, value):
        path = self.static / ('CLIENT_' + name + '.json')
        for n, line in enumerate(path.read_text(encoding='utf-8-sig').splitlines(), 1):
            if '"' + key + '"' in line and '"' + value + '"' in line:
                return path.name + ':' + str(n)
        raise ValueError('클라 근거 행 없음: ' + value)

    def audit(self, sp):
        """Report every converter blocker, never infer support from description."""
        tb, result = self.tb, []
        u = tb.units[sp['UnitStrId']]
        conv = SeConverter(tb)
        conv.native = self.native
        for sid in u['m_listSkill']:
            for lv in tb.level[tb.skill[sid]['SkillLevelGroup']]:
                for seid in lv.get('SkillLevelSE', []):
                    try:
                        conv.convert(seid)
                    except Unconvertible as ex:
                        item = dict(se=seid, reason=str(ex), source=self.source('SE_TEMPLET_SKILL_2', 'm_SEStrID', seid))
                        if item not in result:
                            result.append(item)
        return result

    def extract_wave(self, spawn, level):
        members, blockers = [], []
        for sp in spawn:
            audit = self.audit(sp)
            blockers.extend(audit)
            try:
                member = self.member(sp, level)
                for item in member.get('definition', {}).get('unmodeled', []):
                    if not any(x.get('se') == item.get('se') and x['reason'] == item['reason'] for x in blockers):
                        blockers.append(item)
            except (ValueError, Unconvertible) as ex:
                # Preserve the confirmed layout for inspection, but no executable definition.
                member = dict(unit=sp['UnitStrId'], slot=sp['SpawnPosIndex'], boss=bool(sp.get('IsBoss')),
                              name=self.tb.ko(self.tb.units[sp['UnitStrId']]['m_UnitNameString']),
                              unavailable=str(ex))
                if not audit:
                    blockers.append(dict(unit=sp['UnitStrId'], reason=str(ex)))
            members.append(member)
        return [members], blockers

    def summons(self, spawn, level):
        for sp in spawn:
            tb = self.tb
            ids = {tb.se[e]['SummonGroupId'] for sid in tb.units[sp['UnitStrId']]['m_listSkill']
                   for lv in tb.level[tb.skill[sid]['SkillLevelGroup']] for e in lv.get('SkillLevelSE', [])
                   if tb.se[e].get('SummonGroupId')}
            if len(ids) > 1:
                raise ValueError('한 유닛의 여러 소환 그룹 선택 미확인')
            for gid in ids:
                waves, failed = self.extract_wave(tb.summon[gid]['SummonData'], level)
                if failed:
                    raise ValueError(failed)
                yield dict(owner=sp['SpawnPosIndex'], group=gid, waves=waves)

    def verify_stage(self, name, stage, spawn):
        """Match actual client units/skills/layout to the databook stage before reuse."""
        tb = self.tb
        st, waves = stage_waves('cosmo', name, '%s %d단계' % (name, stage))
        if len(waves) != 1 or len(waves[0]) != len(spawn):
            raise ValueError('배치 유닛 수 불일치')
        evidence = []
        for entry, d, sp in zip(st['w'][0], waves[0], spawn):
            u = tb.units[sp['UnitStrId']]
            raw = self.raw['u'][entry[0]]
            skills = [self.raw['s'][i] for i in raw['sk']]
            expected = [tb.skill[sid] for sid in u['m_listSkill']]
            if (d.name != tb.ko(u['m_UnitNameString']) or d.boss != bool(sp.get('IsBoss'))
                    or d.game_slot != sp['SpawnPosIndex'] or d.spawn != spawn_flag(sp)
                    or [s['n'] for s in skills] != [tb.ko(s['m_SkillName']) for s in expected]):
                raise ValueError('유닛/스킬/배치 불일치: ' + sp['UnitStrId'])
            stats = self.member(sp, st.get('lv', 1))['stats']
            for key, field in zip(('hp','atk','def','spd','cr','cd','eh','er','der','sa'),
                                  ('hp','atk','def','spd','crit','critdmg','hit','evade','abs_evade','tough')):
                if d.stats[key] != stats[field]:
                    raise ValueError('배치 능력치 불일치: %s %s' % (sp['UnitStrId'], key))
            # Names alone do not distinguish skill variants. Check damage, cooldown,
            # target and break damage against the client skill selected by UnitStrId.
            for actual, sk in zip(skills, expected):
                lv = sorted(tb.level[sk['SkillLevelGroup']], key=lambda r:r['SkillLevelValue'])[0]
                desc = clean_markup(tb.ko(lv.get('SkillLevelDesc')))
                norm = lambda text: re.sub(r'\s+', '', clean_markup(text or ''))
                if norm(actual.get('d1')) != norm(desc):
                    raise ValueError('스킬 설명/수치 불일치: ' + sk['m_SkillStrID'])
                if actual['sl'] != '패시브':
                    from tools.build_foe_clash import TARGET_TG
                    factor = tb.dt.get(sk.get('DTStrID'), {}).get('AtkFactor', 0) / 100
                    damage = ('공격력×%g%%' % factor) if factor else None
                    if ((actual.get('cd') or 0) != (sk.get('m_CoolTurn') or 0)
                            or actual.get('ab', 0) != sk.get('SuperArmorBreakValue', 0)
                            or actual.get('dm') != damage
                            or actual['tg'] != TARGET_TG[sk['m_TARGET_TYPE']]):
                        raise ValueError('스킬 구조 불일치: ' + sk['m_SkillStrID'])
            evidence.append(dict(unit=sp['UnitStrId'], skills=u['m_listSkill'], slot=sp['SpawnPosIndex'],
                                 source=self.source('UNIT_TEMPLET_BASE2', 'm_UnitStrID', sp['UnitStrId'])))
        return evidence
