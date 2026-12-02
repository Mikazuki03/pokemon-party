import json
import re
from urllib.parse import quote

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.preprocessing import StandardScaler


TYPES = ["normal", "fire", "water", "electric", "grass", "ice",
         "fighting", "poison", "ground", "flying", "psychic", "bug",
         "rock", "ghost", "dragon", "dark", "steel", "fairy"]
TYPE_KO = {"normal": "노말", "fire": "불꽃", "water": "물", "electric": "전기",
           "grass": "풀", "ice": "얼음", "fighting": "격투", "poison": "독",
           "ground": "땅", "flying": "비행", "psychic": "에스퍼", "bug": "벌레",
           "rock": "바위", "ghost": "고스트", "dragon": "드래곤", "dark": "악",
           "steel": "강철", "fairy": "페어리"}
STATS = ["hp", "attack", "defense", "sp_attack", "sp_defense", "speed"]
ROLE_LABEL = {"hp": "체력형", "attack": "물리 공격형", "defense": "물리 방어형",
              "sp_attack": "특수 공격형", "sp_defense": "특수 방어형", "speed": "스피드형"}
METHOD_KO = {"wild": "야생", "walk": "풀숲/지면", "surf": "파도타기", "old-rod": "낚시(낡은 낚싯대)",
             "good-rod": "낚시(좋은 낚싯대)", "super-rod": "낚시(대단한 낚싯대)",
             "rock-smash": "바위깨기", "headbutt": "박치기", "gift": "선물",
             "only-one": "고정 조우", "cave": "동굴", "dark-grass": "짙은 풀숲",
             "static": "고정 조우", "wanderer": "돌아다니는 개체",
             "overworld": "필드 출현", "max-raid": "맥스레이드배틀",
             "dynamax-adventure": "다이맥스 어드벤처", "sos-encounter": "SOS 배틀",
             "gift-egg": "알 선물", "npc-trade": "게임 내 교환",
             "squirt-bottle": "물뿌리개", "wailmer-pail": "고래왕자 물뿌리개",
             "seaweed": "해초", "roaming-grass": "돌아다니는 개체(풀숲)",
             "roaming-water": "돌아다니는 개체(물)"}

# 이름이 번역되지 않은 게임 보정
GAME_NAME_FIX = {"champions": "포켓몬 챔피언스"}

# 추천 후보 기준
MIN_BST = 400  # 이보다 종족값이 낮은 포켓몬은 후보에서 제외 (직접 입력한 건 예외)
# PokéAPI 도감에 빠져 있는 등장 정보를 직접 보충 {게임 키: {DLC 키: [종 번호]}}
EXTRA_SPECIES = {
    "sword-shield": {"the-crown-tundra": [646]},      # 큐레무: 왕관설원
    "scarlet-violet": {"the-indigo-disk": [646]},     # 큐레무: 인디고 디스크
}
# 왕관설원 다이맥스 어드벤처 등으로 잡을 수 있는 전설 / 환상 (PokéAPI 도감에는 빠져 있음)
EXTRA_SPECIES["sword-shield"]["the-crown-tundra"] = [
    150, 243, 244, 245, 249, 250, 380, 381, 382, 383, 384, 480, 481, 482, 483, 484, 485, 487, 488,
    641, 642, 643, 644, 645, 646, 716, 717, 718, 785, 786, 787, 788, 791, 792,
    793, 794, 795, 796, 797, 798, 799, 800, 805, 806]
# 특정 게임에서만 쓸 수 있는 폼 {"종 번호:폼 키": [게임 키]} (블랙/화이트 큐레무는 BW2부터)
FORM_ONLY = {
    "646:black": ["black-2-white-2", "sword-shield", "scarlet-violet"],
    "646:white": ["black-2-white-2", "sword-shield", "scarlet-violet"],
    # 도구로 바뀌는 폼
    "483:origin": ["legends-arceus"],            # 디아루가 오리진: 아다만트크리스탈 (아르세우스)
    "484:origin": ["legends-arceus"],            # 펄기아 오리진: 백옥구슬 (아르세우스)
    "487:origin": ["platinum", "heartgold-soulsilver", "brilliant-diamond-shining-pearl", "legends-arceus"],  # 기라티나 오리진: 백금구슬/코어
    "382:primal": ["omega-ruby-alpha-sapphire", "legends-za"],   # 원시가이오가: 쪽빛구슬
    "383:primal": ["omega-ruby-alpha-sapphire", "legends-za"],   # 원시그란돈: 주홍구슬
    "888:crowned": ["sword-shield"], "889:crowned": ["sword-shield"],   # 작란/작방의 왕: 녹슨검/방패
    "800:ultra": ["ultra-sun-ultra-moon"],                       # 울트라네크로즈마: 울트라네크로Z
    "898:ice": ["sword-shield"], "898:shadow": ["sword-shield"], # 백마/흑마 버드렉스 (왕관설원)
}
LEGEND_BONUS = 4.0  # "전설 포함"을 켰을 때 전설/환상 포켓몬에 주는 가산점

# ---------- 장소 이름 번역 (예전 places.py) ----------
def _load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError as e:
        print(f"[경고] {path} 형식이 잘못됐어요: {e}")
        return {}


_PACK = _load("data/game_data.json")   # 자동으로 받은 데이터 모음
_MAN = _load("data/manual.json")       # 직접 고치는 데이터 (입수정보, 장소 이름표)


def _get(src, key, legacy):
    """합친 파일에 key 가 있으면 그것을, 없으면 예전 개별 파일을 읽는다."""
    return src[key] if key in src else _load(legacy)


_manual = _get(_MAN, "place_ko", "data/place_ko.json")        # 직접 고치는 이름표 (가장 우선)
_auto = _get(_PACK, "place_auto", "data/place_auto.json")     # build_data.py places 가 만든 기계 번역

EXACT = {k.lower(): v for k, v in _manual.get("exact", {}).items()}
WORDS = {k.lower(): v for k, v in _manual.get("words", {}).items()}
AUTO = {k.lower(): v for k, v in _auto.items()}
STOP = {"of", "the", "and"}


def has_english(text):
    return bool(re.search(r"[A-Za-z]", text))


