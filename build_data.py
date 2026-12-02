"""build_data.py - 데이터 준비를 한 파일로 합친 스크립트 (예전 fetch_*.py, translate_places.py, add_zone20.py 대체)

사용법 (프로젝트 폴더에서):
  python build_data.py            # 전체 실행 (처음 한 번, 오래 걸려요)
  python build_data.py merge      # 예전 JSON 파일 합치기 (한 번만)
  python build_data.py zone20     # 와일드 존 1~20 입수정보 추가 (몇 초)
  python build_data.py extra      # 이벤트 전용 전설 / 플라티나 기라티나 입수정보 추가 (몇 초)
  python build_data.py popularity # 인기 순위만 새로 받기
  python build_data.py gen        # 세대 정보 (세대별 타입/상성, 게임 발매 순서)
  python build_data.py pla        # 레전드 아르세우스 출현 장소 넣기
  python build_data.py sets       # 배틀 세트(성격/특성/노력치/도구/기술) 받기
  python build_data.py places     # 장소 이름 번역 채우기

단계 이름: merge, data, forms, acquire, popularity, gen, sets, pla, zone20, extra, places
(merge = 예전 JSON 파일들을 data/game_data.json, data/manual.json 으로 합치기)
"""
import datetime
import json
import os
import re
import sys
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import requests

# ---------- 데이터 파일 (JSON 2개로 정리) ----------
#  data/game_data.json : 자동으로 받는 데이터 (type_chart, games, forms, encounters, evolution, popularity, place_auto)
#  data/manual.json    : 직접 고치는 데이터 (acquire = 입수정보, place_ko = 장소 이름표)
PACK = "data/game_data.json"
MANUAL_FILE = "data/manual.json"
LEGACY = {"type_chart": "data/type_chart.json", "games": "data/games.json",
          "forms": "data/forms.json", "encounters": "data/encounters.json",
          "evolution": "data/evolution.json", "popularity": "data/popularity.json",
          "place_auto": "data/place_auto.json"}
LEGACY_MANUAL = {"acquire": "data/manual_acquire.json", "place_ko": "data/place_ko.json"}


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def write_json(path, data, **kw):
    os.makedirs("data", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, **kw)


def pack_get(key):
    """game_data.json 의 key 항목. 없으면 예전 개별 파일에서 읽는다."""
    pack = read_json(PACK, {})
    if key in pack:
        return pack[key]
    old = read_json(LEGACY[key])
    if key == "popularity" and isinstance(old, dict) and "formats" in old:
        old = old["formats"]
    return old


def pack_save(key, value):
    pack = read_json(PACK, {})
    pack[key] = value
    write_json(PACK, pack)


def manual_load():
    data = read_json(MANUAL_FILE)
    if data is None:
        data = {}
    for key, old in LEGACY_MANUAL.items():
        if key not in data:
            data[key] = read_json(old, {})
    return data


def step_merge():
    """예전 JSON 파일들을 game_data.json / manual.json 으로 합친다 (이미 받은 데이터를 다시 안 받아도 돼요)"""
    pack = read_json(PACK, {})
    moved = []
    for key in LEGACY:
        if key not in pack:
            val = pack_get(key)
            if val is not None:
                pack[key] = val
                moved.append(LEGACY[key])
    write_json(PACK, pack)
    write_json(MANUAL_FILE, manual_load(), indent=1)
    moved += [p for p in LEGACY_MANUAL.values() if os.path.exists(p)]
    print("합쳐서 data/game_data.json, data/manual.json 으로 저장했어요.")
    print("이제 지워도 되는 옛 파일:", ", ".join(sorted(set(moved + ["data/place_todo.txt"]))))

def step_data():
    """게임/포켓몬/도감 데이터 (data/pokemon.csv, games.json 등)"""


    BASE = "https://pokeapi.co/api/v2"
    MAX_ID = 1025  # 너무 오래 걸리면 151(1세대)로 줄이세요

    TYPES = ["normal", "fire", "water", "electric", "grass", "ice",
             "fighting", "poison", "ground", "flying", "psychic", "bug",
             "rock", "ghost", "dragon", "dark", "steel", "fairy"]

    # PokéAPI에 한국어 이름이 없을 때 쓰는 이름표
    VERSION_KO = {
        "red": "레드", "blue": "블루", "yellow": "피카츄",
        "gold": "금", "silver": "은", "crystal": "크리스탈",
        "ruby": "루비", "sapphire": "사파이어", "emerald": "에메랄드",
        "firered": "파이어레드", "leafgreen": "리프그린",
        "diamond": "다이아몬드", "pearl": "펄", "platinum": "플라티나",
        "heartgold": "하트골드", "soulsilver": "소울실버",
        "black": "블랙", "white": "화이트", "black-2": "블랙2", "white-2": "화이트2",
        "x": "X", "y": "Y", "omega-ruby": "오메가루비", "alpha-sapphire": "알파사파이어",
        "sun": "썬", "moon": "문", "ultra-sun": "울트라썬", "ultra-moon": "울트라문",
        "lets-go-pikachu": "레츠고 피카츄", "lets-go-eevee": "레츠고 이브이",
        "sword": "소드", "shield": "실드",
        "brilliant-diamond": "브릴리언트 다이아몬드", "shining-pearl": "샤이닝 펄",
        "legends-arceus": "LEGENDS 아르세우스",
        "scarlet": "스칼렛", "violet": "바이올렛",
        "legends-z-a": "LEGENDS Z-A",
    }

    # DLC 규칙 1: 게임(version-group) 단위로 DLC를 본편에 합친다
    # (DLC 키에 들어있는 글자, 합칠 본편 키에 들어있는 글자, DLC 이름)
    DLC_RULES = [
        ("teal-mask", "scarlet-violet", "벽록의 가면"),
        ("indigo-disk", "scarlet-violet", "남청의 원반"),
        ("isle-of-armor", "sword-shield", "갑옷의 외딴섬"),
        ("crown-tundra", "sword-shield", "왕관의 설원"),
        ("mega-dimension", "legends-z", "메가 차원 러시"),
    ]

    # DLC 규칙 2: 도감 이름으로 본편과 DLC를 직접 나눈다 (규칙 1보다 우선)
    #   game : 본편 게임 키에 들어있는 글자
    #   base : 본편으로 볼 도감 이름들
    #   dlcs : DLC 키 / 이름 / DLC로 볼 도감 이름들
    DEX_SPLIT = [
        {
            "game": "legends-z",
            "base": ["lumiose-city"],
            "dlcs": [
                {"key": "mega-dimension", "label": "메가 차원 러시", "dexes": ["hyperspace"]},
            ],
        },
    ]


    def get(url):
        for _ in range(3):
            try:
                r = requests.get(url, timeout=20)
                r.raise_for_status()
                return r.json()
            except requests.RequestException:
                continue
        return None


    def species_id(entry):
        return int(entry["pokemon_species"]["url"].rstrip("/").split("/")[-1])


    def fetch_pokemon(i):
        p = get(f"{BASE}/pokemon/{i}")
        s = get(f"{BASE}/pokemon-species/{i}")
        if not p or not s:
            return None

        stats = {x["stat"]["name"]: x["base_stat"] for x in p["stats"]}
        types = [t["type"]["name"] for t in sorted(p["types"], key=lambda t: t["slot"])]
        name_ko = next((n["name"] for n in s["names"]
                        if n["language"]["name"] == "ko"), p["name"])
        chain_id = int(s["evolution_chain"]["url"].rstrip("/").split("/")[-1])
        image = (p["sprites"]["other"]["official-artwork"]["front_default"]
                 or p["sprites"]["front_default"])

        return {
            "id": i,
            "name_en": p["name"],
            "name_ko": name_ko,
            "type1": types[0],
            "type2": types[1] if len(types) > 1 else "",
            "hp": stats["hp"],
            "attack": stats["attack"],
            "defense": stats["defense"],
            "sp_attack": stats["special-attack"],
            "sp_defense": stats["special-defense"],
            "speed": stats["speed"],
            "total": sum(stats.values()),
            "legendary": s["is_legendary"] or s["is_mythical"],
            "chain_id": chain_id,
            "image": image,
        }


    def fetch_type(t):
        d = get(f"{BASE}/type/{t}")["damage_relations"]
        row = {a: 1.0 for a in TYPES}  # t 타입이 방어할 때, 공격 타입별 배율
        for x in d["double_damage_from"]:
            row[x["name"]] = 2.0
        for x in d["half_damage_from"]:
            row[x["name"]] = 0.5
        for x in d["no_damage_from"]:
            row[x["name"]] = 0.0
        return t, row


    def fetch_game(vg):
        d = get(vg["url"])
        if not d or not d["pokedexes"]:
            return None  # 도감이 없는 게임(콜로세움 등)은 제외

        ids = set()
        for pdx in d["pokedexes"]:
            dex = get(pdx["url"])
            if not dex:
                continue
            for e in dex["pokemon_entries"]:
                ids.add(species_id(e))

        names = []
        for v in d["versions"]:
            vd = get(v["url"])
            ko = None
            if vd:
                ko = next((n["name"] for n in vd["names"]
                           if n["language"]["name"] == "ko"), None)
            names.append(ko or VERSION_KO.get(v["name"], v["name"]))

        return {"key": d["name"], "name": " · ".join(names),
                "order": d["order"], "ids": sorted(ids),
                "versions": [v["name"] for v in d["versions"]],
                "dex_names": [p["name"] for p in d["pokedexes"]]}


    def dlc_rule(key):
        for dlc, base, label in DLC_RULES:
            if dlc in key:
                return base, label
        return None


    def merge_dlc(games):
        """규칙 1: DLC 게임을 본편에 붙인다. 본편 도감(base_ids)과 DLC 도감을 따로 보관해서
        나중에 DLC를 켜고 끌 수 있게 한다."""
        for g in games:
            g["base_ids"] = list(g["ids"])
            g["dlcs"] = []

        base_games = [g for g in games if not dlc_rule(g["key"])]
        for g in games:
            rule = dlc_rule(g["key"])
            if not rule:
                continue
            base_part, label = rule
            base = next((b for b in base_games if base_part in b["key"]), None)
            if base is None:
                print(f"  ! 본편을 못 찾음: {g['key']} (따로 둡니다)")
                base_games.append(g)
                continue
            base["ids"] = sorted(set(base["ids"]) | set(g["ids"]))
            base["dlcs"].append({"key": g["key"], "label": label,
                                 "versions": g["versions"], "ids": g["ids"]})
            print(f"  DLC 합침: {g['key']} → {base['key']}")
        return base_games


    def dex_ids(name):
        d = get(f"{BASE}/pokedex/{name}")
        if not d:
            print(f"  ! 도감을 못 받음: {name}")
            return None
        return {species_id(e) for e in d["pokemon_entries"]}


    def apply_dex_split(games):
        """규칙 2: 도감 이름으로 본편과 DLC를 직접 나눈다."""
        for rule in DEX_SPLIT:
            game = next((g for g in games if rule["game"] in g["key"]), None)
            if game is None:
                print(f"  ! 도감 규칙의 게임을 못 찾음: {rule['game']}")
                continue

            base_ids = set()
            for name in rule["base"]:
                ids = dex_ids(name)
                if ids is None:
                    base_ids = None
                    break
                base_ids |= ids
            if base_ids is None:
                print(f"  ! {game['key']}: 도감 규칙을 건너뜁니다")
                continue

            all_ids = set(base_ids)
            for spec in rule["dlcs"]:
                ids = set()
                for name in spec["dexes"]:
                    got = dex_ids(name)
                    if got is None:
                        continue
                    ids |= got

                dlc = next((d for d in game["dlcs"] if spec["key"] in d["key"]), None)
                if dlc is None:
                    dlc = {"key": spec["key"], "label": spec["label"], "versions": [], "ids": []}
                    game["dlcs"].append(dlc)
                dlc["ids"] = sorted(ids)
                all_ids |= ids
                print(f"  도감 분리: {game['key']} 본편 {len(base_ids)}마리 / "
                      f"DLC {dlc['key']} {len(ids)}마리")

            game["base_ids"] = sorted(base_ids)
            game["ids"] = sorted(all_ids)
        return games


    os.makedirs("data", exist_ok=True)

    print("타입 상성표 받는 중...")
    with ThreadPoolExecutor(6) as ex:
        chart = dict(ex.map(fetch_type, TYPES))
    pack_save("type_chart", chart)

    if not os.path.exists("data/pokemon.csv"):  # 이미 받았으면 건너뜀
        print("포켓몬 데이터 받는 중... (몇 분 걸려요)")
        with ThreadPoolExecutor(10) as ex:
            rows = [r for r in ex.map(fetch_pokemon, range(1, MAX_ID + 1)) if r]
        pd.DataFrame(rows).to_csv("data/pokemon.csv", index=False, encoding="utf-8-sig")
        print(f"포켓몬 {len(rows)}마리 저장")

    print("게임별 도감 받는 중...")
    vgs = get(f"{BASE}/version-group?limit=100")["results"]
    with ThreadPoolExecutor(5) as ex:
        games = [g for g in ex.map(fetch_game, vgs) if g]
    games.sort(key=lambda g: g["order"])
    games = merge_dlc(games)
    games = apply_dex_split(games)

    pack_save("games", games)
    print(f"게임 {len(games)}개 저장. 완료!")
    print("게임 키 목록:", ", ".join(g["key"] for g in games))

    # 확인용: 갑주무사(768)가 어디에 들어갔는지
    for g in games:
        if "legends-z" in g["key"]:
            print(f"[확인] {g['key']}: 갑주무사 본편 포함? {768 in g['base_ids']}")
            for d in g["dlcs"]:
                print(f"[확인] DLC {d['key']}: 갑주무사 포함? {768 in d['ids']}")


