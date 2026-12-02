import re
import secrets
from collections import OrderedDict

from flask import Flask, redirect, render_template, request, url_for

import party

app = Flask(__name__)

# 지방 폼 입력 단어 ('기본' 은 기본 폼을 뜻함)
REGION_WORDS = {"알로라": "alola", "가라르": "galar", "히스이": "hisui",
                "팔데아": "paldea", "기본": ""}

# 추천 방식별 인기도 가중치 (상성 점수가 더 커졌기 때문에 값을 낮췄다)
STYLE_WEIGHTS = {"balanced": 4.0, "popular": 10.0, "types": 0.0}


def parse_query(query):
    """입력을 [(이름, 지방)] 으로 나눈다. 지방은 None(지정 안 함) / ''(기본 폼) / 'alola' 등"""
    out, pending = [], None
    for tok in re.split(r"[,\s/，、]+", query):
        if not tok:
            continue

        m = re.fullmatch(r"(.+?)[(（](.+?)[)）]", tok)          # 식스테일(알로라)
        if m and m.group(2) in REGION_WORDS:
            out.append((m.group(1), REGION_WORDS[m.group(2)]))
            pending = None
            continue

        if tok in REGION_WORDS:                                   # 알로라 식스테일
            pending = REGION_WORDS[tok]
            continue

        region, name = pending, tok
        pending = None
        for w, r in REGION_WORDS.items():                         # 알로라식스테일
            if tok.startswith(w) and len(tok) > len(w):
                region, name = r, tok[len(w):]
                break
        out.append((name, region))
    return out


def resolve(query):
    """입력한 이름들을 포켓몬(과 폼)으로 찾는다."""
    base = party.get_variant("")
    found, unknown = [], []
    for name, region in parse_query(query):
        form_key, idx = None, None

        hit = party.find_form(name, exact=True)          # 1) 폼 이름과 정확히 일치 (예: 히트로토무)
        if hit:
            form_key = hit[1]
            idx = party.ID_TO_IDX[hit[0]]
        else:
            idx = party.find(name, base)                 # 2) 포켓몬 이름
            if idx is None:
                hit = party.find_form(name, exact=False)  # 3) 폼 이름의 일부 (예: 메가리자)
                if hit:
                    form_key = hit[1]
                    idx = party.ID_TO_IDX[hit[0]]

        if idx is None:
            unknown.append(name)
            continue

        row = party.df.loc[idx]
        found.append({"idx": idx, "id": int(row.id), "name": row.name_base,
                      "form": form_key if form_key else region})
    return found, unknown


def game_ok(game, found):
    """입력한 포켓몬(과 폼)이 모두 이 게임(DLC 포함)에 나오는가"""
    ids = party.GAME_IDS[game["key"]]
    for f in found:
        if f["id"] not in ids:
            return False
        if not party.form_allowed(game["key"], f["form"], f["id"]):
            return False
    return True


def dlc_labels_for(game, pid):
    return [d["label"] for d in party.GAME_DLCS.get(game, []) if pid in set(d["ids"])]


# 추천 결과를 잠깐 보관하는 곳 (새로고침하면 처음 화면으로 돌아가게 하려고 한 번 보여준 뒤 지운다)
RESULTS = OrderedDict()
RESULTS_MAX = 100