def by_rules(name):
    """직접 적은 이름표와 단어 사전만으로 번역한다. 모르는 단어가 하나라도 있으면 None."""
    key = name.lower().strip()
    if key in EXACT:
        return EXACT[key]
    out = []
    for tok in name.split():
        if not has_english(tok):
            out.append(tok)
            continue
        low = tok.lower().strip(",.()")
        if low in STOP:
            continue
        if low in WORDS:
            out.append(WORDS[low])
            continue
        return None
    return " ".join(out) if out else None


def ko_place(name):
    """장소 이름을 한국어로. 번역할 수 없으면 원래 이름을 그대로 돌려준다."""
    key = name.lower().strip()
    if key in EXACT:
        return EXACT[key]
    if not has_english(name):
        return AUTO.get(key, name)      # 직역된 이름도 공식 이름이 있으면 그것으로 바꾼다
    ko = by_rules(name)
    if ko:
        return ko
    return AUTO.get(name.lower().strip(), name)


def needs_translation(name):
    """아직 한국어로 바뀌지 않는 이름인가"""
    return (has_english(name) and by_rules(name) is None
            and name.lower().strip() not in AUTO)


# 나무위키에서 이름만으로는 다른 문서가 열리는 포켓몬 (문서 제목을 따로 지정)
NAMU_TITLE_FIX = {
    "픽시": "픽시(포켓몬스터)",
    "팬텀": "팬텀(포켓몬스터)",
    "폴리곤": "폴리곤(포켓몬스터)",
    "푸린": "푸린(포켓몬스터)",
    "헬가": "헬가(포켓몬스터)",
    "썬더볼트": "썬더볼트(포켓몬스터)",
    "부스터": "부스터(포켓몬스터)",
}

# ---------- 지방 폼 / 메가진화 규칙 ----------
REGION_KO = {"alola": "알로라", "galar": "가라르", "hisui": "히스이", "paldea": "팔데아"}
# (게임 키에 들어있는 글자, 그 게임에서 쓰는 지방 폼들)
REGION_RULES = [
    ("sun-moon", ["alola"]),
    ("ultra-sun", ["alola"]),
    ("lets-go", ["alola"]),
    ("sword-shield", ["galar"]),
    ("legends-arceus", ["hisui"]),
    ("scarlet-violet", ["paldea", "hisui"]),
]
# 메가진화를 쓸 수 있는 게임 (게임 키에 들어있는 글자)
MEGA_PARTS = ["x-y", "omega-ruby", "sun-moon", "ultra-sun", "lets-go", "legends-z"]
FORM_COLS = ["type1", "type2", "hp", "attack", "defense",
             "sp_attack", "sp_defense", "speed", "total"]

# ---------- 인기도 규칙 ----------
# (게임 키에 들어있는 글자, 사용할 Smogon 통계 형식 - 앞에서부터 있는 것을 사용)
# 위에서부터 먼저 맞는 규칙을 쓰므로 순서가 중요하다 (firered 는 red 보다 앞)
POP_FORMATS = [
    ("champions", []),          # 챔피언스는 별도 대전 환경이라 스마곤 통계를 쓰지 않는다
    ("legends-z", ["gen9legendszaou", "gen9ou"]),
    ("scarlet-violet", ["gen9ou"]),
    ("sword-shield", ["gen8ou"]),
    ("brilliant-diamond", ["gen8ou"]),
    ("legends-arceus", ["gen8ou"]),
    ("sun-moon", ["gen7ou"]),
    ("ultra-sun", ["gen7ou"]),
    ("lets-go", ["gen7ou"]),
    ("x-y", ["gen6ou"]),
    ("omega-ruby", ["gen6ou"]),
    ("black-2", ["gen5ou"]),
    ("black-white", ["gen5ou"]),
    ("diamond-pearl", ["gen4ou"]),
    ("platinum", ["gen4ou"]),
    ("heartgold", ["gen4ou"]),
    ("ruby-sapphire", ["gen3ou"]),
    ("emerald", ["gen3ou"]),
    ("firered", ["gen3ou"]),
    ("gold-silver", ["gen2ou"]),
    ("crystal", ["gen2ou"]),
    ("yellow", ["gen1ou"]),
    ("red", ["gen1ou"]),
    ("blue", ["gen1ou"]),
]

# ---------- 데이터 로드 ----------
df = pd.read_csv("data/pokemon.csv", encoding="utf-8-sig")
df = df.fillna({"type2": "", "image": ""})
df["name_base"] = df["name_ko"]

CHART = _get(_PACK, "type_chart", "data/type_chart.json")
GAMES = _get(_PACK, "games", "data/games.json")
ENC = _get(_PACK, "encounters", "data/encounters.json")
EVO = _get(_PACK, "evolution", "data/evolution.json")
FORMS = _get(_PACK, "forms", "data/forms.json")

# 폼 이름 정리: PokéAPI 에는 영어 이름이 그대로 남은 폼과, 'curly-mega' 처럼 순서가 다른 메가진화가 있다
FORM_SUFFIX_KO = {
    "curly": "젖힌 모습", "droopy": "늘어진 모습", "stretchy": "뻗은 모습",
    "male": "수컷", "female": "암컷", "original": "오리지널 컬러",
    "pirouette": "스텝폼", "eternal": "영원의 꽃",
    "small": "작은 사이즈", "large": "큰 사이즈", "super": "특대 사이즈",
    "rapid-strike": "연격의 태세", "10-power-construct": "10% 폼 (파워 컨스트럭트)",
    "wellspring-mask": "우물의 가면", "hearthflame-mask": "화덕의 가면",
    "cornerstone-mask": "주춧돌의 가면",
    "paldea-combat-breed": "팔데아 컴뱃종", "paldea-blaze-breed": "팔데아 블레이즈종",
    "paldea-aqua-breed": "팔데아 워터종",
}


def normalize_forms(forms):
    out = {}
    for pid, fs in forms.items():
        new = {}
        for key, f in fs.items():
            f = dict(f)
            base, _, tail = f.get("label", "").partition(" (")
            if key.endswith("-mega") and not key.startswith("mega"):
                part = key[:-len("-mega")]                      # curly-mega -> mega-curly
                key = "mega-" + part
                f["kind"] = "mega"
                f["label"] = f"메가{base} ({FORM_SUFFIX_KO.get(part, part)})"
            elif key in FORM_SUFFIX_KO and tail and re.search(r"[A-Za-z]", tail):
                f["label"] = f"{base} ({FORM_SUFFIX_KO[key]})"
            new[key] = f
        out[pid] = new
    return out


