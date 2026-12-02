"""코스모 지난 시즌 fixture — 시즌 1022(벨그라스·티리아·카넬리아) 모델 회귀 시험용.

data/cosmo_raid.json 은 «현재 시즌»만 담는다(11/19 부터 시즌 1023: 모굴루스·바스커빌의 괴수·괴리의 표상). 벨그라스 상태 기계와
티리아·카넬리아 EX 경로를 계속 시험하려고 1022 자료를 tests/fixtures/cosmo_raid_1022.json 으로 동결했다(커밋 2a6dd62 의
data/cosmo_raid.json 그대로, 표 빌드 26429597·26610546). 시험 파일은 import 직후 use_1022() 를 한 번 부른다(프로세스 단위).
"""
import os

FIXTURE_1022 = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fixtures', 'cosmo_raid_1022.json')
# 시즌 1023(모굴루스·바스커빌의 괴수·괴리의 표상) 전용 시험은 «현재 시즌» data/cosmo_raid.json 대신 보관본을 읽는다 —
# 12/03 시즌이 바뀌어도 1023 시험이 그대로 돌게(보관본을 펼치면 12/02 현재 data/cosmo_raid.json 과 같음 확인).
SEASON_1023 = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'data', 'cosmo_seasons', '1023.json')


def use_1022():
    from battlesim.starsavior import cosmo_raid
    cosmo_raid.use_data(FIXTURE_1022)
    return FIXTURE_1022


def use_1023():
    from battlesim.starsavior import cosmo_raid
    cosmo_raid.use_data(SEASON_1023)
    return SEASON_1023