def step_forms():
    """폼 정보 (forms.json)"""


    BASE = "https://pokeapi.co/api/v2"
    REGIONS = ["alola", "galar", "hisui", "paldea"]
    REGION_KO = {"alola": "알로라", "galar": "가라르", "hisui": "히스이", "paldea": "팔데아"}
    SKIP = {"cap", "totem", "gmax", "eternamax", "starter"}  # 계산에 쓸 필요가 없는 폼
    STAT_COLS = ["hp", "attack", "defense", "sp_attack", "sp_defense", "speed"]

    # 폼 이름 조각의 한국어 (없으면 영어 그대로 표시)
    TOKEN_KO = {
        "origin": "오리진", "sky": "스카이", "land": "랜드", "attack": "어택",
        "defense": "디펜스", "speed": "스피드", "zen": "달마", "blade": "블레이드",
        "therian": "영물", "black": "블랙", "white": "화이트", "crowned": "열왕",
        "complete": "퍼펙트", "ash": "지우", "ultra": "울트라", "unbound": "구속해방",
        "primal": "원시", "heat": "히트", "wash": "워시", "frost": "프로스트",
        "fan": "스핀", "mow": "커트", "sunny": "태양", "rainy": "빗방울", "snowy": "눈",
        "midnight": "한밤중", "dusk": "황혼", "dawn": "새벽", "school": "군집",
        "meteor": "유성", "hangry": "배고픈", "fire": "불꽃", "water": "물",
        "grass": "풀", "electric": "전기", "ice": "얼음", "ghost": "고스트",
        "dark": "악", "fairy": "페어리", "flying": "비행", "psychic": "에스퍼",
        "steel": "강철", "rock": "바위", "ground": "땅", "poison": "독",
        "fighting": "격투", "dragon": "드래곤", "bug": "벌레", "normal": "노말",
        "stellar": "스텔라", "terastal": "테라스탈", "hero": "마이티", "roaming": "도보",
    }

    # 공식 이름이 따로 있는 폼 (검색하기 쉽게 띄어쓰기 없이 적음)
    SPECIAL = {
        ("rotom", "heat"): "히트로토무",
        ("rotom", "wash"): "워시로토무",
        ("rotom", "frost"): "프로스트로토무",
        ("rotom", "fan"): "스핀로토무",
        ("rotom", "mow"): "커트로토무",
        ("kyurem", "black"): "블랙큐레무",
        ("kyurem", "white"): "화이트큐레무",
        ("calyrex", "ice"): "백마버드렉스",
        ("calyrex", "shadow"): "흑마버드렉스",
        ("zacian", "crowned"): "검왕자시안",
        ("zamazenta", "crowned"): "방패왕자마젠타",
        ("necrozma", "dusk"): "황혼의갈기네크로즈마",
        ("necrozma", "dawn"): "새벽날개네크로즈마",
        ("necrozma", "ultra"): "울트라네크로즈마",
        ("groudon", "primal"): "원시그란돈",
        ("kyogre", "primal"): "원시가이오가",
    }

    df = pd.read_csv("data/pokemon.csv", encoding="utf-8-sig").fillna({"type2": ""})
    BASE_ROWS = {int(r.id): r for r in df.itertuples()}


    def get(url):
        for _ in range(3):
            try:
                r = requests.get(url, timeout=20)
                r.raise_for_status()
                return r.json()
            except requests.RequestException:
                continue
        return None


    def parse(p):
        stats = {x["stat"]["name"]: x["base_stat"] for x in p["stats"]}
        types = [t["type"]["name"] for t in sorted(p["types"], key=lambda t: t["slot"])]
        art = (p["sprites"].get("other") or {}).get("official-artwork") or {}
        image = art.get("front_default") or p["sprites"].get("front_default") or ""
        return {
            "pokemon_id": p["id"],
            "type1": types[0],
            "type2": types[1] if len(types) > 1 else "",
            "hp": stats["hp"],
            "attack": stats["attack"],
            "defense": stats["defense"],
            "sp_attack": stats["special-attack"],
            "sp_defense": stats["special-defense"],
            "speed": stats["speed"],
            "total": sum(stats.values()),
            "image": image,
        }


    def differs(info, row):
        """기본 폼과 타입이나 종족값이 다른가"""
        if (info["type1"], info["type2"]) != (row.type1, row.type2):
            return True
        return any(info[c] != getattr(row, c) for c in STAT_COLS)


    def make_label(species, name_ko, key, kind):
        if (species, key) in SPECIAL:
            return SPECIAL[(species, key)]
        tokens = key.split("-")
        if kind == "region":
            return f"{REGION_KO[key]} {name_ko}"
        if tokens[0] == "mega":
            return "메가" + name_ko + "".join(t.upper() for t in tokens[1:])
        if tokens[0] == "primal":
            return "원시" + name_ko
        words = [TOKEN_KO.get(t) or REGION_KO.get(t) or t.title() for t in tokens]
        return f"{name_ko} ({' '.join(words)})"


    def fetch_forms(i):
        """종 i의 폼 중 타입이나 종족값이 달라지는 것들"""
        s = get(f"{BASE}/pokemon-species/{i}")
        row = BASE_ROWS.get(i)
        if not s or row is None:
            return str(i), {}

        species = s["name"]
        name_ko = row.name_ko
        forms, taken = {}, set()

        for v in s["varieties"]:
            if v["is_default"]:
                continue
            slug = v["pokemon"]["name"]
            key = slug[len(species) + 1:] if slug.startswith(species + "-") else slug
            tokens = key.split("-")
            if SKIP & set(tokens):
                continue

            region = next((r for r in REGIONS if r in tokens), None)
            if region and region not in taken:
                taken.add(region)
                key, kind = region, "region"
            else:
                kind = "mega" if tokens[0] == "mega" else "other"

            p = get(v["pokemon"]["url"])
            if not p:
                continue
            info = parse(p)
            if kind != "region" and not differs(info, row):
                continue  # 겉모습만 다른 폼은 제외

            info["label"] = make_label(species, name_ko, key, kind)
            info["kind"] = kind
            forms[key] = info

        return str(i), forms


    print("폼 정보 받는 중... (몇 분 걸려요)")
    with ThreadPoolExecutor(10) as ex:
        forms = {sid: f for sid, f in ex.map(fetch_forms, df.id.tolist()) if f}

    pack_save("forms", forms)

    kinds = {}
    for fs in forms.values():
        for info in fs.values():
            kinds[info["kind"]] = kinds.get(info["kind"], 0) + 1
    print(f"완료! {len(forms)}종, 폼 {sum(kinds.values())}개 저장 {kinds}")


# ---------- 장소 이름 (슬러그 → 한국어 직역) ----------
SLUG_REGION_KO = {"kanto": "관동", "johto": "성도", "hoenn": "호연", "sinnoh": "신오",
             "unova": "하나", "kalos": "칼로스", "alola": "알로라", "galar": "가라르",
             "paldea": "팔데아", "hisui": "히스이"}

SLUG_WORD_KO = {"cave": "동굴", "forest": "숲", "city": "시티", "town": "타운",
           "mt": "산", "mount": "산", "mountain": "산", "lake": "호수",
           "island": "섬", "tower": "탑", "tunnel": "터널", "ruins": "유적",
           "path": "길", "bridge": "다리", "desert": "사막", "meadow": "초원",
           "mansion": "저택", "power": "발전", "plant": "소", "safari": "사파리",
           "zone": "존", "victory": "챔피언", "road": "로드", "route": "도로",
           "gate": "게이트", "garden": "정원", "park": "공원", "grotto": "동굴",
           "beach": "해변", "sea": "바다", "ocean": "바다", "pond": "연못",
           "marsh": "습지", "swamp": "늪", "village": "마을", "harbor": "항구",
           "port": "항구", "entrance": "입구", "exit": "출구", "north": "북쪽",
           "south": "남쪽", "east": "동쪽", "west": "서쪽", "inside": "내부",
           "outside": "외부", "area": "", "the": "", "of": "", "and": "",
           "ruin": "유적", "valley": "계곡", "hill": "언덕", "field": "들판",
           "woods": "숲", "coast": "해안", "bay": "만", "canyon": "협곡",
           "peak": "봉우리", "falls": "폭포", "waterfall": "폭포"}


def translate_slug(slug):
    """한국어 데이터가 없는 지명을 단어 사전으로 최대한 한국어로 바꾼다."""
    tokens = slug.split("-")
    out = []
    if tokens and tokens[0] in SLUG_REGION_KO:
        out.append(SLUG_REGION_KO[tokens[0]])
        tokens = tokens[1:]
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if t == "route" and i + 1 < len(tokens) and tokens[i + 1].isdigit():
            out.append(f"{tokens[i + 1]}번도로")
            i += 2
            continue
        m = re.fullmatch(r"(b?)(\d+)f", t)
        if m:
            out.append(("지하 " if m.group(1) else "") + f"{m.group(2)}층")
        elif t in SLUG_WORD_KO:
            if SLUG_WORD_KO[t]:
                out.append(SLUG_WORD_KO[t])
        else:
            out.append(t.title())
        i += 1
    return " ".join(out) or slug