FORMS = normalize_forms(FORMS)
# 직접 적어 넣은 입수 정보 (PokéAPI에 없는 정보를 보완)
MANUAL = _get(_MAN, "acquire", "data/manual_acquire.json")
# 대전 사용률 (없으면 인기도 기능만 꺼진다)
POP_RAW = _get(_PACK, "popularity", "data/popularity.json")
POP_RAW = POP_RAW.get("formats", POP_RAW)
# 배틀 세트 (build_data.py sets 로 받음, 없으면 능력치로 계산한 기본 세트를 보여줌)
SETS_ALL = _PACK.get("sets", {})            # {묶음: {종 번호: 세트}}  묶음 = "1"~"9"(세대), "za", "bdsp", "lg"
if SETS_ALL and not all(isinstance(v, dict) and not ("nature" in v) for v in SETS_ALL.values()):
    SETS_ALL = {"9": SETS_ALL}              # 예전 형식(세대 구분 없음)은 9세대로 취급
# 세대 정보 (build_data.py gen 으로 받음, 없으면 모두 9세대로 취급)
GAME_GEN = _PACK.get("game_gen", {})        # {게임 키: 세대}
GAME_ORDER = _PACK.get("game_order", {})    # {게임 키: 발매 순서 (DLC 포함)}
PAST_TYPES = _PACK.get("past_types", {})    # {종 번호: {세대: [타입]}}  그 세대까지 쓰던 타입
PAST_CHART = _PACK.get("past_chart", [])    # [[공격, 방어, 배율, 세대]]  그 세대까지의 상성
FORM_INTRO = _PACK.get("form_intro", {})    # {"종 번호:폼 키": 처음 나온 발매 순서}
FORM_ITEMS = _PACK.get("form_items", {})       # {"종 번호:폼 키": 폼이 되려면 지녀야 하는 도구}
MEGA_STONES = _PACK.get("mega_stones", {})   # {종 번호: {"mega": 이름, "mega-x": 이름 ...}}
# 세트를 쓸 수 없는 게임 / 특수 게임의 세트 묶음
SETS_GROUP_BY_GAME = {"legends-za": "za", "brilliant-diamond-shining-pearl": "bdsp",
                      "lets-go-pikachu-lets-go-eevee": "lg", "legends-arceus": None}
NO_ABILITY_ITEM_EV = ("legends-arceus", "lets-go")   # 특성/지닌 도구/노력치가 없는 게임
SET_SOURCE_KO = {"gen9ou": "OU", "gen9ubers": "Ubers", "gen9uu": "UU", "gen9ru": "RU", "gen9nu": "NU",
                 "gen9pu": "PU", "gen9zu": "ZU", "gen9nationaldex": "전국도감",
                 "gen9legendszaou": "Z-A OU", "gen8bdspou": "BDSP OU", "gen7letsgoou": "레츠고 OU"}

# ---------- 포켓몬 챔피언스: 레귤레이션마다 바뀌는 정보는 data/manual.json 의 "champions" 에 적는다 ----------
CH = _MAN.get("champions", {})
CHAMPIONS = "champions"
CH_FORMS = set(CH.get("forms", [])) | set(CH.get("megas", []))      # 참가 가능한 폼 "종 번호:폼 키"
CH_ONCE = {int(x) for x in CH.get("scout_once", [])}                # 스카우트를 1번만 할 수 있는 특별한 포켓몬
CH_NOTES = {str(k): v for k, v in CH.get("notes", {}).items()}      # 포켓몬별 입수 안내

for _g in GAMES:
    _g["name"] = GAME_NAME_FIX.get(_g["name"], _g["name"])
    if _g["key"] == CHAMPIONS and CH:
        _g["name"] = CH.get("name", _g["name"])
        if CH.get("species"):                    # 공식 '참가할 수 있는 포켓몬' 목록으로 교체
            _g["ids"] = sorted(int(x) for x in CH["species"])
            _g["base_ids"] = list(_g["ids"])
    _g.setdefault("base_ids", _g["ids"])
    _g.setdefault("dlcs", [])

# 직접 보충한 등장 정보를 DLC 도감에 합친다
for _gk, _dl in EXTRA_SPECIES.items():
    _game = next((g for g in GAMES if g["key"] == _gk), None)
    if _game is None:
        print(f"[경고] EXTRA_SPECIES: 게임 '{_gk}' 를 찾지 못했어요")
        continue
    for _dk, _ids in _dl.items():
        _dlc = next((d for d in _game["dlcs"] if d["key"] == _dk), None)
        if _dlc is None:
            print(f"[경고] EXTRA_SPECIES: {_gk} 의 DLC '{_dk}' 를 찾지 못했어요")
            continue
        _dlc["ids"] = sorted(set(_dlc["ids"]) | set(_ids))
        _game["ids"] = sorted(set(_game["ids"]) | set(_ids))

GAME_IDS = {g["key"]: set(g["ids"]) for g in GAMES}            # 본편 + 모든 DLC
GAME_BASE_IDS = {g["key"]: set(g["base_ids"]) for g in GAMES}  # 본편만
GAME_DLCS = {g["key"]: g["dlcs"] for g in GAMES}
GAME_DLC_SETS = {g["key"]: [(d["key"], d["label"], set(d["ids"])) for d in g["dlcs"]]
                 for g in GAMES}
GAME_VERSIONS = {g["key"]: g["versions"] for g in GAMES}
NAME_BASE = {int(i): n for i, n in zip(df.id, df.name_base)}
ID_TO_IDX = {int(i): n for n, i in enumerate(df.id)}

# 최종 진화형인지 (다른 포켓몬으로 더 진화하지 않으면 True)
PARENTS = {e["from"] for e in EVO.values()}
FINAL = ~np.isin(df.id.values, list(PARENTS))

# ---------- 세대별 타입 상성 ----------
def gen_of(game_key):
    """게임의 세대 (모르면 9)"""
    return int(GAME_GEN.get(game_key, 9)) if game_key else 9


_chart_cache = {}


def chart_for(gen):
    """gen 세대 기준 상성표 CHART[방어][공격]. 페어리는 6세대부터 있다."""
    if gen not in _chart_cache:
        c = {d: dict(row) for d, row in CHART.items()}
        for atk, dfn, factor, upto in PAST_CHART:     # upto 세대까지는 예전 배율
            if gen <= upto and dfn in c and atk in c[dfn]:
                c[dfn][atk] = factor
        if gen < 6:
            for d in c:
                c[d]["fairy"] = 1.0
        _chart_cache[gen] = c
    return _chart_cache[gen]


