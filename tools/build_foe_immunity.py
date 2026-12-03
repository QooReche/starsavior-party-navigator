"""PC ImmuneInfo -> ImmuneGroup -> buff names for linked enemy variants."""
import argparse
from collections import defaultdict
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.tables import table, strings, buff_names
from tools.runtime import static_path
from tools.build_foe_auto import unit_links
from battlesim.starsavior.foe import load_foe, immunity_signature
from battlesim.fileio import atomic_json


def immune_groups(static):
    names = buff_names(Path(static) / 'tables')
    ko = strings(Path(static) / 'tables')
    groups = defaultdict(list)
    for row in table(static, 'IMMUNE_GROUP_TEMPLET'):
        labels = [names[bid] for bid in row.get('ImmuneBuffIdList', [])]
        label = ko.get(row.get('ImmuneBuffName'), {}).get('ko')
        # Existing engine vocabulary for the three cooldown effects as a group.
        if set(row.get('ImmuneBuffIdList', [])) == {
                'BI_SKILL_COOL_TURN_UP', 'BI_HYPER_COOL_TURN_UP', 'BI_SPECIAL_COOL_TURN_UP'}:
            if label != '스킬 쿨타임 증가':
                raise ValueError('Cooldown immunity group label changed')
            labels = [label]
        for name in labels:
            if name not in groups[row['ImmuneGroupId']]:
                groups[row['ImmuneGroupId']].append(name)
    return groups


def build(static):
    raw = load_foe(str(ROOT))
    units = {u['m_UnitStrID']: u for n in range(1, 5)
             for u in table(static, 'UNIT_TEMPLET_BASE%d' % n)}
    groups = immune_groups(static)
    links = unit_links(static, raw, units, guild=True)
    out, changed = {}, []
    for (ui, xi), ids in links.items():
        variants = set()
        for uid in ids:
            gid = units[uid]['ImmuneGroupId']
            if gid and gid not in groups:
                raise ValueError('Unknown immunity group: %s' % gid)
            variants.add(tuple(groups.get(gid, [])))
        if len(variants) != 1:
            raise ValueError('Conflicting immunity: %s / %s' % ((ui, xi), ids))
        names = list(next(iter(variants)))
        key = 'foe:%d' % ui + (':%d' % xi if xi is not None else '')
        before = [r['n'] for r in raw['u'][ui].get('im', [])]
        if set(before) != set(names):
            out[key] = dict(signature=immunity_signature(raw, ui, xi), names=names)
            changed.append((key, raw['u'][ui]['n'], before, names))
    print('checked variants:', len(links))
    return out, changed


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--static')
    args = p.parse_args()
    out, changed = build(static_path(args.static))
    atomic_json(ROOT / 'data/foe_immunity.json', dict(
        _note='PC ImmuneInfo→ImmuneGroup. Linked variants only; signatures guard databook index changes.', units=out))
    print('overrides:', len(out), 'changed:', len(changed))
    for row in changed:
        print(row)