def step_acquire():
    """출현 장소·진화 정보 (encounters.json, evolution.json)"""


    BASE = "https://pokeapi.co/api/v2"
    _cache = {}




    def get(url):
        for _ in range(3):
            try:
                r = requests.get(url, timeout=20)
                r.raise_for_status()
                return r.json()
            except requests.RequestException:
                continue
        return None




    def ko_name(kind, slug):
        """item / move / location 의 한국어 이름"""
        key = (kind, slug)
        if key not in _cache:
            d = get(f"{BASE}/{kind}/{slug}")
            name = None
            if d:
                name = next((n["name"] for n in d.get("names", [])
                             if n["language"]["name"] == "ko"), None)
            if not name:
                name = (translate_slug(slug) if kind == "location"
                        else slug.replace("-", " ").title())
            _cache[key] = name
        return _cache[key]


    def area_ko(slug):
        """출현 지역(location-area)의 한국어 이름"""
        key = ("area", slug)
        if key not in _cache:
            d = get(f"{BASE}/location-area/{slug}")
            if d:
                _cache[key] = ko_name("location", d["location"]["name"])
            else:
                _cache[key] = translate_slug(slug)
        return _cache[key]


    def fetch_enc(pokemon_id):
        """포켓몬(pokemon id)이 버전별로 어디서 나오는지"""
        data = get(f"{BASE}/pokemon/{pokemon_id}/encounters") or []
        result = {}
        for area in data:
            loc = area_ko(area["location_area"]["name"])
            for vd in area["version_details"]:
                ver = vd["version"]["name"]
                methods = {}
                for e in vd["encounter_details"]:
                    m = e["method"]["name"]
                    methods[m] = max(methods.get(m, 0), e["chance"])
                for m, chance in methods.items():
                    result.setdefault(ver, []).append(
                        {"loc": loc, "method": m, "chance": chance})
        return result


    def fetch_enc_job(job):
        key, pokemon_id = job
        return key, fetch_enc(pokemon_id)


    def describe(ev):
        parts = []
        trigger = ev["trigger"]["name"]
        if ev.get("min_level"):
            parts.append(f"레벨 {ev['min_level']}")
        if ev.get("item"):
            parts.append(f"{ko_name('item', ev['item']['name'])} 사용")
        if trigger == "trade":
            held = ev.get("held_item")
            parts.append("통신교환" + (f" ({ko_name('item', held['name'])} 지닌 채)" if held else ""))
        elif ev.get("held_item"):
            parts.append(f"{ko_name('item', ev['held_item']['name'])} 지닌 채")
        if ev.get("min_happiness"):
            parts.append("친밀도 높음")
        if ev.get("time_of_day"):
            parts.append({"day": "낮", "night": "밤"}.get(ev["time_of_day"], ev["time_of_day"]))
        if ev.get("known_move"):
            parts.append(f"{ko_name('move', ev['known_move']['name'])} 습득 상태")
        if ev.get("location"):
            parts.append(f"{ko_name('location', ev['location']['name'])}에서")
        return ", ".join(parts) or "특수 조건"


    def fetch_chain(cid):
        d = get(f"{BASE}/evolution-chain/{cid}")
        out = {}
        if not d:
            return out

        def walk(node, parent):
            sid = int(node["species"]["url"].rstrip("/").split("/")[-1])
            if parent is not None and node["evolution_details"]:
                out[str(sid)] = {"from": parent,
                                 "how": describe(node["evolution_details"][0])}
            for c in node["evolves_to"]:
                walk(c, sid)

        walk(d["chain"], None)
        return out


    df = pd.read_csv("data/pokemon.csv", encoding="utf-8-sig")

    # 기본 폼: 키는 "37" 처럼, 지방 폼: 키는 "37:alola" 처럼 저장
    jobs = [(str(i), i) for i in df.id.tolist()]
    forms = pack_get("forms")
    if forms:
        for sid, regions in forms.items():
            for region, info in regions.items():
                jobs.append((f"{sid}:{region}", info["pokemon_id"]))
    else:
        print("! data/forms.json 이 없어요. python build_data.py forms 를 먼저 실행하면 지방 폼 출현 장소도 받아요.")

    print(f"출현 장소 받는 중... ({len(jobs)}개, 5~10분 걸릴 수 있어요)")
    with ThreadPoolExecutor(10) as ex:
        enc = dict(ex.map(fetch_enc_job, jobs))
    pack_save("encounters", enc)

    print("진화 정보 받는 중...")
    evo = {}
    with ThreadPoolExecutor(10) as ex:
        for part in ex.map(fetch_chain, sorted(df.chain_id.unique().tolist())):
            evo.update(part)
    pack_save("evolution", evo)

    print("완료!")


def step_popularity():
    """사용률 인기 순위 (popularity.json)"""


    BASE = "https://www.smogon.com/stats"
    HEADERS = {"User-Agent": "pokemon-party-app/1.0"}
    CUTOFF = 0          # 0 = 모든 레이팅의 대전 (가장 넓은 집계)
    MONTHS_BACK = 8     # 최근 몇 개월까지 거슬러 올라가며 파일을 찾을지
    # Ubers: OU 에서 금지된 강한 포켓몬(예: 날개치는머리)의 사용률을 보완하려고 함께 받는다
    FORMATS = ["gen1ou", "gen2ou", "gen3ou", "gen4ou", "gen5ou",
               "gen6ou", "gen7ou", "gen8ou", "gen9ou", "gen9legendszaou",
               "gen1ubers", "gen2ubers", "gen3ubers", "gen4ubers", "gen5ubers",
               "gen6ubers", "gen7ubers", "gen8ubers", "gen9ubers"]


    def norm(s):
        s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
        return re.sub(r"[^a-z0-9]", "", s.lower())


    df = pd.read_csv("data/pokemon.csv", encoding="utf-8-sig")

    # 이름 -> 종 번호. 1순위: 전체 이름, 2순위: 폼 이름을 뗀 앞부분 (landorus-incarnate -> landorus)
    SPECIES = {norm(n): int(i) for i, n in zip(df.id, df.name_en)}
    for i, n in zip(df.id, df.name_en):
        parts = n.split("-")
        for k in range(len(parts) - 1, 0, -1):
            SPECIES.setdefault(norm("-".join(parts[:k])), int(i))

    UNMATCHED = set()


    def lookup(name):
        parts = name.split("-")
        for k in range(len(parts), 0, -1):
            sid = SPECIES.get(norm("-".join(parts[:k])))
            if sid is not None:
                return sid
        return None


    def parse(text):
        """Smogon 사용률 표를 읽어 {종 번호: 사용률(%)} 로 만든다. 같은 종의 폼은 합친다."""
        usage = {}
        for line in text.splitlines():
            cells = [c.strip() for c in line.split("|")]
            if len(cells) < 4 or not cells[1].isdigit():
                continue
            try:
                value = float(cells[3].rstrip("%"))
            except ValueError:
                continue
            sid = lookup(cells[2])
            if sid is None:
                UNMATCHED.add(cells[2])
                continue
            usage[sid] = usage.get(sid, 0.0) + value
        return usage


    def recent_months():
        today = datetime.date.today()
        y, m = today.year, today.month
        out = []
        for _ in range(MONTHS_BACK):
            m -= 1                      # 이번 달 통계는 다음 달 1일에 올라오므로 지난달부터
            if m == 0:
                y, m = y - 1, 12
            out.append(f"{y}-{m:02d}")
        return out


    def fetch_format(fmt):
        for month in recent_months():
            url = f"{BASE}/{month}/{fmt}-{CUTOFF}.txt"
            try:
                r = requests.get(url, headers=HEADERS, timeout=30)
            except requests.RequestException:
                continue
            if r.status_code != 200:
                continue
            usage = parse(r.text)
            if usage:
                return month, usage
        return None, {}


    result = {}
    for fmt in FORMATS:
        month, usage = fetch_format(fmt)
        if usage:
            result[fmt] = {"month": month, "usage": {str(k): round(v, 4) for k, v in usage.items()}}
            print(f"  {fmt}: {month} 통계, {len(usage)}종")
        else:
            print(f"  {fmt}: 통계 파일을 찾지 못했어요 (건너뜁니다)")

    pack_save("popularity", result)

    print(f"완료! 형식 {len(result)}개 저장")
    if UNMATCHED:
        print("이름을 못 찾은 항목:", ", ".join(sorted(UNMATCHED)[:20]))