def types_mask(gen):
    """그 세대에 존재하는 타입만 True (페어리: 6세대~, 악/강철: 2세대~)"""
    return np.array([not ((t == "fairy" and gen < 6) or (t in ("dark", "steel") and gen < 2)) for t in TYPES])


# OFFENSE[공격 타입][방어 타입] = 1 이면 효과가 굉장함
def offense_for(chart):
    return np.array([[1 if chart[d][a] >= 2 else 0 for d in TYPES] for a in TYPES])


OFFENSE = offense_for(CHART)


# ---------- KMeans로 역할 나누기 (기본 폼 기준으로 학습) ----------
def ratio_of(d):
    return d[STATS].div(d["total"], axis=0)  # 능력치 '비율'로 역할 파악


scaler = StandardScaler().fit(ratio_of(df))
km = KMeans(n_clusters=6, n_init=10, random_state=42).fit(scaler.transform(ratio_of(df)))
ROLE = {c: ROLE_LABEL[STATS[int(np.argmax(center))]]
        for c, center in enumerate(km.cluster_centers_)}


# ---------- 타입 상성 ----------
def multipliers(t1, t2, chart=None):
    chart = chart or CHART
    m = np.ones(len(TYPES))
    for t in (t1, t2):
        if t:
            for i, atk in enumerate(TYPES):
                m[i] *= chart[t][atk]
    return m


# ---------- 게임 규칙 ----------
def regions_for(game_key):
    out = []
    for part, regions in REGION_RULES:
        if part in game_key:
            for r in regions:
                if r not in out:
                    out.append(r)
    return out


def game_has_mega(game_key):
    if game_key == CHAMPIONS:
        return any(k.split(":")[1].startswith("mega") for k in CH_FORMS) if CH else False
    return any(part in game_key for part in MEGA_PARTS)


def form_allowed(game_key, form, pid=None):
    """이 게임에서 해당 폼을 쓸 수 있는가"""
    if not form:
        return True
    if game_key == CHAMPIONS and CH and pid is not None:
        return f"{pid}:{form}" in CH_FORMS       # 챔피언스는 공식 목록에 있는 폼만
    if pid is not None:
        k = f"{pid}:{form}"
        if k in FORM_ONLY and game_key not in FORM_ONLY[k]:
            return False
        intro, order = FORM_INTRO.get(k), GAME_ORDER.get(game_key)
        if intro and order and order < intro:   # 폼이 나오기 전에 발매된 게임
            return False
    if form in REGION_KO:
        return form in regions_for(game_key)
    if form.startswith("mega"):
        return game_has_mega(game_key)
    return True


# ---------- 폼 검색용 목록 (지방 폼은 '알로라 식스테일' 방식으로 따로 입력) ----------
def norm(s):
    return re.sub(r"[\s()（）]", "", s).lower()


FORM_DATA = []
for _sid, _forms in FORMS.items():
    for _key, _f in _forms.items():
        if _key in REGION_KO:
            continue
        _label = _f.get("label", _key)
        FORM_DATA.append({"id": int(_sid), "key": _key, "label": _label, "norm": norm(_label)})


def find_form(query, exact=True):
    """폼 이름으로 (종 번호, 폼 키)를 찾는다."""
    q = norm(query)
    if not q:
        return None
    for f in FORM_DATA:
        if f["norm"] == q:
            return f["id"], f["key"]
    if not exact:
        for f in FORM_DATA:
            if q in f["norm"]:
                return f["id"], f["key"]
    return None


# ---------- 게임별 '변형' 데이터 (폼 적용) ----------
def build_variant(regions, overrides=(), gen=9):
    """regions: 게임이 기본으로 쓰는 지방 폼 / overrides: 직접 지정한 폼 {종 번호: 폼 키 or ''(기본)}"""
    ov = dict(overrides)
    d = df.copy()
    d["form"] = ""

    for sid_str, forms in FORMS.items():
        sid = int(sid_str)
        if sid in ov:
            key = ov[sid] or None
            if key and key not in forms:
                key = None
        else:
            key = next((r for r in regions if r in forms), None)
        if key is None:
            continue

        rows = d.index[d.id == sid]
        if len(rows) == 0:
            continue
        i = rows[0]
        f = forms[key]
        for col in FORM_COLS:
            d.at[i, col] = f[col]
        if f.get("image"):
            d.at[i, "image"] = f["image"]
        d.at[i, "name_ko"] = f.get("label") or f"{REGION_KO.get(key, key)} {d.at[i, 'name_base']}"
        d.at[i, "form"] = key

    # 그 세대에 맞는 예전 타입 (예: 5세대까지 삐삐는 노말, 가디안은 에스퍼)
    for sid_str, by_gen in PAST_TYPES.items():
        later = [int(g) for g in by_gen if int(g) >= gen]
        rows = d.index[(d.id == int(sid_str)) & (d.form == "")]
        if later and len(rows) > 0:
            t = by_gen[str(min(later))]
            d.at[rows[0], "type1"] = t[0]
            d.at[rows[0], "type2"] = t[1] if len(t) > 1 else ""

    chart = chart_for(gen)
    tmask = types_mask(gen)
    d["type2"] = d["type2"].fillna("")
    d["cluster"] = km.predict(scaler.transform(ratio_of(d)))

    M = np.array([multipliers(a, b, chart) for a, b in zip(d.type1, d.type2)])
    type_1h = np.zeros((len(d), len(TYPES)), dtype=int)
    for n, (a, b) in enumerate(zip(d.type1, d.type2)):
        type_1h[n, TYPES.index(a)] += 1
        if b:
            type_1h[n, TYPES.index(b)] += 1

    return {
        "df": d,
        "RESIST": (M < 1).astype(int),  # 해당 공격 타입을 반감/무효
        "WEAK": (M > 1).astype(int),    # 해당 공격 타입에 약점
        "TYPE_1H": type_1h,
        "COVER": (((type_1h @ offense_for(chart)) > 0) & tmask[None, :]).astype(int),  # 자기 타입으로 공략 가능한 방어 타입
        "TMASK": tmask,
        "gen": gen,
        "PHYS": (d.attack.values >= d.sp_attack.values),  # 물리형이면 True
        "names": {int(i): n for i, n in zip(d.id, d.name_ko)},
        "forms": {int(i): fm for i, fm in zip(d.id, d.form)},
    }


