"""Client SE metadata; text is the existing engine grammar, metadata preserves identity."""
from tools.build_foe_auto import filters


def convert_skill(tb, conv, lv):
    lines, glossary, entries = [], [], []
    names = {bid: tb.buff_name(bid) for bid in tb.buff}
    for order, sid in enumerate(lv.get('SkillLevelSE', [])):
        it = conv.convert(sid)
        row = tb.se[sid]
        buff = tb.buff[row['m_BuffStrID']]
        meta = dict(native=True, force=bool(row.get('ForceApplyEffect') or buff.get('ForceApplyEffect')),
                    target=row.get('m_BuffTargetType'),
                    buff=dict(name=tb.buff_name(row['m_BuffStrID']),
                              category=('buff' if buff.get('IsPositive') else 'debuff') if buff.get('IsBuff') else 'marker',
                              clock='any_turn' if buff.get('GlobalTurnCounting') else 'owner_turn',
                              unique=bool(buff.get('IsUniqueID')), dead_keep=bool(buff.get('DeadNotDispel')),
                              immortal=bool(buff.get('m_bImmortal')), debuff_ban=bool(buff.get('m_bDebuffBan')),
                              speed_zero=any(s.get('StatTypeFix') == 'NST_TURN_SPEED' and s.get('StatTypeFixValue') == 0 for s in buff.get('FixStats', [])),
                              armor_ban=bool(buff.get('SuperArmorDamageBan'))))
        meta['buff']['unlimited'] = bool(buff.get('IsLevel') and not buff.get('BuffLevelMax'))
        if row.get('AfterActiveSkillSe'):
            meta['after_active'] = True
        if row.get('AutoTargetId'):
            meta['auto'] = dict(one=row['m_BuffTargetType'].endswith('_ONE'), ally='ALLY' in row['m_BuffTargetType'],
                                f=filters(tb.auto_target[row['AutoTargetId']], names))
        for flag, field in [('m_bForceCritical', 'force_crit'), ('SilenceSpecial', 'silence_special')]:
            if buff.get(flag):
                meta['buff'][field] = True
        if buff.get('DispelCondition') == 'DC_ATTACK':
            meta['buff']['dispel_attack'] = True
        if buff.get('AddDamage'):
            meta['chain'] = dict(buff=buff['m_BuffID'], retarget=False)
            meta['damage_type'] = 'ADT_STAT_TRUE' if row.get('AddTrueDamageByStat') else 'ADT_NORMAL'
        if buff.get('SkillCoolturnDown') and row.get('SkillCoolturnDownValue') == 0:
            meta['cool_reset'] = True
        if buff.get('EnforceSkill'):
            from tools.build_foe_auto import self_enforce_spec
            spec = self_enforce_spec(row, tb.auto_target, names, 1001)
            if meta['target'] == 'NSETT_SELF':
                meta['enforce_self'] = spec
            else:
                meta['auto']['enforce'] = dict(slot=spec['slot'], enemy_f=spec['f'])
        lines.append(it['line'])
        if it['gl']:
            glossary.append(it['gl'])
        entries.append(dict(order=order, id=sid, ef=it['line'], meta=meta))
    return lines, glossary, entries