def step_places():
    """장소 이름 기계 번역 (place_auto.json)"""


    from party import AUTO, needs_translation

    GOOGLE = "https://translate.googleapis.com/translate_a/single"
    MYMEMORY = "https://api.mymemory.translated.net/get"
    EMAIL = ""  # 선택: 본인 이메일을 적으면 MyMemory의 하루 사용 한도가 늘어날 수 있어요
    HEADERS = {"User-Agent": "Mozilla/5.0 (pokemon-party-app)"}


    class Blocked(Exception):
        """번역 서비스가 요청을 막았다 (429 등)"""


    class AllBlocked(Exception):
        """쓸 수 있는 번역 서비스가 더 없다"""


    def collect():
        """encounters.json 에 나오는 장소 이름과 등장 횟수"""
        enc = pack_get("encounters") or {}
        count = {}
        for versions in enc.values():
            for spots in versions.values():
                for s in spots:
                    for name in [s["loc"]] + list(s.get("spots", [])):
                        count[name] = count.get(name, 0) + 1
        return count


    def google(text):
        r = requests.get(GOOGLE, params={"client": "gtx", "sl": "en", "tl": "ko",
                                         "dt": "t", "q": text},
                         headers=HEADERS, timeout=20)
        if r.status_code in (403, 429):
            raise Blocked("google")
        r.raise_for_status()
        data = r.json()
        return "".join(part[0] for part in data[0] if part and part[0])


    def mymemory(text):
        params = {"q": text, "langpair": "en|ko"}
        if EMAIL:
            params["de"] = EMAIL
        r = requests.get(MYMEMORY, params=params, headers=HEADERS, timeout=20)
        if r.status_code in (403, 429):
            raise Blocked("mymemory")
        r.raise_for_status()
        data = r.json()
        out = (data.get("responseData") or {}).get("translatedText") or ""
        if (data.get("quotaFinished") or "MYMEMORY WARNING" in out.upper()
                or str(data.get("responseStatus")) == "429"):
            raise Blocked("mymemory")
        return out


    # (이름, 번역 함수, 요청 사이 대기 시간)
    BACKENDS = [("Google", google, 0.4), ("MyMemory", mymemory, 1.0)]


    def translate(name, state):
        """현재 번역 서비스로 번역한다. 막히면 다음 서비스로 넘어가고, 모두 막히면 AllBlocked."""
        while state["active"] < len(BACKENDS):
            label, fn, delay = BACKENDS[state["active"]]
            try:
                out = fn(name)
                time.sleep(delay)
                return out
            except Blocked:
                state["active"] += 1
                if state["active"] < len(BACKENDS):
                    nxt = BACKENDS[state["active"]][0]
                    print(f"  ! {label} 이(가) 요청을 막았어요 → {nxt}(으)로 바꿔서 계속해요")
                else:
                    print(f"  ! {label} 도 막혔어요")
            except requests.RequestException as e:
                print(f"  ! 네트워크 오류: {name} ({e})")
                return ""
        raise AllBlocked()


    def save(auto):
        pack_save("place_auto", auto)


    # ---- 1단계: 공식 한국어 이름 (직역보다 우선) ----
    RAW = "https://raw.githubusercontent.com/PokeAPI/pokeapi/master/data/v2/csv/"
    WIKIDEX = "https://www.wikidex.net/wiki/Lista_de_localizaciones_en_todos_los_idiomas"

    def norm(t):
        t = str(t).replace("\u2019", "'").replace("\u00e9", "e")
        return re.sub(r"\s+", " ", re.sub(r"\[.*?\]", "", t)).strip().lower()

    def parse_tables(html):
        """표(<table>)를 [[칸 글자, ...] ...] 목록으로. lxml 같은 추가 설치 없이 표준 라이브러리만 쓴다."""
        from html.parser import HTMLParser

        class P(HTMLParser):
            def __init__(self):
                super().__init__()
                self.tables, self.depth, self.row, self.cell = [], 0, None, None

            def handle_starttag(self, tag, attrs):
                if tag == "table":
                    self.depth += 1
                    if self.depth == 1:
                        self.tables.append([])
                elif self.depth == 1 and tag == "tr":
                    self.row = []
                elif self.depth == 1 and tag in ("td", "th") and self.row is not None:
                    self.cell = []

            def handle_endtag(self, tag):
                if tag == "table":
                    self.depth -= 1
                elif self.depth == 1 and tag in ("td", "th") and self.cell is not None:
                    self.row.append(re.sub(r"\s+", " ", "".join(self.cell)).strip())
                    self.cell = None
                elif self.depth == 1 and tag == "tr" and self.row is not None:
                    if self.row:
                        self.tables[-1].append(self.row)
                    self.row = None

            def handle_data(self, data):
                if self.cell is not None:
                    self.cell.append(data)

        p = P()
        p.feed(html)
        return p.tables

    def wikidex_names():
        """위키덱스 '모든 언어 지명 표'에서 {영어 이름: 한국어 공식 이름}"""
        out = {}
        try:
            r = requests.get(WIKIDEX, headers=HEADERS, timeout=90)
            r.raise_for_status()
            tables = parse_tables(r.text)
        except Exception as e:
            print(f"  ! 위키덱스 지명 표를 못 받았어요 ({e}) → PokéAPI 공식 이름만 써요")
            return out
        for rows in tables:
            en_i = ko_i = None
            for row in rows:
                labels = [norm(c) for c in row]
                if en_i is None:
                    en_i = next((i for i, c in enumerate(labels) if c.startswith("ingl")), None)
                    ko_i = next((i for i, c in enumerate(labels) if c.startswith("corean")), None)
                    continue            # 머리글 줄
                if en_i is None or ko_i is None or max(en_i, ko_i) >= len(row):
                    continue
                en = row[en_i]
                ko = re.sub(r"\[.*?\]", "", row[ko_i]).strip()
                if en and re.search(r"[\uac00-\ud7a3]", ko) and not re.search(r"[A-Za-z]{3}", ko):
                    out.setdefault(norm(en), ko)
        return out
        for t in tables:
            cols = {}
            for c in t.columns:
                label = norm(" ".join(map(str, c)) if isinstance(c, tuple) else c)
                cols[label] = c
            en_c = next((c for k, c in cols.items() if k.startswith("ingl")), None)
            ko_c = next((c for k, c in cols.items() if k.startswith("corean")), None)
            if en_c is None or ko_c is None:
                continue
            for en, ko in zip(t[en_c], t[ko_c]):
                if not isinstance(en, str) or not isinstance(ko, str):
                    continue
                ko = re.sub(r"\[.*?\]", "", ko).strip()
                if re.search(r"[\uac00-\ud7a3]", ko) and not re.search(r"[A-Za-z]{3}", ko):
                    out.setdefault(norm(en), ko)
        return out

    def official_map():
        """{직역 이름 또는 영어 이름(소문자): 공식 한국어 이름}"""
        try:
            locs = pd.read_csv(RAW + "locations.csv")
            names = pd.read_csv(RAW + "location_names.csv")
        except Exception as e:
            print(f"  ! PokéAPI 지명 CSV를 못 받았어요 ({e})")
            return {}
        en = dict(zip(names[names.local_language_id == 9].location_id,
                      names[names.local_language_id == 9].name))
        ko = dict(zip(names[names.local_language_id == 3].location_id,
                      names[names.local_language_id == 3].name))
        wiki = wikidex_names()
        print(f"  위키덱스 공식 지명 {len(wiki)}개, PokéAPI 한국어 지명 {len(ko)}개")
        mapping = {}
        for _, row in locs.iterrows():
            lid, slug = int(row["id"]), str(row["identifier"])
            en_name = en.get(lid, "")
            off = ko.get(lid)
            if not off and en_name:
                key = norm(en_name)
                off = wiki.get(key)
                if not off:   # 위키덱스는 Town/City 표기가 다를 때가 있어요
                    for a, b in ((" town", " city"), (" city", " town")):
                        if key.endswith(a) and wiki.get(key[:-len(a)] + b):
                            off = wiki[key[:-len(a)] + b]
                            break
            if not off:
                continue
            for k in (translate_slug(slug), en_name):
                if k and k.lower().strip() != off.lower():
                    mapping[k.lower().strip()] = off
        return mapping

    official = official_map()
    manual_exact = {k.lower() for k in (manual_load().get("place_ko", {}).get("exact", {}))}
    official = {k: v for k, v in official.items() if k not in manual_exact}

    count = collect()
    todo = sorted((n for n in count if needs_translation(n)), key=lambda n: -count[n])
    todo = [n for n in todo if n.lower() not in official]
    print(f"번역이 필요한 장소 이름: {len(todo)}개")

    auto = dict(AUTO)
    auto.update(official)
    print(f"공식 한국어 이름으로 바꿀 장소 {len(official)}개")
    state = {"active": 0}
    added = 0

    try:
        for i, name in enumerate(todo, 1):
            ko = translate(name, state).strip()
            if not ko or ko.lower() == name.lower():
                print(f"  - {i}/{len(todo)}  {name}  (번역 결과 없음)")
                continue
            auto[name.lower()] = ko
            added += 1
            print(f"  {i}/{len(todo)}  {name}  →  {ko}")
            if added % 20 == 0:
                save(auto)
    except AllBlocked:
        print("쓸 수 있는 번역 서비스가 모두 막혔어요. 잠시 뒤에 다시 실행하면 이어서 해요.")

    save(auto)

    remaining = [n for n in todo if n.lower() not in auto]
    pack_save("place_todo", remaining)

    print(f"완료! 이번에 {added}개를 번역해서 data/game_data.json 에 저장했어요.")
    if remaining:
        print(f"아직 번역이 안 된 이름 {len(remaining)}개 (data/game_data.json 의 place_todo). 앞부분:")
        print("  " + ", ".join(remaining[:30]))
        print("  → 이름표를 직접 고치려면 data/manual.json 의 place_ko 에 적으세요.")



# ---------- 배틀 세트 (성격 / 특성 / 노력치 / 도구 / 기술) ----------
NATURE_KO = {
    "Hardy": "노력", "Lonely": "외로움", "Brave": "용감", "Adamant": "고집", "Naughty": "개구쟁이",
    "Bold": "대담", "Docile": "온순", "Relaxed": "무사태평", "Impish": "장난꾸러기", "Lax": "촐랑",
    "Timid": "겁쟁이", "Hasty": "성급", "Serious": "성실", "Jolly": "명랑", "Naive": "천진난만",
    "Modest": "조심", "Mild": "의젓", "Quiet": "냉정", "Bashful": "수줍음", "Rash": "덜렁",
    "Calm": "차분", "Gentle": "얌전", "Sassy": "건방", "Careful": "신중", "Quirky": "변덕"}
EV_NAMES = ["HP", "공격", "방어", "특공", "특방", "속도"]
WORLD_FORM_TAGS = ("mega", "alola", "galar", "hisui", "paldea", "gmax", "primal", "therian", "origin",
                   "crowned", "eternamax", "ash", "totem", "bloodmoon", "wellspring", "hearthflame", "cornerstone")
# 세트 묶음 이름 -> 받을 Smogon 형식 (앞쪽 형식이 우선). 게임의 세대에 맞는 묶음을 쓴다.
SET_GROUPS = {"9": ["gen9ou", "gen9ubers", "gen9uu", "gen9ru", "gen9nu", "gen9pu", "gen9zu", "gen9nationaldex"],
              "za": ["gen9legendszaou"], "bdsp": ["gen8bdspou"], "lg": ["gen7letsgoou"]}
for _g in range(1, 9):
    SET_GROUPS[str(_g)] = [f"gen{_g}ou", f"gen{_g}ubers", f"gen{_g}uu", f"gen{_g}ru", f"gen{_g}nu"]