_variants = {}


def get_variant(game_key, overrides=None):
    regions = tuple(regions_for(game_key))
    ov = tuple(sorted((overrides or {}).items()))
    gen = gen_of(game_key)
    key = (regions, ov, gen)
    if key not in _variants:
        _variants[key] = build_variant(regions, ov, gen)
    return _variants[key]


# ---------- 인기도 (대전 사용률) ----------
_pop_cache = {}


UBERS_SCALE = 0.7   # OU 에 없는 포켓몬은 Ubers 사용률에 이 값을 곱해 섞는다 (Ubers 는 강한 포켓몬끼리라 사용률이 달라서)


def popularity(game_key):
    """(인기 백분위 배열 0~1, 사용률% 배열, 출처 문구). 데이터가 없으면 (None, None, "").
    OU 통계에 없는 포켓몬은 같은 세대 Ubers 통계로 보완해서 하나의 순위로 합친다."""
    if game_key in _pop_cache:
        return _pop_cache[game_key]

    formats = ["gen9ou"]
    if game_key:
        formats = next((f for part, f in POP_FORMATS if part in game_key), ["gen9ou"])
    fmt = next((x for x in formats if x in POP_RAW), None)

    if fmt is None:
        result = (None, None, "")
    else:
        ou = {int(k): v for k, v in POP_RAW[fmt]["usage"].items()}
        ub_fmt = fmt[:-2] + "ubers" if fmt.endswith("ou") and "legends" not in fmt else ""
        ub = ({int(k): v for k, v in POP_RAW[ub_fmt]["usage"].items()}
              if ub_fmt in POP_RAW else {})
        usage = dict(ou)
        for sid, v in ub.items():
            if sid not in usage:
                usage[sid] = v * UBERS_SCALE
        ranked = sorted(usage, key=lambda s: -usage[s])
        n = len(ranked)
        pct = np.zeros(len(df))
        use = np.zeros(len(df))
        for rank, sid in enumerate(ranked):
            idx = ID_TO_IDX.get(sid)
            if idx is None:
                continue
            pct[idx] = 1 - rank / n     # 1위 = 1.0, 꼴찌에 가까울수록 0
            use[idx] = usage[sid]
        result = (pct, use, f"싱글 배틀 · {POP_RAW[fmt]['month']} 집계")

    _pop_cache[game_key] = result
    return result


# ---------- 화면(브라우저)에 넘겨줄 데이터 ----------
DEX_LIST = [{"id": int(i), "ko": k, "en": e}
            for i, k, e in zip(df.id, df.name_base, df.name_en)]
GAME_DATA = [{"key": g["key"], "name": g["name"], "ids": g["ids"],
              "base_ids": g["base_ids"],
              "dlcs": [{"key": d["key"], "label": d["label"], "ids": d["ids"]}
                       for d in g["dlcs"]],
              "regions": regions_for(g["key"]),
              "mega": game_has_mega(g["key"]),
              "only_forms": sorted(CH_FORMS) if g["key"] == CHAMPIONS and CH else None,   # 챔피언스: 이 목록의 폼만 가능
              "blocked_forms": [k for k in sorted(set(FORM_ONLY) | set(FORM_INTRO))
                                if not k.split(":")[1].startswith("mega") and k.split(":")[1] not in REGION_KO
                                and not form_allowed(g["key"], k.split(":")[1], int(k.split(":")[0]))]}
             for g in GAMES]


# ---------- 검색 / 게임 필터 ----------
def find(query, v):
    d = v["df"]
    q = query.strip().lower()
    if not q:
        return None
    cols = ["name_base", "name_ko", "name_en"]

    low = {c: d[c].astype(str).str.lower() for c in cols}   # '폴리곤Z' 처럼 대문자가 든 이름도 찾도록 소문자로 맞춘다

    exact = np.zeros(len(d), bool)
    for c in cols:
        exact |= (low[c] == q).values
    if exact.any():
        return int(d.index[exact][0])

    part = np.zeros(len(d), bool)
    for c in cols:
        part |= low[c].str.contains(q, regex=False, na=False).values
    return int(d.index[part][0]) if part.any() else None


def allowed_ids(game_key, dlc_keys=None):
    """본편 + 선택한 DLC의 포켓몬. dlc_keys 가 None 이면 모든 DLC 포함."""
    ids = set(GAME_BASE_IDS.get(game_key, set()))
    for dlc in GAME_DLCS.get(game_key, []):
        if dlc_keys is None or dlc["key"] in dlc_keys:
            ids |= set(dlc["ids"])
    return ids


def available_mask(game_key, dlc_keys=None):
    """선택한 게임(과 DLC)에 등장하는 포켓몬만 True. 선택 안 하면 전부 True."""
    if game_key not in GAME_BASE_IDS:
        return np.ones(len(df), bool)
    return np.isin(df.id.values, list(allowed_ids(game_key, dlc_keys)))


# ---------- 추천 ----------
def make_reason(v, others, cand, pop_info=None):
    """cand가 나머지 멤버(others)에게 왜 도움이 되는지 설명. pop_info = (인기 백분위 배열, 가중치)"""
    d = v["df"]
    RESIST, WEAK, COVER, PHYS = v["RESIST"], v["WEAK"], v["COVER"], v["PHYS"]

    R = RESIST[others].sum(0)
    W = WEAK[others].sum(0)
    covers = [TYPE_KO[TYPES[j]] for j in range(len(TYPES))
              if W[j] > R[j] and RESIST[cand, j]]

    have = COVER[others].sum(0) > 0
    new_off = [TYPE_KO[TYPES[j]] for j in range(len(TYPES))
               if COVER[cand, j] and not have[j]]

    n_phys = int(PHYS[others].sum())
    n_spec = len(others) - n_phys
    balance = ""
    if n_phys < n_spec and PHYS[cand]:
        balance = "물리 공격수가 부족한 파티에 물리 공격력을 보태요"
    elif n_spec < n_phys and not PHYS[cand]:
        balance = "특수 공격수가 부족한 파티에 특수 공격력을 보태요"

    used = set(d.cluster.values[others])
    cluster = int(d.cluster.values[cand])
    total = int(d.total.values[cand])

    parts = []
    if covers:
        parts.append(f"파티가 약한 {', '.join(covers[:3])} 타입 공격을 받아내요")
    if new_off:
        parts.append(f"자신의 타입으로 {', '.join(new_off[:3])} 타입을 새로 공략할 수 있어요")
    if balance:
        parts.append(balance)
    if cluster not in used:
        parts.append(f"파티에 없던 {ROLE[cluster]} 역할을 채워요")
    if total >= 520:
        parts.append(f"종족값 {total}로 능력치가 높아요")
    if not parts:
        parts.append("타입과 역할의 균형을 맞춰줘요")

    if pop_info is not None:
        pop, weight = pop_info
        if weight > 0 and pop[cand] >= 0.75:
            top = max(1, int(round((1 - pop[cand]) * 100)))
            parts.insert(0, f"대전 사용률 상위 {top}%의 인기 포켓몬이에요")
    return ". ".join(parts[:3]) + "."