def build_context(params=None):
    """입력값(params: 폼 또는 주소의 ?뒤 값)으로 추천을 만들어 화면에 넘길 값들을 돌려준다. 없으면 처음 화면용 값."""
    query, game, error = "", "", None
    style = "balanced"
    members, risky, summary = None, [], None
    allow_legendary = False
    games = party.GAMES
    dlc_off = []
    pop_note, cov_note = "", ""
    share_url = ""      # 이 결과를 그대로 다시 볼 수 있는 주소 (공유용)
    dlc_keys = None

    if params is not None:
        query = params.get("pokemon", "").strip()
        game = params.get("game", "")
        allow_legendary = params.get("legendary") == "on"
        style = params.get("style", "balanced")
        if style not in STYLE_WEIGHTS:
            style = "balanced"

        # DLC 체크박스: 화면에서 보낸 값이 있으면 그것만, 없으면 모든 DLC 포함
        dlc_keys = set(params.getlist("dlc")) if params.get("dlc_form") == "1" else None
        if game and dlc_keys is not None:
            dlc_off = [f"{game}:{d['key']}" for d in party.GAME_DLCS.get(game, [])
                       if d["key"] not in dlc_keys]

        found, unknown = resolve(query)
        if found:
            games = [g for g in party.GAMES if g["key"] == game or game_ok(g, found)]

        problems = [f"'{n}' 포켓몬을 찾지 못했어요." for n in unknown]
        overrides, favorites = {}, []
        for f in found:
            form = f["form"]
            if form:
                forms_of = party.FORMS.get(str(f["id"]), {})
                label = (f"{party.REGION_KO[form]} 폼" if form in party.REGION_KO
                         else forms_of.get(form, {}).get("label", form))
                if form not in forms_of:
                    problems.append(f"{f['name']}에는 {label}이(가) 없어요.")
                    continue
                if game and not party.form_allowed(game, form, f["id"]):
                    problems.append(f"선택한 게임에서는 {label}을(를) 쓸 수 없어요.")
                    continue
            if form is not None:
                overrides[f["id"]] = form
            if f["idx"] not in favorites:
                favorites.append(f["idx"])

        v = party.get_variant(game, overrides)  # 게임과 입력에 맞는 폼이 적용된 데이터
        mask = party.available_mask(game, dlc_keys)
        for idx in favorites:
            if not mask[idx]:
                name = v["df"].loc[idx, "name_ko"]
                pid = int(v["df"].loc[idx, "id"])
                labels = dlc_labels_for(game, pid) if game else []
                if labels and pid in party.GAME_IDS.get(game, set()):
                    problems.append(
                        f"{name}은(는) {', '.join(labels)} DLC에서만 등장해요. DLC를 포함해 주세요.")
                else:
                    problems.append(f"{name}은(는) 선택한 게임에 등장하지 않아요.")

        if problems:
            error = " ".join(problems)
        elif len(favorites) > 6:
            error = "최대 6마리까지 입력할 수 있어요."
        else:
            weight = STYLE_WEIGHTS[style]
            pop, use, source = party.popularity(game)
            team, reasons = party.recommend(v, favorites, allow_legendary, mask,
                                            pop=pop, pop_weight=weight)
            members, risky, summary = party.describe(v, team, reasons, game, len(favorites),
                                                     dlc_keys, pop, use)

            if weight > 0 and pop is None:
                pop_note = ("인기도 데이터(data/popularity.json)가 없어서 상성 위주로 추천했어요. "
                            "fetch_popularity.py 를 실행해 주세요.")
            elif pop is not None:
                pop_note = f"인기도 기준: Smogon 대전 사용률 ({source})"

            args = {"pokemon": query, "game": game, "style": style}
            if allow_legendary:
                args["legendary"] = "on"
            if dlc_keys is not None:
                args["dlc_form"] = "1"
                args["dlc"] = sorted(dlc_keys)
            share_url = url_for("share", **args)

            cov = party.coverage(game)
            if cov is not None:
                cov_note = (f"선택한 게임에서 출현 장소를 알 수 있는 포켓몬은 약 {cov}%예요. "
                            "정보가 없는 포켓몬은 '정보 없음'으로 표시하고 나무위키 링크를 붙였어요.")

    return dict(query=query, game=game, error=error,
                members=members, risky=risky, summary=summary, style=style,
                allow_legendary=allow_legendary, games=games,
                dex=party.DEX_LIST, dex_forms=party.FORM_DATA,
                game_data=party.GAME_DATA, dlc_off=dlc_off,
                pop_note=pop_note, cov_note=cov_note, share_url=share_url)


@app.route("/", methods=["GET", "POST"])
def index():
    if request.method == "POST":
        # 결과를 보관하고 GET 주소로 보낸다 (새로고침해도 "양식 다시 제출"이 뜨지 않는다)
        token = secrets.token_urlsafe(8)
        RESULTS[token] = build_context(request.form)
        while len(RESULTS) > RESULTS_MAX:
            RESULTS.popitem(last=False)
        return redirect(url_for("index", r=token), code=303)

    token = request.args.get("r")
    if token:
        ctx = RESULTS.pop(token, None)    # 한 번만 보여준다 → 새로고침하면 처음 화면
        if ctx is None:
            return redirect(url_for("index"))
        return render_template("index.html", **ctx)
    return render_template("index.html", **build_context())


@app.route("/s")
def share():
    """공유용 주소: 주소에 담긴 값으로 같은 추천을 다시 만들어 보여준다 (새로고침해도 그대로)."""
    return render_template("index.html", **build_context(request.args))


if __name__ == "__main__":
    app.run(debug=True)