def _norm_name(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _top(weights, n=1, skip=("", "Nothing", "Other")):
    items = [(k, v) for k, v in (weights or {}).items() if k not in skip]
    items.sort(key=lambda kv: -kv[1])
    return [k for k, _ in items[:n]]


def format_evs(spread_key):
    """'Jolly:0/252/0/0/4/252' -> ('명랑', '공격 252 / 속도 252 / 특방 4')"""
    nature, _, evs = spread_key.partition(":")
    nums = [int(x) for x in evs.split("/")] if evs else []
    parts = [f"{EV_NAMES[i]} {n}" for i, n in sorted(enumerate(nums), key=lambda t: -t[1]) if n > 0]
    return NATURE_KO.get(nature, nature), " / ".join(parts) if parts else "노력치 없음"


def _make_set(e, tr, mtype):
    spreads = _top(e.get("Spreads"))
    if not spreads:
        return None
    nature, evs = format_evs(spreads[0])
    abilities = _top(e.get("Abilities"))
    items = _top(e.get("Items"))
    moves = _top(e.get("Moves"), 4)
    return {"nature": nature, "evs": evs,
            "ability": tr("ability", abilities[0]) if abilities else "",
            "item": tr("item", items[0]) if items else "",
            "moves": [{"n": tr("move", m), "t": mtype(m)} for m in moves]}


def sets_from_chaos(chaos, exact, loose, tr, mtype=lambda n: ""):
    """Smogon chaos JSON -> {종 번호: 세트}. exact/loose: 이름->종 번호, tr(kind, 영문이름)->한글 이름"""
    out = {}
    entries = (chaos or {}).get("data", {})
    ranked = sorted(entries.items(), key=lambda kv: -sum((kv[1].get("Abilities") or {}).values()))
    for name, e in ranked:                       # 메가진화 세트: "Charizard-Mega-X" -> "6:mega-x"
        low = name.lower()
        if "-mega" not in low:
            continue
        base, _, suffix = low.partition("-mega")
        sid = exact.get(_norm_name(base)) or loose.get(_norm_name(base))
        form = "mega" + suffix                   # "" / "-x" / "-y" / "-z"
        if sid is None or f"{sid}:{form}" in out:
            continue
        s = _make_set(e, tr, mtype)
        if s:
            out[f"{sid}:{form}"] = s
    for pass_no in (1, 2):
        for name, e in ranked:
            key = _norm_name(name)
            if pass_no == 1:
                sid = exact.get(key)
            else:
                low = name.lower()
                if any(t in low for t in WORLD_FORM_TAGS):
                    continue
                sid = loose.get(key)
            if sid is None or sid in out:
                continue
            s = _make_set(e, tr, mtype)
            if s:
                out[sid] = s
    return out


def step_sets():
    """Smogon 사용 세트(세대별) -> game_data.json 의 sets (성격, 특성, 노력치, 도구, 기술)"""
    df = pd.read_csv("data/pokemon.csv", encoding="utf-8-sig")
    exact = {_norm_name(n): int(i) for i, n in zip(df.id, df.name_en)}
    loose = dict(exact)
    for i, n in zip(df.id, df.name_en):
        parts = n.split("-")
        for k in range(len(parts) - 1, 0, -1):
            loose.setdefault(_norm_name("-".join(parts[:k])), int(i))

    base = "https://raw.githubusercontent.com/PokeAPI/pokeapi/master/data/v2/csv/"
    names = {}
    for kind, fname, idcol in (("ability", "ability_names.csv", "ability_id"),
                               ("move", "move_names.csv", "move_id"),
                               ("item", "item_names.csv", "item_id")):
        print(f"  {kind} 이름표 받는 중...")
        t = pd.read_csv(base + fname)
        en = t[t.local_language_id == 9].set_index(idcol)["name"].to_dict()
        ko = t[t.local_language_id == 3].set_index(idcol)["name"].to_dict()
        names[kind] = {_norm_name(en_name): ko.get(i, en_name) for i, en_name in en.items()}

    def tr(kind, en_name):
        return names[kind].get(_norm_name(en_name), en_name)

    # 기술 타입 (영문 타입 이름). "Hidden Power Fire" 는 이름 끝의 타입을 쓴다
    types_t = pd.read_csv(base + "types.csv").set_index("id")["identifier"].to_dict()
    moves_t = pd.read_csv(base + "moves.csv")
    mname = pd.read_csv(base + "move_names.csv")
    men = mname[mname.local_language_id == 9].set_index("move_id")["name"].to_dict()
    mtype_map = {_norm_name(men[i]): types_t.get(t, "") for i, t in zip(moves_t.id, moves_t.type_id) if i in men}

    def mtype(en_name):
        t = mtype_map.get(_norm_name(en_name))
        if t:
            return t
        low = en_name.lower()
        if low.startswith("hidden power "):
            return low.split()[-1]
        return ""

    # 메가스톤: 도구 이름과 가장 길게 겹치는 포켓몬을 찾는다 (charizardite-x -> charizard, 폼 mega-x)
    items_t = pd.read_csv(base + "items.csv")
    cats = pd.read_csv(base + "item_categories.csv").set_index("id")["identifier"].to_dict()
    iname = pd.read_csv(base + "item_names.csv")
    ik = iname[iname.local_language_id == 3].set_index("item_id")["name"].to_dict()
    species = [(int(i), n.replace("-", "")) for i, n in zip(df.id, df.name_en)]
    stones = {}
    for iid, ident, cat in zip(items_t.id, items_t.identifier, items_t.category_id):
        if cats.get(cat) != "mega-stones":
            continue
        stem, suffix = ident, ""
        if ident[-2:] in ("-x", "-y", "-z"):
            stem, suffix = ident[:-2], ident[-2:]
        best, best_len, best_name = None, 0, 0
        for sid, nm in species:
            n = 0
            while n < min(len(stem), len(nm)) and stem[n] == nm[n]:
                n += 1
            # 겹치는 길이가 같으면 이름이 짧은 쪽 (pidgeotite -> pidgeot, pidgeotto 아님)
            if n > best_len or (n == best_len and best is not None and len(nm) < best_name):
                best, best_len, best_name = sid, n, len(nm)
        if best is not None and best_len >= 5:
            stones.setdefault(str(best), {})["mega" + suffix] = ik.get(iid, ident)
    pack_save("mega_stones", stones)
    print(f"  메가스톤 {sum(len(v) for v in stones.values())}개 연결")

    today = datetime.date.today()
    months, y, m = [], today.year, today.month
    for _ in range(8):
        m -= 1
        if m == 0:
            y, m = y - 1, 12
        months.append(f"{y}-{m:02d}")

    all_sets = {}
    for group, formats in SET_GROUPS.items():
        sets = {}
        for fmt in formats:
            chaos = None
            for month in months:
                for cutoff in ("1500", "0"):
                    url = f"https://www.smogon.com/stats/{month}/chaos/{fmt}-{cutoff}.json"
                    try:
                        r = requests.get(url, timeout=120)
                    except requests.RequestException:
                        continue
                    if r.status_code == 200:
                        try:
                            chaos = r.json()
                        except ValueError:
                            continue
                        break
                if chaos:
                    break
            if not chaos:
                print(f"  {fmt}: 파일을 찾지 못했어요 (건너뜁니다)")
                continue
            got = sets_from_chaos(chaos, exact, loose, tr, mtype)
            added = 0
            for sid, s in got.items():
                if sid not in sets:
                    s["source"] = fmt
                    sets[sid] = s
                    added += 1
            print(f"  {fmt}: {month} 통계, 새로 {added}종")
        all_sets[group] = {str(k): v for k, v in sets.items()}
    pack_save("sets", all_sets)
    print("완료! 세트 묶음별 종 수:", ", ".join(f"{g}={len(s)}" for g, s in all_sets.items()))


def step_gen():
    """세대 정보: 게임의 세대/발매 순서, 세대별 타입·상성 변화, 폼이 처음 나온 시점 -> game_data.json"""
    base = "https://raw.githubusercontent.com/PokeAPI/pokeapi/master/data/v2/csv/"
    vg = pd.read_csv(base + "version_groups.csv")
    game_gen = {r.identifier: int(r.generation_id) for r in vg.itertuples()}
    vg_order = {r.identifier: int(r.order) for r in vg.itertuples()}
    vg_order_by_id = {int(r.id): int(r.order) for r in vg.itertuples()}

    games = pack_get("games") or []
    game_order = {}
    for g in games:
        keys = [g["key"]] + [d["key"] for d in g.get("dlcs", [])]
        orders = [vg_order[k] for k in keys if k in vg_order]
        if orders:
            game_order[g["key"]] = max(orders)       # DLC 까지 포함한 가장 늦은 시점
        if g["key"] not in game_gen:
            print(f"  ! 세대를 모르는 게임: {g['key']} (9세대로 취급)")

    types = pd.read_csv(base + "types.csv").set_index("id")["identifier"].to_dict()
    tp = pd.read_csv(base + "pokemon_types_past.csv")
    past_types = {}
    for r in tp.sort_values("slot").itertuples():
        if int(r.pokemon_id) > 2000:                 # 폼(10000번대)은 제외
            continue
        past_types.setdefault(str(int(r.pokemon_id)), {}).setdefault(str(int(r.generation_id)), []).append(types[int(r.type_id)])
    ep = pd.read_csv(base + "type_efficacy_past.csv")
    past_chart = [[types[int(r.damage_type_id)], types[int(r.target_type_id)], int(r.damage_factor) / 100, int(r.generation_id)]
                  for r in ep.itertuples()]

    # 폼이 처음 나온 발매 순서 {"종 번호:폼 키": 순서}
    pf = pd.read_csv(base + "pokemon_forms.csv")
    intro_by_pokemon = {}
    for r in pf.itertuples():
        if pd.notna(r.introduced_in_version_group_id):
            intro_by_pokemon.setdefault(int(r.pokemon_id), vg_order_by_id.get(int(r.introduced_in_version_group_id)))
    form_intro = {}
    for sid, forms in (pack_get("forms") or {}).items():
        for key, info in forms.items():
            o = intro_by_pokemon.get(int(info.get("pokemon_id", 0)))
            if o:
                form_intro[f"{sid}:{key}"] = o

    # 도구를 지녀야 바뀌는 폼 {"종 번호:폼 키": 도구 한글 이름}
    sp = pd.read_csv(base + "pokemon_species.csv").set_index("identifier")["id"].to_dict()
    items_t = pd.read_csv(base + "items.csv").set_index("identifier")["id"].to_dict()
    iname = pd.read_csv(base + "item_names.csv")
    ik = iname[iname.local_language_id == 3].set_index("item_id")["name"].to_dict()
    table = [("giratina", "origin", "griseous-orb"), ("groudon", "primal", "red-orb"), ("kyogre", "primal", "blue-orb"),
             ("dialga", "origin", "adamant-crystal"), ("palkia", "origin", "lustrous-globe"),
             ("zacian", "crowned", "rusted-sword"), ("zamazenta", "crowned", "rusted-shield"),
             ("ogerpon", "wellspring-mask", "wellspring-mask"), ("ogerpon", "hearthflame-mask", "hearthflame-mask"),
             ("ogerpon", "cornerstone-mask", "cornerstone-mask"), ("necrozma", "ultra", "ultranecrozium-z--held")]
    form_items = {}
    for species_name, key, item_ident in table:
        name = ik.get(items_t.get(item_ident, -1))
        if species_name in sp and name:
            form_items[f"{sp[species_name]}:{key}"] = name
    if "ultranecrozium-z--held" in items_t and f"{sp['necrozma']}:ultra" not in form_items:
        form_items[f"{sp['necrozma']}:ultra"] = "울트라네크로Z"

    pack_save("form_items", form_items)
    pack_save("game_gen", game_gen)
    pack_save("game_order", game_order)
    pack_save("past_types", past_types)
    pack_save("past_chart", past_chart)
    pack_save("form_intro", form_intro)
    print(f"완료! 게임 {len(game_gen)}개 세대, 과거 타입 {len(past_types)}종, 상성 변화 {len(past_chart)}건, 폼 도입 시점 {len(form_intro)}개")


PLA_RAW = """
Bidoof: Obsidian Fieldlands (Aspiration Hill, Horseshoe Plains, Tidewater Dam); Crimson Mirelands (Gapejaw Bog, Ursa's Ring, Droning Meadow)
Bibarel: Obsidian Fieldlands (Tidewater Dam); Crimson Mirelands (Gapejaw Bog, Ursa's Ring, Droning Meadow)
Starly: Obsidian Fieldlands (Aspiration Hill, Horseshoe Plains, Windswept Run, Tidewater Dam); Cobalt Coastlands (Ginkgo Landing, Deadwood Haunt)
Staravia: Obsidian Fieldlands (Nature's Pantry, Tidewater Dam, Ramanas Island, Sandgem Flats)
Staraptor: Obsidian Fieldlands (Nature's Pantry)
Shinx: Obsidian Fieldlands (Aspiration Hill, Floaro Gardens, Oreburrow Tunnel)
Luxio: Obsidian Fieldlands (Floaro Gardens, Oreburrow Tunnel, Sandgem Flats)
Luxray: Obsidian Fieldlands (Sandgem Flats); Coronet Highlands (Heavenward Lookout, Sonorous Path, Sacred Plaza, Cloudcap Pass)
Wurmple: Obsidian Fieldlands (Horseshoe Plains, Floaro Gardens, The Heartwood)
Silcoon: Obsidian Fieldlands (Floaro Gardens, The Heartwood)
Beautifly: Obsidian Fieldlands (Floaro Gardens, The Heartwood, Grueling Grove); Cobalt Coastlands (Veilstone Cape)
Cascoon: Obsidian Fieldlands (Floaro Gardens, The Heartwood)
Dustox: Obsidian Fieldlands (Floaro Gardens, The Heartwood, Grueling Grove); Cobalt Coastlands (Veilstone Cape)
Ponyta: Obsidian Fieldlands (Horseshoe Plains)
Rapidash: Obsidian Fieldlands (Horseshoe Plains)
Eevee: Obsidian Fieldlands (Horseshoe Plains)
Zubat: Obsidian Fieldlands (Deertrack Path, Nature's Pantry, The Heartwood, Oreburrow Tunnel); Crimson Mirelands (Bolderoll Slope, Diamond Heath, Cloudpool Ridge)
Golbat: Obsidian Fieldlands (Oreburrow Tunnel); Crimson Mirelands (Bolderoll Slope, Diamond Heath, Cloudpool Ridge); Coronet Highlands (Heavenward Lookout, Wayward Cave); Alabaster Icelands (Snowpoint Temple)
Crobat: Coronet Highlands (Wayward Cave); Alabaster Icelands (Icebound Falls)
Drifloon: Obsidian Fieldlands (Aspiration Hill, Horseshoe Plains, Floaro Gardens, Ramanas Island)
Drifblim: Obsidian Fieldlands (Sandgem Flats, Ramanas Island); Cobalt Coastlands (Ginkgo Landing, Bathers' Lagoon, Deadwood Haunt, Tranquility Cove)
Kricketot: Obsidian Fieldlands (Deertrack Path, Nature's Pantry, Windswept Run); Crimson Mirelands (Golden Lowlands, Cloudpool Ridge)
Kricketune: Obsidian Fieldlands (Nature's Pantry); Crimson Mirelands (Golden Lowlands, Cloudpool Ridge)
Buizel: Obsidian Fieldlands (Horseshoe Plains, Windswept Run, Worn Bridge); Cobalt Coastlands (Aipom Hill, Bathers' Lagoon)
Floatzel: Obsidian Fieldlands (Worn Bridge); Cobalt Coastlands (Aipom Hill, Bathers' Lagoon)
Mothim: Obsidian Fieldlands (Grueling Grove); Cobalt Coastlands (Ginkgo Landing, Veilstone Cape, Aipom Hill, Spring Path); Coronet Highlands (Wayward Wood)
Geodude: Obsidian Fieldlands (Deertrack Heights, Worn Bridge, Oreburrow Tunnel); Crimson Mirelands (Gapejaw Bog, Scarlet Bog, Ursa's Ring, Bolderoll Slope); Cobalt Coastlands (Ginkgo Landing, Veilstone Cape, Aipom Hill, Bathers' Lagoon); Coronet Highlands (Bolderoll Ravine, Clamberclaw Cliffs, Celestica Ruins)
Graveler: Obsidian Fieldlands (Oreburrow Tunnel, Sandgem Flats); Crimson Mirelands (Gapejaw Bog, Scarlet Bog, Ursa's Ring, Bolderoll Slope); Cobalt Coastlands (Windbreak Stand, Firespit Island, Islespy Shore, Spring Path); Coronet Highlands (Heavenward Lookout, Bolderoll Ravine, Clamberclaw Cliffs, Celestica Ruins); Alabaster Icelands (Snowpoint Temple)
Golem: Coronet Highlands (Bolderoll Ravine)
Stantler: Obsidian Fieldlands (Deertrack Heights); Cobalt Coastlands (Windbreak Stand); Coronet Highlands (Wayward Wood)
Munchlax: Obsidian Fieldlands (Deertrack Heights); Alabaster Icelands (Snowfall Hot Spring)
Snorlax: Obsidian Fieldlands (Sandgem Flats); Alabaster Icelands (Snowfall Hot Spring)
Paras: Obsidian Fieldlands (Nature's Pantry); Crimson Mirelands (Golden Lowlands, Diamond Heath, Cloudpool Ridge, Cottonsedge Prairie); Cobalt Coastlands (Windbreak Stand); Coronet Highlands (Heavenward Lookout, Wayward Wood)
Parasect: Obsidian Fieldlands (Nature's Pantry); Crimson Mirelands (Golden Lowlands, Diamond Heath, Cloudpool Ridge, Cottonsedge Prairie); Cobalt Coastlands (Windbreak Stand); Coronet Highlands (Heavenward Lookout, Wayward Wood)
Pichu: Obsidian Fieldlands (Floaro Gardens, Nature's Pantry); Crimson Mirelands (Golden Lowlands)
Pikachu: Obsidian Fieldlands (Nature's Pantry); Crimson Mirelands (Golden Lowlands)
Raichu: Crimson Mirelands (Golden Lowlands)
Abra: Obsidian Fieldlands (Windswept Run, Sandgem Flats); Alabaster Icelands (Lake Acuity)
Kadabra: Obsidian Fieldlands (Sandgem Flats); Alabaster Icelands (Lake Acuity)
Alakazam: Obsidian Fieldlands (Sandgem Flats)
Chimchar: Obsidian Fieldlands (Deertrack Heights, Ramanas Island)
Monferno: Obsidian Fieldlands (Ramanas Island)
Infernape: Obsidian Fieldlands (Ramanas Island)
Buneary: Obsidian Fieldlands (The Heartwood); Alabaster Icelands (Bonechill Wastes, Snowfall Hot Spring)
Lopunny: Obsidian Fieldlands (The Heartwood); Alabaster Icelands (Bonechill Wastes, Snowfall Hot Spring)
Cherubi: Obsidian Fieldlands (The Heartwood); Crimson Mirelands (Gapejaw Bog); Coronet Highlands (Lonely Spring, Fabled Spring, Primeval Grotto)
Cherrim: Obsidian Fieldlands (The Heartwood); Crimson Mirelands (Gapejaw Bog); Coronet Highlands (Lonely Spring, Fabled Spring, Primeval Grotto)
Psyduck: Obsidian Fieldlands (The Heartwood); Crimson Mirelands (Golden Lowlands, Gapejaw Bog, Holm of Trials); Cobalt Coastlands (Bathers' Lagoon); Coronet Highlands (Wayward Wood, Lonely Spring)
Golduck: Crimson Mirelands (Golden Lowlands, Gapejaw Bog, Holm of Trials); Cobalt Coastlands (Bathers' Lagoon, Spring Path); Coronet Highlands (Wayward Wood, Lonely Spring)
Combee: Obsidian Fieldlands (The Heartwood, Grueling Grove, Ramanas Island); Crimson Mirelands (Cloudpool Ridge, Lake Valor, Cottonsedge Prairie, Droning Meadow); Cobalt Coastlands (Aipom Hill)
Vespiquen: Crimson Mirelands (Lake Valor, Cottonsedge Prairie, Droning Meadow)
Scyther: Obsidian Fieldlands (Grandtree Arena); Coronet Highlands (Primeval Grotto)
Heracross: Obsidian Fieldlands (Grueling Grove); Coronet Highlands (Wayward Wood)
Mime Jr.: Obsidian Fieldlands (Horseshoe Plains, Sandgem Flats)
Mr. Mime: Obsidian Fieldlands (Sandgem Flats)
Aipom: Obsidian Fieldlands (Ramanas Island); Cobalt Coastlands (Aipom Hill, Hideaway Bay); Alabaster Icelands (Whiteout Valley, Glacier Terrace, Snowfall Hot Spring, Heart's Crag)
Ambipom: Cobalt Coastlands (Aipom Hill, Hideaway Bay); Alabaster Icelands (Avalanche Slopes, Arena's Approach, Heart's Crag)
Magikarp: Obsidian Fieldlands (Obsidian Falls, Lake Verity); Coronet Highlands (Fabled Spring)
Gyarados: Obsidian Fieldlands (Obsidian Falls, Lake Verity); Cobalt Coastlands (Sand's Reach); Coronet Highlands (Primeval Grotto)
Shellos: Obsidian Fieldlands (Sandgem Flats, Ramanas Island); Cobalt Coastlands (Tranquility Cove, Seagrass Haven)
Gastrodon: Obsidian Fieldlands (Sandgem Flats, Ramanas Island); Cobalt Coastlands (Seagrass Haven)
Qwilfish: Obsidian Fieldlands (Ramanas Island); Cobalt Coastlands (Tranquility Cove, Lunker's Lair, Islespy Shore)
Happiny: Obsidian Fieldlands (Oreburrow Tunnel, Obsidian Falls); Cobalt Coastlands (Hideaway Bay); Alabaster Icelands (Avalanche Slopes)
Chansey: Obsidian Fieldlands (Obsidian Falls); Cobalt Coastlands (Hideaway Bay, Tombolo Walk); Alabaster Icelands (Avalanche Slopes)
Blissey: Obsidian Fieldlands (Obsidian Falls); Alabaster Icelands (Avalanche Slopes)
Budew: Crimson Mirelands (Golden Lowlands, Gapejaw Bog); Coronet Highlands (Fabled Spring)
Roselia: Crimson Mirelands (Gapejaw Bog, Cloudpool Ridge); Coronet Highlands (Fabled Spring)
Roserade: Crimson Mirelands (Cloudpool Ridge)
Carnivine: Crimson Mirelands (Golden Lowlands, Gapejaw Bog, Cloudpool Ridge, Holm of Trials); Coronet Highlands (Lonely Spring)
Petilil: Crimson Mirelands (Cottonsedge Prairie, Holm of Trials)
Tangela: Crimson Mirelands (Gapejaw Bog); Cobalt Coastlands (Crossing Slope)
Tangrowth: Crimson Mirelands (Gapejaw Bog)
Barboach: Crimson Mirelands (Gapejaw Bog, Lake Valor); Coronet Highlands (Wayward Cave)
Whiscash: Crimson Mirelands (Gapejaw Bog, Lake Valor); Coronet Highlands (Wayward Cave)
Croagunk: Crimson Mirelands (Gapejaw Bog, Scarlet Bog, Holm of Trials); Coronet Highlands (Ancient Quarry)
Toxicroak: Crimson Mirelands (Holm of Trials); Cobalt Coastlands (Spring Path); Coronet Highlands (Ancient Quarry)
Ralts: Crimson Mirelands (Gapejaw Bog, Shrouded Ruins); Alabaster Icelands (Heart's Crag, Snowpoint Temple)
Kirlia: Crimson Mirelands (Shrouded Ruins); Alabaster Icelands (Heart's Crag, Snowpoint Temple)
Gardevoir: Alabaster Icelands (Heart's Crag)
Gallade: Alabaster Icelands (Snowpoint Temple)
Yanma: Crimson Mirelands (Gapejaw Bog, Ursa's Ring, Droning Meadow); Coronet Highlands (Heavenward Lookout)
Yanmega: Crimson Mirelands (Droning Meadow); Coronet Highlands (Heavenward Lookout)
Hippopotas: Crimson Mirelands (Sludge Mound, Scarlet Bog); Coronet Highlands (Celestica Trail)
Hippowdon: Crimson Mirelands (Sludge Mound, Scarlet Bog); Coronet Highlands (Celestica Trail)
Pachirisu: Crimson Mirelands (Droning Meadow)
Stunky: Crimson Mirelands (Scarlet Bog); Coronet Highlands (Ancient Quarry)
Skuntank: Crimson Mirelands (Scarlet Bog); Coronet Highlands (Ancient Quarry)
Teddiursa: Crimson Mirelands (Ursa's Ring); Coronet Highlands (Sonorous Path)
Ursaring: Crimson Mirelands (Ursa's Ring); Coronet Highlands (Sonorous Path)
Goomy: Crimson Mirelands (Holm of Trials); Coronet Highlands (Ancient Quarry)
Sliggoo: Crimson Mirelands (Holm of Trials); Coronet Highlands (Ancient Quarry)
Goodra: Coronet Highlands (Ancient Quarry)
Onix: Crimson Mirelands (Scarlet Bog, Bolderoll Slope, Lake Valor); Coronet Highlands (Celestica Trail)
Steelix: Coronet Highlands (Celestica Trail)
Rhyhorn: Crimson Mirelands (Bolderoll Slope, Diamond Heath, Shrouded Ruins); Coronet Highlands (Celestica Trail, Sacred Plaza)
Rhydon: Coronet Highlands (Celestica Trail, Sacred Plaza)
Rhyperior: Coronet Highlands (Sacred Plaza)
Bonsly: Crimson Mirelands (Cloudpool Ridge); Coronet Highlands (Celestica Ruins)
Sudowoodo: Crimson Mirelands (Cloudpool Ridge); Coronet Highlands (Celestica Ruins)
Lickitung: Crimson Mirelands (Shrouded Ruins); Alabaster Icelands (Snowfall Hot Spring, Avalanche Slopes)
Lickilicky: Crimson Mirelands (Shrouded Ruins); Alabaster Icelands (Avalanche Slopes)
Togepi: Crimson Mirelands (Cottonsedge Prairie); Cobalt Coastlands (Bathers' Lagoon, Tranquility Cove)
Togetic: Crimson Mirelands (Bolderoll Slope, Cottonsedge Prairie); Cobalt Coastlands (Tranquility Cove)
Togekiss: Obsidian Fieldlands (Lake Verity)
Turtwig: Crimson Mirelands (Droning Meadow)
Grotle: Crimson Mirelands (Droning Meadow)
Torterra: Crimson Mirelands (Holm of Trials)
Gastly: Crimson Mirelands (Golden Lowlands, Gapejaw Bog, Scarlet Bog, Shrouded Ruins); Coronet Highlands (Bolderoll Ravine, Sacred Plaza, Celestica Ruins)
Haunter: Crimson Mirelands (Gapejaw Bog, Scarlet Bog, Shrouded Ruins, Cottonsedge Prairie); Coronet Highlands (Bolderoll Ravine, Sacred Plaza, Celestica Ruins)
Murkrow: Crimson Mirelands (Cloudpool Ridge); Cobalt Coastlands (Crossing Slope, Veilstone Cape, Hideaway Bay, Islespy Shore)
Honchkrow: Crimson Mirelands (Cloudpool Ridge); Cobalt Coastlands (Bathers' Lagoon)
Spheal: Cobalt Coastlands (Ginkgo Landing)
Sealeo: Cobalt Coastlands (Islespy Shore)
Walrein: Cobalt Coastlands (Ginkgo Landing, Islespy Shore)
Remoraid: Cobalt Coastlands (Castaway Shore, Sand's Reach, Tranquility Cove)
Octillery: Cobalt Coastlands (Castaway Shore, Islespy Shore)
Skorupi: Cobalt Coastlands (Ginkgo Landing, Castaway Shore)
Drapion: Cobalt Coastlands (Ginkgo Landing)
Growlithe: Cobalt Coastlands (Windbreak Stand, Veilstone Cape)
Glameow: Cobalt Coastlands (Crossing Slope, Veilstone Cape); Alabaster Icelands (Glacier Terrace)
Purugly: Cobalt Coastlands (Crossing Slope, Veilstone Cape); Alabaster Icelands (Glacier Terrace)
Machop: Obsidian Fieldlands (Oreburrow Tunnel, Obsidian Falls); Cobalt Coastlands (Castaway Shore); Coronet Highlands (Bolderoll Ravine, Cloudcap Pass); Alabaster Icelands (Icebound Falls, Arena's Approach, Snowfall Hot Spring)
Machoke: Obsidian Fieldlands (Obsidian Falls); Cobalt Coastlands (Castaway Shore); Coronet Highlands (Bolderoll Ravine, Cloudcap Pass); Alabaster Icelands (Icebound Falls, Arena's Approach, Snowfall Hot Spring)
Machamp: Alabaster Icelands (Arena's Approach)
Chatot: Cobalt Coastlands (Deadwood Haunt)
Duskull: Cobalt Coastlands (Deadwood Haunt); Alabaster Icelands (Avalanche Slopes, Arena's Approach)
Dusclops: Cobalt Coastlands (Deadwood Haunt); Alabaster Icelands (Avalanche Slopes, Arena's Approach)
Dusknoir: Cobalt Coastlands (Deadwood Haunt)
Piplup: Cobalt Coastlands (Spring Path)
Prinplup: Cobalt Coastlands (Spring Path)
Empoleon: Cobalt Coastlands (Islespy Shore)
Mantyke: Cobalt Coastlands (Ginkgo Landing, Tranquility Cove)
Mantine: Cobalt Coastlands (Tranquility Cove)
Basculin: Cobalt Coastlands (Tranquility Cove, Islespy Shore); Coronet Highlands (Fabled Spring); Alabaster Icelands (Lake Acuity, Heart's Crag)
Vulpix: Cobalt Coastlands (Veilstone Cape)
Ninetales: Cobalt Coastlands (Firespit Island)
Tentacool: Cobalt Coastlands (Lunker's Lair, Seagrass Haven, Islespy Shore)
Tentacruel: Cobalt Coastlands (Lunker's Lair, Seagrass Haven, Islespy Shore)
Finneon: Cobalt Coastlands (Seagrass Haven)
Lumineon: Cobalt Coastlands (Seagrass Haven)
Magby: Cobalt Coastlands (Firespit Island)
Magmar: Cobalt Coastlands (Firespit Island)
Magnezone: Coronet Highlands (Celestica Trail, Fabled Spring, Clamberclaw Cliffs)
Bronzor: Alabaster Icelands (Lake Acuity); Coronet Highlands (Ancient Quarry, Clamberclaw Cliffs, Stonetooth Rows, Celestica Ruins)
Bronzong: Alabaster Icelands (Lake Acuity); Coronet Highlands (Ancient Quarry, Clamberclaw Cliffs, Stonetooth Rows, Celestica Ruins)
Elekid: Coronet Highlands (Cloudcap Pass); Alabaster Icelands (Arena's Approach, Icebound Falls)
Electabuzz: Coronet Highlands (Cloudcap Pass); Alabaster Icelands (Arena's Approach, Icebound Falls)
Electivire: Coronet Highlands (Cloudcap Pass)
Gligar: Coronet Highlands (Primeval Grotto)
Gliscor: Coronet Highlands (Primeval Grotto)
Gible: Coronet Highlands (Wayward Cave, Clamberclaw Cliffs)
Gabite: Alabaster Icelands (Avalanche Slopes); Coronet Highlands (Clamberclaw Cliffs)
Garchomp: Alabaster Icelands (Avalanche Slopes)
Nosepass: Coronet Highlands (Celestica Ruins, Primeval Grotto)
Probopass: Coronet Highlands (Primeval Grotto)
Voltorb: Coronet Highlands (Sacred Plaza)
Rotom: Coronet Highlands (Stonetooth Rows, Sacred Plaza)
Chingling: Coronet Highlands (Sacred Plaza); Alabaster Icelands (Lake Acuity)
Chimecho: Coronet Highlands (Celestica Trail); Alabaster Icelands (Lake Acuity)
Misdreavus: Coronet Highlands (Stonetooth Rows, Sacred Plaza, Celestica Ruins)
Mismagius: Coronet Highlands (Stonetooth Rows)
Cleffa: Coronet Highlands (Fabled Spring)
Clefairy: Coronet Highlands (Fabled Spring)
Clefable: Coronet Highlands (Fabled Spring)
Sneasel: Coronet Highlands (Celestica Trail, Primeval Grotto)
Snorunt: Alabaster Icelands (Whiteout Valley, Bonechill Wastes, Avalugg's Legacy, Avalanche Slopes)
Glalie: Alabaster Icelands (Bonechill Wastes, Avalugg's Legacy, Avalanche Slopes)
Froslass: Alabaster Icelands (Bonechill Wastes, Avalugg's Legacy, Avalanche Slopes)
Swinub: Alabaster Icelands (Bonechill Wastes, Avalugg's Legacy, Avalanche Slopes)
Piloswine: Alabaster Icelands (Bonechill Wastes, Avalugg's Legacy, Avalanche Slopes)
Bergmite: Alabaster Icelands (Avalugg's Legacy, Arena's Approach)
Snover: Alabaster Icelands (Avalugg's Legacy, Glacier Terrace)
Abomasnow: Alabaster Icelands (Avalugg's Legacy, Glacier Terrace)
Zorua: Alabaster Icelands (Bonechill Wastes)
Rufflet: Alabaster Icelands (Snowpoint Temple)
Riolu: Alabaster Icelands (Icebound Falls)
Lucario: Alabaster Icelands (Icebound Falls)
"""

PLA_AREA_KO = {"Obsidian Fieldlands": "흑요의 들판", "Crimson Mirelands": "진홍의 늪",
               "Cobalt Coastlands": "감청의 해안", "Coronet Highlands": "천관산",
               "Alabaster Icelands": "순백의 설원"}

# 장소 목록에 없는 입수 방법 (시공의 뒤틀림, 퀘스트 등)
PLA_NOTES = {
    "Rowlet": ["시작할 때 고르는 포켓몬 / 시공의 뒤틀림 (천관산)"], "Dartrix": ["시공의 뒤틀림 (천관산)"], "Decidueye": ["시공의 뒤틀림 (천관산)"],
    "Cyndaquil": ["시작할 때 고르는 포켓몬 / 시공의 뒤틀림 (진홍의 늪)"], "Quilava": ["시공의 뒤틀림 (진홍의 늪)"], "Typhlosion": ["시공의 뒤틀림 (진홍의 늪)"],
    "Oshawott": ["시작할 때 고르는 포켓몬 / 시공의 뒤틀림 (순백의 설원)"], "Dewott": ["시공의 뒤틀림 (순백의 설원)"], "Samurott": ["시공의 뒤틀림 (순백의 설원)"],
    "Eevee": ["시공의 뒤틀림 (어디서든)"],
    "Vaporeon": ["시공의 뒤틀림"], "Jolteon": ["시공의 뒤틀림 (천관산)"], "Flareon": ["시공의 뒤틀림 (감청의 해안, 진홍의 늪)"],
    "Espeon": ["시공의 뒤틀림 (순백의 설원)"], "Umbreon": ["시공의 뒤틀림 (진홍의 늪)"], "Leafeon": ["시공의 뒤틀림"],
    "Glaceon": ["시공의 뒤틀림 (순백의 설원)"], "Sylveon": ["시공의 뒤틀림 (흑요의 들판, 천관산)"],
    "Scizor": ["시공의 뒤틀림 (순백의 설원)"], "Gengar": ["시공의 뒤틀림 (천관산)"],
    "Magmortar": ["시공의 뒤틀림 (천관산)"], "Magnemite": ["시공의 뒤틀림 (감청의 해안)"], "Magneton": ["시공의 뒤틀림 (감청의 해안)"],
    "Porygon": ["시공의 뒤틀림 (진홍의 늪)"], "Porygon2": ["시공의 뒤틀림 (진홍의 늪)"], "Porygon-Z": ["시공의 뒤틀림 (진홍의 늪)"],
    "Rhydon": ["시공의 뒤틀림 (감청의 해안)"], "Rhyperior": ["시공의 뒤틀림 (감청의 해안)"],
    "Sneasel": ["시공의 뒤틀림 (흑요의 들판)"], "Weavile": ["시공의 뒤틀림 (흑요의 들판)"],
    "Cranidos": ["시공의 뒤틀림 (천관산 일대, 드물게)"], "Shieldon": ["시공의 뒤틀림 (천관산 일대, 드물게)"], "Bastiodon": ["시공의 뒤틀림 (천관산 일대, 드물게)"],
    "Burmy": ["나무를 흔들어 출현 (거의 모든 지역)"], "Wormadam": ["나무를 흔들어 출현 (거의 모든 지역)"],
    "Spiritomb": ["도깨비불 퀘스트로 입수"], "Unown": ["안농 도감 (글자 수집)"],
    "Uxie": ["퀘스트로 입수 (순백의 설원 호수)"], "Mesprit": ["퀘스트로 입수 (흑요의 들판 호수)"], "Azelf": ["퀘스트로 입수 (진홍의 늪 호수)"],
    "Heatran": ["퀘스트로 입수 (감청의 해안 화산)"], "Regigigas": ["히드런, 크레세리아를 잡은 뒤 눈 신전 (순백의 설원)"],
    "Cresselia": ["퀘스트로 입수 (천관산)"], "Tornadus": ["퀘스트로 입수 (순백의 설원, 눈보라 때)"],
    "Thundurus": ["퀘스트로 입수 (감청의 해안, 폭우 때)"], "Landorus": ["퀘스트로 입수 (흑요의 들판)"], "Enamorus": ["퀘스트로 입수 (진홍의 늪)"],
    "Dialga": ["스토리 막바지에 포획"], "Palkia": ["스토리 막바지에 포획"], "Giratina": ["스토리 후반, 볼로를 쓰러뜨린 뒤"],
    "Arceus": ["도감의 모든 포켓몬을 잡은 뒤 시나노 신전 (조건 충족 시)"],
    "Manaphy": ["퀘스트 66번 '바다의 전설'"], "Phione": ["마나피와 같은 퀘스트"],
    "Shaymin": ["엔딩을 본 뒤 퀘스트 92번"], "Darkrai": ["엔딩을 본 뒤 퀘스트 93번"],
}


def step_pla():
    """레전드 아르세우스 출현 장소 -> encounters(game_data.json)와 manual.json
    (PokéAPI에 이 게임의 출현 정보가 없어서 직접 정리한 데이터를 넣는다. 밤/낮, 우두머리 개체 같은 조건은 빠져 있다)"""
    df = pd.read_csv("data/pokemon.csv", encoding="utf-8-sig")
    exact = {_norm_name(n): int(i) for i, n in zip(df.id, df.name_en)}
    loose = dict(exact)
    for i, n in zip(df.id, df.name_en):
        parts = n.split("-")
        for k in range(len(parts) - 1, 0, -1):
            loose.setdefault(_norm_name("-".join(parts[:k])), int(i))
    ko = {int(i): n for i, n in zip(df.id, df.name_ko)}
    forms = pack_get("forms") or {}

    def sid_of(name):
        return exact.get(_norm_name(name)) or loose.get(_norm_name(name))

    enc = pack_get("encounters") or {}
    manual = manual_load()
    acquire = manual["acquire"].setdefault("legends-arceus", {})
    ver = "legends-arceus"
    n_enc, missing = 0, []

    for line in PLA_RAW.strip().splitlines():
        name, _, rest = line.partition(": ")
        sid = sid_of(name)
        if sid is None:
            missing.append(name)
            continue
        entries = []
        for chunk in rest.split("; "):
            area, _, spots = chunk.partition(" (")
            entries.append({"loc": area.strip(), "method": "wild", "chance": 0,
                            "spots": [s.strip() for s in spots.rstrip(")").split(", ") if s.strip()]})
        keys = [str(sid)] + ([f"{sid}:hisui"] if "hisui" in forms.get(str(sid), {}) else [])
        for key in keys:
            enc.setdefault(key, {})[ver] = entries
        n_enc += 1

    n_notes = 0
    for name, notes in PLA_NOTES.items():
        sid = sid_of(name)
        if sid is None:
            missing.append(name)
            continue
        cur = acquire.setdefault(ko[sid], [])
        for note in notes:
            if note not in cur:
                cur.append(note)
                n_notes += 1

    pack_save("encounters", enc)
    exact_ko = manual["place_ko"].setdefault("exact", {})
    for en_name, ko_name_ in PLA_AREA_KO.items():
        exact_ko.setdefault(en_name, ko_name_)      # 이미 직접 고친 이름이 있으면 그대로 둔다
    write_json(MANUAL_FILE, manual, indent=1)
    print(f"레전드 아르세우스: 출현 장소 {n_enc}종, 추가 안내 {n_notes}건 저장")
    if missing:
        print("  이름을 못 찾은 항목:", ", ".join(missing))
    print("  지역 이름은 data/manual.json 의 place_ko > exact 에서 고칠 수 있어요. 세부 장소 번역은 'python build_data.py places' 로 채워요.")


ZONES_ZA = {   # {이름: [(와일드 존 번호, 시간대, 알파 여부), ...]}  일반 출현은 2개 이상 사이트에서 대조한 값
    "가보리": [(14, "", False)],
    "개구마르": [(16, "", False)],
    "갱도라": [(14, "", False)],
    "갸라도스": [(11, "", False)],
    "거북손데스": [(16, "night", False)],
    "거북손손": [(2, "", False), (6, "", False), (6, "", True)],
    "고고트": [(12, "", False)],
    "고오스": [(4, "", False), (4, "", True)],
    "고우스트": [(15, "night", False)],
    "구구": [(1, "", False), (5, "", False), (1, "", True)],
    "근육몬": [(12, "", False)],
    "깜까미": [(9, "", False)],
    "깜눈크": [(8, "", False)],
    "꼬몽울": [(2, "", False)],
    "꽁어름": [(12, "", False)],
    "나목령": [(13, "night", False)],
    "냐스퍼": [(3, "", False), (9, "", False)],
    "냐오닉스": [(9, "", True)],
    "눈꼬마": [(12, "", False)],
    "눈설왕": [(12, "", True)],
    "눈쓰개": [(12, "", False)],
    "다부니": [(7, "", False), (19, "", False)],
    "다크펫": [(15, "", True)],
    "단칼빙": [(4, "night", False)],
    "대로트": [(13, "", True)],
    "대여르": [(16, "", False)],
    "델빌": [(6, "", False), (6, "", True)],
    "도치마론": [(17, "", False)],
    "독침붕": [(15, "", False), (15, "", True)],
    "두더류": [(8, "", False), (14, "", False)],
    "둔타": [(8, "", False)],
    "딜리버드": [(12, "", False)],
    "딥상어동": [(8, "", False)],
    "딱충이": [(2, "", False), (7, "", False)],
    "램프라": [(17, "night", False)],
    "레오꼬": [(3, "", False), (3, "", True)],
    "로젤리아": [(7, "", False)],
    "롱스톤": [(14, "", False)],
    "마디네": [(5, "", False)],
    "메더": [(11, "", False)],
    "메리프": [(1, "", False), (1, "", True)],
    "메이클": [(3, "", False)],
    "멜리시": [(9, "", False)],
    "모다피": [(5, "", False), (10, "", False), (5, "", True)],
    "목도리키텔": [(14, "day", False)],
    "몰드류": [(14, "", False), (14, "", True)],
    "무장조": [(17, "", False)],
    "바닐프티": [(7, "", False), (12, "", False)],
    "별가사리": [(2, "night", False), (10, "", False), (2, "", True)],
    "보르그": [(10, "", False), (10, "", True)],
    "보르쥐": [(2, "", False), (4, "", False), (2, "", True)],
    "보만다": [(18, "", True)],
    "보송송": [(6, "", False), (16, "", False)],
    "분떠도리": [(4, "", False)],
    "분이벌레": [(1, "", False)],
    "불화살빈": [(9, "", False), (7, "", True)],
    "블로스터": [(11, "", True)],
    "비비용": [(13, "day", False)],
    "뿔충이": [(1, "", False)],
    "쁘사이저": [(13, "", False)],
    "삐": [(19, "night", False)],
    "삐삐": [(19, "night", False)],
    "샤크니아": [(10, "", True)],
    "샤프니아": [(10, "", False)],
    "스라크": [(13, "night", False)],
    "썬더라이": [(5, "", False)],
    "썬더볼트": [(9, "", True)],
    "아공이": [(18, "", False)],
    "아보": [(4, "", False)],
    "아보크": [(10, "", False), (10, "", True)],
    "아쿠스타": [(16, "night", False)],
    "악비르": [(8, "", False), (8, "", True)],
    "알통몬": [(8, "", False), (12, "", False)],
    "애버라스": [(15, "", False)],
    "야도란": [(11, "", True)],
    "야돈": [(10, "", False), (11, "", False)],
    "어둠대신": [(7, "night", False), (15, "night", False)],
    "에몽가": [(14, "", False)],
    "오케이징": [(11, "", False)],
    "완철포": [(11, "", False)],
    "요가랑": [(6, "day", False)],
    "요가램": [(16, "day", False)],
    "우츠동": [(13, "day", False), (13, "", True)],
    "윤겔라": [(9, "", False)],
    "음뱃": [(18, "night", False)],
    "음번": [(18, "night", False)],
    "이브이": [(19, "", False)],
    "이어롤": [(6, "", False)],
    "이어롭": [(18, "", True)],
    "입치트": [(9, "", False), (17, "", True)],
    "잉어킹": [(2, "", False), (6, "", False), (2, "", True), (6, "", True)],
    "저리어": [(10, "", False)],
    "전룡": [(16, "", True)],
    "캐이시": [(5, "", False)],
    "캥카": [(19, "", False)],
    "크레베이스": [(12, "", True)],
    "클레피": [(17, "day", False)],
    "트리미앙": [(11, "", False), (19, "", False)],
    "파르빗": [(1, "", False), (5, "", False)],
    "파르토": [(17, "", False)],
    "파비코": [(6, "", False), (18, "day", False)],
    "파비코리": [(18, "day", False)],
    "판짱": [(3, "", False)],
    "펌킨인": [(15, "", True)],
    "페이검": [(4, "", False), (4, "", True)],
    "펜드라": [(15, "day", False)],
    "폭타": [(8, "", True)],
    "푸호꼬": [(18, "", False)],
    "플라베베": [(3, "", False)],
    "플라엣테": [(7, "", False)],
    "플라제스": [(16, "", False)],
    "피죤": [(5, "", False)],
    "피츄": [(1, "", False), (1, "", True)],
    "피카츄": [(3, "", False)],
    "할비롱": [(19, "", False)],
    "헤라크로스": [(13, "", False)],
    "헬가": [(6, "", True)],
    "호바귀": [(15, "", False)],
    "화살꼬빈": [(1, "", False)],
    "화염레오": [(17, "", False), (17, "", True)],
    "휠구": [(15, "day", False), (5, "", True)],
    "히포포타스": [(7, "day", False)],
}


def step_zone20():
    """레전드 Z-A 와일드 존 1~20 출현 포켓몬을 data/manual.json 에 추가 (중복 추가 안 함)"""
    wild_t, alpha_t = "와일드 존 No.20", "와일드 존 No.20(알파 개체)"
    wild = ["가디안", "루카리오", "로즈레이드", "칼라마네로", "드래캄", "이상해씨",
            "파이리", "꼬부기", "치코리타", "뚜꾸리", "리아코", "보스로라", "더스트나",
            "곤율거니", "하마돈"]
    alpha = ["앱솔", "보스로라", "후딘", "거북손데스", "할비롱", "대여르", "플라제스",
             "트리미앙", "엘레이드", "가디안", "팬텀", "미끄래곤", "펌킨인", "루차불",
             "하마돈", "루카리오", "요가램", "깜까미", "펜드라", "곤율거니", "아쿠스타",
             "파이어로", "마기라스"]
    data = manual_load()
    za = data["acquire"].setdefault("legends-za", {})

    def add(name, text):
        items = za.setdefault(name, [])
        flat = [i if isinstance(i, str) else i.get("text", "") for i in items]
        is_alpha = "알파" in text
        if any("와일드 존 No.20" in t and ("알파" in t) == is_alpha for t in flat):
            return 0
        items.append(text)
        return 1

    n = sum(add(x, wild_t) for x in wild) + sum(add(x, alpha_t) for x in alpha)

    # 와일드 존 1~19: 이미 같은 구역(같은 일반/알파 구분)이 적혀 있으면 건너뛴다
    def has_zone(items, zone, is_alpha):
        for i in items:
            t = i if isinstance(i, str) else i.get("text", "")
            if re.search(rf"No\.{zone}(?!\d)", t) and ("알파" in t) == is_alpha:
                return True
        return False

    m = 0
    for name, entries in ZONES_ZA.items():
        items = za.setdefault(name, [])
        for zone, cond, is_alpha in entries:
            if has_zone(items, zone, is_alpha):
                continue
            when = {"day": "낮에 ", "night": "밤에 "}.get(cond, "")
            items.append(f"{when}와일드 존 No.{zone}" + ("(알파 개체)" if is_alpha else ""))
            m += 1
    write_json(MANUAL_FILE, data, indent=1)
    print(f"와일드 존 20: {n}개, 와일드 존 1~19: {m}개 항목을 추가했어요.")


def step_extra():
    """PokéAPI에 출현 정보가 없는 이벤트 전용 전설/환상 포켓몬과 플라티나 기라티나를 data/manual.json 에 추가 (중복 추가 안 함)"""
    EVENT = "이벤트 배포로만 입수 (게임 안에서는 잡을 수 없어요)"
    table = {
        "red-blue": {"뮤": EVENT}, "yellow": {"뮤": EVENT},
        "firered-leafgreen": {"뮤": EVENT}, "heartgold-soulsilver": {"뮤": EVENT, "세레비": EVENT},
        "gold-silver": {"세레비": EVENT}, "crystal": {"세레비": EVENT},
        "ruby-sapphire": {"테오키스": EVENT},
        "emerald": {"지라치": EVENT}, "omega-ruby-alpha-sapphire": {"지라치": EVENT},
        "black-white": {"케르디오": EVENT, "메로엣타": EVENT, "게노세크트": EVENT},
        "black-2-white-2": {"비크티니": EVENT, "케르디오": EVENT, "메로엣타": EVENT, "게노세크트": EVENT},
        "x-y": {"디안시": EVENT, "후파": EVENT, "볼케니온": EVENT},
        "sun-moon": {"마기아나": EVENT, "마샤도": EVENT},
        "ultra-sun-ultra-moon": {"마샤도": EVENT, "제라오라": EVENT},
        "lets-go-pikachu-lets-go-eevee": {
            "뮤": "포켓몬 GO에서 연동해 받기", "멜탄": "포켓몬 GO에서 연동해 받기 (미스터리 박스)",
            "멜메탈": "멜탄을 진화시켜서 입수"},
        "platinum": {"기라티나": "깨어진 세계 (고정 출현, Lv.47) - 쓰러뜨리거나 놓치면 돌아가지 않는 동굴에 다시 나와요"},
    }
    data = manual_load()
    n = 0
    for game, mons in table.items():
        g = data["acquire"].setdefault(game, {})
        for name, text in mons.items():
            items = g.setdefault(name, [])
            flat = [i if isinstance(i, str) else i.get("text", "") for i in items]
            if text not in flat:
                items.insert(0, text)
                n += 1
    write_json(MANUAL_FILE, data, indent=1)
    print(f"이벤트 전용/고정 출현 입수 정보 {n}개를 추가했어요.")


STEPS = {"merge": step_merge, "data": step_data, "forms": step_forms, "acquire": step_acquire,
         "popularity": step_popularity, "gen": step_gen, "pla": step_pla, "sets": step_sets, "zone20": step_zone20, "extra": step_extra, "places": step_places}

if __name__ == "__main__":
    wanted = sys.argv[1:] or [s for s in STEPS if s != "merge"]
    bad = [w for w in wanted if w not in STEPS]
    if bad:
        sys.exit(f"알 수 없는 단계: {', '.join(bad)}  (가능: {', '.join(STEPS)})")
    for w in wanted:
        print(f"\n===== {w} =====")
        STEPS[w]()