def score_candidates(v, base, pop=None, pop_weight=0.0):
    """base(이미 정해진 멤버)에 각 포켓몬을 더했을 때의 점수. 상성 점수를 가장 크게 본다."""
    d = v["df"]
    RESIST, WEAK, TYPE_1H = v["RESIST"], v["WEAK"], v["TYPE_1H"]
    COVER, PHYS = v["COVER"], v["PHYS"]
    totals = d.total.values.astype(float)
    clusters = d.cluster.values

    R = RESIST[base].sum(0)
    W = WEAK[base].sum(0)
    T = TYPE_1H[base].sum(0)
    R2 = R + RESIST   # 후보를 더한 뒤, 타입별로 받아낼 수 있는 멤버 수
    W2 = W + WEAK     # 후보를 더한 뒤, 타입별로 약한 멤버 수

    # 방어: 약한 멤버보다 받아내는 멤버가 많을수록 좋다
    defense = np.clip(R2 - W2, -3, 1).sum(1)
    # 받아낼 수 있는 타입의 가짓수
    resisted = (R2 > 0).sum(1)
    # 같은 약점이 겹치면 크게 감점 (약한 멤버가 받아내는 멤버보다 2명 이상 많은 타입)
    stack = np.maximum(0, W2 - R2 - 1).sum(1)
    # 공격: 파티가 공략할 수 있는 타입의 가짓수
    have = COVER[base].sum(0) > 0
    offense = ((COVER > 0) | have).sum(1)

    # 역할 다양성 / 물리·특수 균형 / 능력치 / 같은 타입 몰림
    used = list(set(clusters[base]))
    roles = (~np.isin(clusters, used)).astype(float)

    n_phys = int(PHYS[base].sum())
    n_spec = len(base) - n_phys
    balance = np.zeros(len(d))
    if n_phys < n_spec:
        balance = PHYS.astype(float)
    elif n_spec < n_phys:
        balance = (~PHYS).astype(float)

    power = np.clip((totals - 400) / 100, -2, 3)
    dup = np.maximum(0, T + TYPE_1H - 2).sum(1)

    score = (defense * 1.5 + resisted * 1.0 - stack * 3.0 + offense * 1.5
             + roles * 2.0 + balance * 1.0 + power * 1.0 - dup * 3.0)

    if pop is not None and pop_weight > 0:
        score = score + pop * pop_weight
    return score


def recommend(v, favorites, allow_legendary=False, mask=None, size=6,
              pop=None, pop_weight=0.0):
    d = v["df"]
    totals = d.total.values.astype(float)
    chains = d.chain_id.values
    use_pop = pop is not None and pop_weight > 0

    banned = ~mask if mask is not None else np.zeros(len(d), bool)
    if not allow_legendary:
        banned = banned | d.legendary.values.astype(bool)
    # 이 게임에서 더 진화할 수 없는 포켓몬만 '최종 진화형'으로 본다
    # (예: 진화 후 모습이 이 게임에 안 나오면 그 포켓몬이 최종형)
    present = set(int(i) for i in d.id.values[~banned]) if mask is not None else None
    try:
        parents_here = {int(e["from"]) for cid, e in EVO.items()
                        if present is None or int(cid) in present}
        final_here = ~np.isin(d.id.values, list(parents_here))
    except Exception:
        final_here = FINAL
    # 종족값이 낮거나 아직 진화할 수 있는 포켓몬은 후보에서 제외
    soft_ban = ~final_here | (totals < MIN_BST)
    is_leg = d.legendary.values.astype(bool)
    leg_bonus = np.where(is_leg, LEGEND_BONUS, 0.0) if allow_legendary else None

    def pick_best(base):
        """base 에 가장 잘 맞는 포켓몬과 점수 배열을 돌려준다. 후보가 없으면 (None, None)."""
        score = score_candidates(v, base, pop, pop_weight if use_pop else 0.0)
        if leg_bonus is not None:
            score = score + leg_bonus
        same_chain = np.isin(chains, chains[base])  # 같은 진화 계열 제외
        invalid = banned | soft_ban | same_chain
        invalid[base] = True
        if invalid.all():  # 후보가 없으면 진화/종족값 기준을 풀어준다
            invalid = banned | same_chain
            invalid[base] = True
        if invalid.all():
            return None, None
        score = np.where(invalid, -np.inf, score)
        return int(np.argmax(score)), score

    party = list(favorites)
    fav_n = len(party)

    # 1) 한 마리씩 가장 잘 맞는 포켓몬을 더해 간다
    while len(party) < size:
        best, _ = pick_best(party)
        if best is None:
            break
        party.append(best)

    # 2) 직접 고르지 않은 자리를 한 마리씩 바꿔 보며 더 나은 조합이 있으면 교체한다
    for _ in range(2):
        changed = False
        for k in range(fav_n, len(party)):
            base = party[:k] + party[k + 1:]
            best, score = pick_best(base)
            if best is None:
                continue
            cur = party[k]
            if best != cur and score[best] > score[cur] + 1e-9:
                party[k] = best
                changed = True
        if not changed:
            break

    # 3) 추천 이유는 최종 조합 기준으로 다시 만든다
    pop_info = (pop, pop_weight) if use_pop else None
    reasons = []
    for k, cand in enumerate(party):
        if k < fav_n:
            reasons.append("직접 고른 포켓몬이에요.")
        else:
            reasons.append(make_reason(v, party[:k] + party[k + 1:], cand, pop_info))
    return party, reasons


# ---------- 입수 방법 ----------
def manual_spots(pid, game_key, dlc_keys=None):
    """data/manual.json 의 acquire 에 직접 적어 둔 입수 정보.
    문장 그대로 적거나, {"text": "...", "dlc": "DLC 키"} 로 적으면
    그 DLC를 껐을 때 자동으로 빠진다."""
    game = MANUAL.get(game_key, {})
    entries = game.get(NAME_BASE.get(pid, "")) or game.get(str(pid)) or []
    out = []
    for item in entries:
        if isinstance(item, dict):
            dlc = item.get("dlc")
            if dlc and dlc_keys is not None and dlc not in dlc_keys:
                continue
            out.append(str(item.get("text", "")))
        else:
            out.append(str(item))
    return [t for t in out if t]


def dlc_added(pid, game_key, dlc_keys=None):
    """본편에는 없고 선택한 DLC에서만 추가되는 포켓몬이면 안내 문구를 돌려준다."""
    if pid in GAME_BASE_IDS.get(game_key, set()):
        return []
    return [f"[DLC {label}]에서 추가된 포켓몬"
            for key, label, ids in GAME_DLC_SETS.get(game_key, [])
            if pid in ids and (dlc_keys is None or key in dlc_keys)]


def champions_spots(pid):
    """포켓몬 챔피언스는 잡지 않고 로스터 목장에서 스카우트(영입)한다"""
    if pid in CH_ONCE:
        out = ["스카우트로 영입 (특별한 포켓몬: 1번만 영입할 수 있고, 돌려보내도 다시 소개받을 수 없어요)"]
    else:
        out = ["스카우트로 영입 (로스터 목장에서 무작위로 소개받아요)"]
    note = CH_NOTES.get(str(pid))
    return out + ([note] if note else [])


def wild_spots(pid, game_key, form="", limit=4, dlc_keys=None):
    """직접 적은 정보 + DLC 안내 + 선택한 게임(본편 + 선택한 DLC)의 야생 출현 장소"""
    if game_key == CHAMPIONS and CH:
        return champions_spots(pid)
    key_id = f"{pid}:{form}" if form else str(pid)
    pairs = [(ver, "") for ver in GAME_VERSIONS.get(game_key, [])]
    for dlc in GAME_DLCS.get(game_key, []):
        if dlc_keys is None or dlc["key"] in dlc_keys:
            pairs += [(ver, dlc["label"]) for ver in dlc["versions"]]

    spots = {}
    for ver, label in pairs:
        for e in ENC.get(key_id, {}).get(ver, []):
            key = (e["loc"], tuple(e.get("spots", ())), e["method"], label)
            spots[key] = max(spots.get(key, 0), e["chance"])

    top = sorted(spots.items(), key=lambda kv: -kv[1])[:limit]
    auto = []
    for (loc, sub, method, label), chance in top:
        place = ko_place(loc)
        if sub:
            place += " · " + ", ".join(ko_place(s) for s in sub)
        meta = METHOD_KO.get(method, method) + (f", 최대 {chance}%" if chance else "")
        text = f"{place} ({meta})"
        if label:
            text += f" [DLC {label}]"
        auto.append(text)

    out = []
    for text in manual_spots(pid, game_key, dlc_keys) + dlc_added(pid, game_key, dlc_keys) + auto:
        if text not in out:
            out.append(text)
    return out


def other_forms(pid, game_key, current):
    """이 포켓몬이 가진 다른 폼 (타입이나 종족값이 달라지는 것)"""
    out = []
    for key, f in FORMS.get(str(pid), {}).items():
        if key == current or key in REGION_KO:
            continue
        if key.startswith("mega") and game_key and not game_has_mega(game_key):
            continue
        if game_key and not form_allowed(game_key, key, pid):
            continue
        types = "/".join(TYPE_KO[t] for t in (f["type1"], f.get("type2", "")) if t)
        out.append(f"{f.get('label', key)} ({types}, 종족값 {f['total']})")
    return out[:4]


def namu_link(pid):
    """나무위키 포켓몬 문서로 바로 가는 주소"""
    name = NAME_BASE.get(pid, "")
    title = NAMU_TITLE_FIX.get(name, name)
    return "https://namu.wiki/w/" + quote(title, safe="()")


def acquire(v, pid, game_key, dlc_keys=None):
    names, forms = v["names"], v["forms"]
    wild = wild_spots(pid, game_key, forms.get(pid, ""), dlc_keys=dlc_keys)
    if game_key == CHAMPIONS and CH:      # 스카우트한 포켓몬은 그대로 쓰므로 진화 정보는 필요 없다
        return {"wild": wild, "pre": [], "evo": "", "missing": False, "no_game": False,
                "link": namu_link(pid)}

    # 진화 경로: 맨 처음 형태 → 현재
    path, steps, cur = [pid], [], pid
    while str(cur) in EVO:
        e = EVO[str(cur)]
        steps.append(e["how"])
        cur = e["from"]
        path.append(cur)
    path.reverse()
    steps.reverse()

    evo_text = ""
    if len(path) > 1:
        evo_text = names.get(path[0], "?")
        for p, how in zip(path[1:], steps):
            evo_text += f" → {names.get(p, '?')} ({how})"

    # 진화 전 포켓몬의 출현 정보
    pre = []
    for p in path[:-1]:
        spots = wild_spots(p, game_key, forms.get(p, ""), limit=2, dlc_keys=dlc_keys)
        if spots:
            pre.append(f"{names.get(p, '?')} 출현: " + " / ".join(spots))

    return {"wild": wild, "pre": pre, "evo": evo_text,
            "missing": not wild and not pre,   # 이 게임의 출현 장소 정보가 전혀 없는가
            "no_game": not game_key,            # 게임을 고르지 않았는가
            "link": namu_link(pid)}


# ---------- 입수 정보 충실도 ----------
_cov_cache = {}


def _has_info(pid, game_key, versions):
    """이 포켓몬(이나 진화 전 포켓몬)의 출현 정보가 있는가"""
    manual = MANUAL.get(game_key, {})
    cur, seen = pid, set()
    while cur not in seen:
        seen.add(cur)
        enc = ENC.get(str(cur), {})
        if (any(ver in enc for ver in versions)
                or NAME_BASE.get(cur) in manual or str(cur) in manual):
            return True
        if str(cur) in EVO:
            cur = EVO[str(cur)]["from"]
        else:
            return False
    return False


def coverage(game_key):
    """선택한 게임의 도감 포켓몬 중 출현 정보를 알 수 있는 비율(%). 게임을 안 골랐으면 None."""
    if not game_key or game_key not in GAME_IDS:
        return None
    if game_key == CHAMPIONS and CH:
        return 100                       # 모두 스카우트로 얻는다
    if game_key in _cov_cache:
        return _cov_cache[game_key]

    versions = list(GAME_VERSIONS.get(game_key, []))
    for d in GAME_DLCS.get(game_key, []):
        versions += d["versions"]
    ids = GAME_IDS[game_key]
    have = sum(1 for pid in ids if _has_info(pid, game_key, versions))
    pct = round(100 * have / max(1, len(ids)))
    _cov_cache[game_key] = pct
    return pct


# ---------- 화면용 변환 ----------
def battle_set(row, form="", game=""):
    """카드 뒷면에 보여줄 배틀 세트. 게임의 세대에 맞는 대전 통계가 있으면 그것을, 없으면 능력치로 계산한 기본값.
    메가진화 폼이면 그 메가스톤을 지니게 한다. 그 게임에 없는 요소(특성, 도구, 노력치)는 빼고 보여준다."""
    sid = str(int(row.id))
    gen = gen_of(game)
    is_mega = form.startswith("mega")
    forced = FORM_ITEMS.get(f"{sid}:{form}") if form else None   # 폼이 되려면 꼭 지녀야 하는 도구
    special = is_mega or bool(forced)
    group = SETS_GROUP_BY_GAME[game] if game in SETS_GROUP_BY_GAME else str(gen)
    pool = SETS_ALL.get(group, {}) if group else {}
    s = (pool.get(f"{sid}:{form}") if is_mega else None) or pool.get(sid)
    if s:
        raw = s.get("source", "")
        label = SET_SOURCE_KO.get(raw) or (re.sub(r"^gen\d", "", raw).upper() or raw)
        out = {**s, "auto": False, "source": f"스마곤 대전 통계 ({label})"}
        if special and f"{sid}:{form}" not in pool:
            out["ability"] = ""          # 폼이 바뀌면 특성이 바뀔 수 있으므로 기본 폼 특성은 숨긴다
    else:
        atk, spa = int(row.attack), int(row.sp_attack)
        fast = int(row.speed) >= 80
        if atk >= spa:
            nature, evs = ("명랑", "공격 252 / 속도 252 / HP 4") if fast else ("고집", "HP 252 / 공격 252 / 방어 4")
        else:
            nature, evs = ("겁쟁이", "특공 252 / 속도 252 / HP 4") if fast else ("조심", "HP 252 / 특공 252 / 특방 4")
        out = {"nature": nature, "evs": evs, "ability": "", "item": "", "moves": [], "auto": True,
               "source": "이 게임의 대전 통계가 없어서 능력치로 계산한 기본 설정이에요"}
    if is_mega:
        stone = MEGA_STONES.get(sid, {}).get(form) or MEGA_STONES.get(sid, {}).get("mega")
        if stone:
            out["item"] = stone
    if forced:
        out["item"] = forced

    # 그 게임에 없는 요소는 숨긴다
    notes = []
    plain = any(part in game for part in NO_ABILITY_ITEM_EV)
    if gen < 3:
        out["nature"], out["ability"], out["evs"] = "", "", ""
        notes.append("이 게임에는 성격, 특성, 노력치가 없어요")
    if plain:
        out["ability"], out["evs"] = "", ""
        if not special or "legends-arceus" in game:
            out["item"] = ""
        notes.append("이 게임에는 특성과 노력치가 없어요")
        if "legends-arceus" in game:
            notes.append("이 게임에는 지닌 도구가 없어요")
    if gen < 2:
        out["item"] = ""
        notes.append("이 게임에는 지닌 도구가 없어요")
    out["note"] = " / ".join(dict.fromkeys(notes))

    # 기술: 예전 형식(문자열)도 받아주고, 타입은 한글 이름으로 바꾼다
    moves = []
    for m in out.get("moves", []):
        name, t = (m, "") if isinstance(m, str) else (m.get("n", ""), m.get("t", ""))
        moves.append({"name": name, "type": TYPE_KO.get(t, "")})
    out["moves"] = moves
    return out


def describe(v, party, reasons, game="", n_fav=1, dlc_keys=None, pop=None, use=None):
    d = v["df"]
    here = available_mask(game, dlc_keys)   # 이 게임(과 선택한 DLC)에서 쓸 수 있는 포켓몬
    members = []
    for k, (i, why) in enumerate(zip(party, reasons)):
        row = d.loc[i]
        pid = int(row.id)

        pop_text = ""
        if pop is not None:
            if pop[i] > 0:
                # 이 게임에서 쓸 수 있는 포켓몬 중에서, 사용률이 더 높은 포켓몬 수 + 1
                rank = int(((np.asarray(use) > float(use[i])) & here).sum()) + 1
                pop_text = f"대전 사용률 {rank}위"
            else:
                pop_text = "대전에서 거의 쓰이지 않아요"

        members.append({
            "name": row.name_ko,
            "types": [TYPE_KO[t] for t in (row.type1, row.type2) if t],
            "total": int(row.total),
            "role": ROLE[int(row.cluster)],
            "image": row.image,
            "fav": k < n_fav,
            "reason": why,
            "pop_text": pop_text,
            "forms": other_forms(pid, game, v["forms"].get(pid, "")),
            "acquire": acquire(v, pid, game, dlc_keys),
            "battle": battle_set(row, v["forms"].get(pid, ""), game),
        })

    R = v["RESIST"][party].sum(0)
    W = v["WEAK"][party].sum(0)
    mask = v["TMASK"]   # 그 세대에 있는 타입만 센다
    risky = [TYPE_KO[TYPES[j]] for j in range(len(TYPES)) if mask[j] and W[j] > R[j]]
    summary = {"defense": int(((R > 0) & mask).sum()),
               "offense": int(((v["COVER"][party].sum(0) > 0) & mask).sum()),
               "total": int(mask.sum())}
    return members, risky, summary
