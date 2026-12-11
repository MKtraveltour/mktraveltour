"""
generate_hp_auto.py
tour_data.json を読み込んで index.html を自動生成する
"""

import json
import re
import sys
from datetime import datetime
from pathlib import Path


# ===== 年の自動判定 =====
# ツアーごとの「開催年」情報（set_year_ctx で設定）
_YEAR_CTX = {"year": None, "first_month": None}


def set_year_ctx(tour: dict):
    """
    ツアーのURLから開催年を読み取り、年が書かれていない日付の判定に使う。
    例）.../2027hitsuji/ → 2027年、.../zuwaigani2026/ → 2026年
    ・12月→1月のように年をまたぐツアーは、最初の日程より大きく前の月を翌年とみなす
      （例: zuwaigani2026 の 12/28, 1/21 → 2026/12/28, 2027/1/21）
    ・URLに年が無い／今年より前の年（例: 2021shojuin_sogei）の場合は従来の自動判定
    """
    import datetime as _d
    import re as _r
    url = (tour or {}).get("url", "")
    years = [int(y) for y in _r.findall(r"(20\d{2})", url)]
    year = max(years) if years else None
    if year is not None and year < _d.date.today().year:
        year = None
    first_month = None
    if year is not None:
        for ds in (tour.get("dates") or []):
            m = _r.search(r"(?<!\d)(\d{1,2})[/月](\d{1,2})", str(ds))
            if m and 1 <= int(m.group(1)) <= 12:
                first_month = int(m.group(1))
                break
    _YEAR_CTX["year"] = year
    _YEAR_CTX["first_month"] = first_month


def infer_year(month: int, day: int, today=None) -> int:
    """
    【優先】URLに開催年がある場合はその年（年またぎは翌年）。
    【URLに年が無い場合】
    年が書かれていない日付（例: 1/3）の年を推定する。
    基本は今年。ただし今年だと過去日で、来年にすると約5か月以内に来る日付は来年とみなす。
    例）11月に見た「1/3」→ 来年の1/3（年明けのツアー）
        11月に見た「6/21」→ 今年の6/21（終わったツアー）
    """
    if _YEAR_CTX.get("year"):
        y = _YEAR_CTX["year"]
        fm = _YEAR_CTX.get("first_month")
        if fm and month + 6 <= fm:
            return y + 1
        return y
    import datetime as _d
    today = today or _d.date.today()
    try:
        this_year = _d.date(today.year, month, day)
    except ValueError:
        return today.year
    if this_year >= today:
        return today.year
    try:
        next_year = _d.date(today.year + 1, month, day)
    except ValueError:
        return today.year
    if (next_year - today).days <= 150:
        return today.year + 1
    return today.year


# ===== カレンダー用：日付文字列 → (year, month, day) に変換 =====
def parse_date(date_str: str, default_year: int = None):
    """
    各種日付形式を (year, month, day) に変換
    - '6/21(日)' → (2026, 6, 21)
    - '2026年7月18日' → (2026, 7, 18)
    - '2026年7月18日～8月23日' → (2026, 7, 18)  先頭日付を返す
    - '7月18日～8月23日' → (2026, 7, 18)
    失敗した場合は None を返す
    """
    if not date_str or "随時" in date_str or date_str.startswith("※"):
        return None
    # 年月日形式: 2026年7月18日 or 7月18日
    m = re.search(r"(?:(\d{4})年)?(\d{1,2})月(\d{1,2})日", date_str)
    if m:
        month = int(m.group(2))
        day   = int(m.group(3))
        year  = int(m.group(1)) if m.group(1) else (default_year or infer_year(month, day))
        if 1 <= month <= 12 and 1 <= day <= 31:
            return (year, month, day)
    # スラッシュ形式: 6/21 or 2026/6/21
    m = re.search(r"(?:(\d{4})/)?(\d{1,2})/(\d{1,2})", date_str)
    if m:
        month = int(m.group(2))
        day   = int(m.group(3))
        year  = int(m.group(1)) if m.group(1) else (default_year or infer_year(month, day))
        if 1 <= month <= 12 and 1 <= day <= 31:
            return (year, month, day)
    return None


def parse_date_range(date_str: str, default_year: int = None):
    """
    期間形式から開始日・終了日を両方返す
    '2026年7月18日～8月23日' → [(2026,7,18), (2026,8,23)]
    '7/18～8/23' → [(2026,7,18), (2026,8,23)]
    単独日付の場合は [parse_date(date_str)] を返す
    """
    results = []
    # ～/〜/~ で区切られた期間形式
    for sep in ["～", "〜", "~", "→"]:
        if sep in date_str:
            parts = date_str.split(sep, 1)
            start = parse_date(parts[0].strip(), default_year)
            if start:
                results.append(start)
            # 終了日は月が省略される場合がある（8月23日 など）
            # ※以降の注釈を除去してから解析
            end_str = re.split(r'[※＜<]', parts[1])[0].strip()
            end = parse_date(end_str, default_year)
            if not end:
                # 月が省略されている場合（開始月を引き継ぐ）
                m = re.search(r"(\d{1,2})日", end_str)
                if m and results:
                    end = (results[0][0], results[0][1], int(m.group(1)))
            if end:
                results.append(end)
            return results
    # 単独日付
    d = parse_date(date_str, default_year)
    if d:
        return [d]
    return []


# ===== ツアーレポート辞書 =====
# カレンダーの日付とレポートページ・写真を紐付け
# 新しいツアーを追加するときはここに追記するだけ
# TOUR_REPORTSはtour_reports.jsonから読み込む
def _load_tour_reports():
    import json as _json2
    _path = Path(__file__).parent / "tour_reports.json"
    if _path.exists():
        with open(_path, "r", encoding="utf-8") as _f:
            return _json2.load(_f)
    return {}

TOUR_REPORTS = _load_tour_reports()

def _load_season_data():
    import json as _j
    _path = Path(__file__).parent / "season_data.json"
    if _path.exists():
        with open(_path, "r", encoding="utf-8") as _f:
            return _j.load(_f).get("seasons", [])
    return []

def _normalize_img_url(url: str) -> str:
    """画像URLの拡張子大文字小文字を自動解決する（.jpg/.JPG等）"""
    if not url:
        return url
    try:
        import requests as _req
        # まず元のURLを試す
        r = _req.head(url, timeout=5, allow_redirects=True)
        if r.status_code == 200:
            return url
        # 拡張子を大文字/小文字に変換して試す
        import os as _os
        base, ext = _os.path.splitext(url)
        for alt_ext in [ext.upper(), ext.lower()]:
            if alt_ext == ext:
                continue
            alt_url = base + alt_ext
            r2 = _req.head(alt_url, timeout=5, allow_redirects=True)
            if r2.status_code == 200:
                return alt_url
    except Exception:
        pass
    return url  # 確認できなければ元のURLをそのまま返す

SEASON_DATA_LIST = _load_season_data()

# 季節順でソート（spring→summer→autumn→winter）して夏祭りなどが分断されないようにする
_SEASON_ORDER = {"spring": 0, "summer": 1, "autumn": 2, "winter": 3}
SEASON_DATA_LIST = sorted(SEASON_DATA_LIST, key=lambda s: _SEASON_ORDER.get(s.get("season", ""), 9))

# 画像URLの拡張子を自動解決（.jpg→.JPG等）
for _s in SEASON_DATA_LIST:
    if _s.get("img"):
        _s["img"] = _normalize_img_url(_s["img"])

# tour_reportsの写真URLも拡張子を自動解決
for _rk, _rv in TOUR_REPORTS.items():
    _rv["photos"] = [_normalize_img_url(p) for p in _rv.get("photos", [])]

# ツアーキーワード→絵文字マッピング
# タグ → 絵文字マッピング（優先順位順）
TAG_EMOJI_MAP = [
    # お祭り・イベント
    ("イベント・お祭り", "🎇"),
    ("伝統文化",         "🎇"),
    ("ナイトツアー",     "🎇"),
    # 季節の花
    ("季節の花",         "🌸"),
    # 歴史・寺社巡り
    ("歴史",             "🏯"),
    ("神社仏閣",         "🏯"),
    # 体験・名所めぐり（上記に当てはまらない場合）
    ("グルメ",           "💜"),
    ("体験",             "💜"),
    ("ガイド・講座",     "💜"),
    ("景色・写真",       "💜"),
]

def parse_excluded_dates(dates_list: list, default_year: int = None) -> set:
    """datesリストから除外日を解析してsetで返す（キー形式: 'YYYY-M-D'）"""
    excluded = set()
    for d in dates_list:
        if '除外日' not in d:
            continue
        # パターン①：＜7月15日・16日・17日＞ 形式
        m = re.search(r'[＜<]([^＞>]+)[＞>]', d)
        if m:
            content = m.group(1)
            month = None
            for part in re.split(r'[・、,]', content):
                part = part.strip()
                mm = re.search(r'(\d+)月(\d+)日', part)
                if mm:
                    month = int(mm.group(1))
                    day   = int(mm.group(2))
                    excluded.add(f"{default_year or infer_year(month, day)}-{month}-{day}")
                elif month and re.search(r'^\d+日$', part):
                    day = int(re.search(r'\d+', part).group())
                    excluded.add(f"{default_year or infer_year(month, day)}-{month}-{day}")
        # パターン②：「8/17は...除外日」形式（＜〉なし）
        # 「除外日」の直前にある最後の日付のみ抽出（期間の開始日等は除く）
        if not m:  # ＜〉パターンが見つからなかった場合のみ
            # 「Xは...除外日」のXを探す（直前の日付）
            before_excluded = d[:d.find('除外日')]
            # 「は」または「のため」の直前にある日付
            p2 = re.search(r'(\d{1,2})/(\d{1,2})(?=は|のため|となる)', before_excluded)
            if p2:
                mo, dy = int(p2.group(1)), int(p2.group(2))
                if 1 <= mo <= 12 and 1 <= dy <= 31:
                    excluded.add(f"{default_year or infer_year(mo, dy)}-{mo}-{dy}")
    return excluded


def get_emoji_from_tags(tags: list) -> str:
    """タグリストから絵文字を1つ返す（優先順位順）"""
    for tag_kw, emoji in TAG_EMOJI_MAP:
        if tag_kw in tags:
            return emoji
    return "💜"  # デフォルト

def get_tour_emoji(title: str) -> str:
    """後方互換用（タイトルからは絵文字を返さない）"""
    return "💜"

def build_tour_js(tours: dict) -> str:
    """tour_data.json からカレンダー用JSデータを生成"""
    lines = []
    SKIP_KEYS = {"uma", "yokokuji_shuttle", "shojuin_sogei", "narihira_nishiyama", "momidiya", "nuigurumi2026", "nuigurumi2026-2"}

    import datetime as _dt2, re as _re2
    _period_queue = []  # 期間ツアーの後処理リスト
    for key, tour in tours.items():
        set_year_ctx(tour)
        if key in SKIP_KEYS:
            continue
        if tour.get("hidden"):
            continue  # 手動非表示フラグ
        if tour.get("error"):
            continue
        url = tour["url"]
        title = tour["title"].replace("'", "\\'")
        tags = tour.get("tags", [])

        # 催行確定・満席・few の日付を収集
        status_map = {}
        period_dates = set()  # 期間形式で登録された日付
        excluded_dates = parse_excluded_dates(tour.get("dates", []))  # 除外日
        for s in tour.get("statuses", []):
            date_str = s["date"]
            parsed = parse_date(date_str)
            if parsed:
                y, mo, d = parsed
                k = f"{y}-{mo}-{d}"
                # confirmed > full > few > tour の優先順位
                existing = status_map.get(k, {}).get("type", "")
                new_type = s["type"]
                priority = {"confirmed": 3, "full": 2, "few": 1, "tour": 0}
                if priority.get(new_type, 0) >= priority.get(existing, 0):
                    if k not in excluded_dates:  # 除外日はスキップ
                        status_map[k] = {"type": new_type, "label": s["label"]}

        # 出発日すべてを「ツアーあり」として登録（期間形式も展開）
        import datetime as _dt_range
        for date_str in tour.get("dates", []):
            date_points = parse_date_range(date_str)
            if len(date_points) == 2:
                # 期間形式：開始日〜終了日の全日を登録
                try:
                    start = _dt_range.date(*date_points[0])
                    end   = _dt_range.date(*date_points[1])
                    cur   = start
                    while cur <= end:
                        k = f"{cur.year}-{cur.month}-{cur.day}"
                        if k not in excluded_dates:  # 除外日はperiod_datesにも追加しない
                            period_dates.add(k)
                            if k not in status_map:
                                status_map[k] = {"type": "tour", "label": ""}
                        cur += _dt_range.timedelta(days=1)
                except Exception:
                    pass
            elif len(date_points) == 1:
                y, mo, d = date_points[0]
                k = f"{y}-{mo}-{d}"
                if k not in status_map and k not in excluded_dates:
                    status_map[k] = {"type": "tour", "label": ""}

        # JS コードに変換
        var_url = f"_u_{key.replace('-', '_')}"
        lines.append(f"      var {var_url} = '{url}';")
        # 期間ツアーは後処理リストに追加（全ツアー処理後にconfirmed/fullと競合チェック）
        if period_dates:
            _period_queue.append((period_dates, title, var_url, get_emoji_from_tags(tags)))
        for k, info in status_map.items():
            t = info["type"]
            label = info["label"].replace("'", "\\'")
            note = f"{title} {label}".strip()
            emoji = get_emoji_from_tags(tags)
            # 既存エントリに絵文字を追加（同じ日付に複数ツアーがある場合）
            existing_idx = None
            for i, line in enumerate(lines):
                if f"TOUR['{k}']" in line:
                    existing_idx = i
                    break
            if existing_idx is not None:
                import re as _re
                # 絵文字を追加
                m2 = _re.search(r"em:'([^']*)'", lines[existing_idx])
                if m2:
                    existing_em = m2.group(1)
                    if emoji and emoji not in existing_em:
                        lines[existing_idx] = lines[existing_idx].replace(
                            f"em:'{existing_em}'", f"em:'{existing_em}{emoji}'"
                        )
                # ステータスの優先順位：full > confirmed > few > tour
                priority = {'confirmed': 3, 'full': 2, 'few': 1, 'tour': 0}
                m3 = _re.search(r"st:'([^']*)'", lines[existing_idx])
                if m3:
                    existing_st = m3.group(1)
                    if priority.get(t, 0) > priority.get(existing_st, 0):
                        lines[existing_idx] = lines[existing_idx].replace(
                            f"st:'{existing_st}'", f"st:'{t}'"
                        )
            else:
                lines.append(
                    f"      TOUR['{k}'] = {{st:'{t}', ti:'{title}', ur:{var_url}, nt:'{note}', em:'{emoji}'}};"
                )

    # 期間ツアーの後処理（全ツアー処理完了後にconfirmed/fullと競合チェック）
    import re as _re_pd2
    for _pd_dates, _pd_title, _pd_var_url, _pd_emoji in _period_queue:
        for _pd_k in sorted(_pd_dates):
            # 既存エントリのインデックスを探す
            _existing_idx = None
            for _i, _ln in enumerate(lines):
                if f"TOUR['{_pd_k}']" in _ln:
                    _existing_idx = _i
                    break

            if _existing_idx is not None:
                # 既存エントリあり → 上書きせず絵文字だけ追加（重複TourJS防止）
                _ex_line = lines[_existing_idx]
                _m2 = _re_pd2.search(r"em:'([^']*)'", _ex_line)
                if _m2 and _pd_emoji and _pd_emoji not in _m2.group(1):
                    lines[_existing_idx] = _ex_line.replace(
                        f"em:'{_m2.group(1)}'", f"em:'{_m2.group(1)}{_pd_emoji}'"
                    )
            else:
                # 既存エントリなし → 新規作成
                lines.append(
                    f"      TOUR['{_pd_k}'] = {{st:'tour', ti:'{_pd_title}', ur:{_pd_var_url}, nt:'{_pd_title}', em:'{_pd_emoji}'}};"
                )

    # 随時催行ツアー（ALWAYS_ON_TOURS）をJSに追加（通常ツアー処理の後）
    import datetime as _dtt
    ALWAYS_ON_TOURS = {
        "uma": {"start": (2026,1,1), "end": (2026,12,31), "status": "tour"},
        "yokokuji_shuttle": {"start": (2026,1,1), "end": (2026,12,31), "status": "tour"},
        "shojuin_sogei":    {"start": (2026,1,1), "end": (2026,12,31), "status": "tour", "weekdays": {3,4,5,6}},
        "narihira_nishiyama": {"start": (2026,1,1), "end": (2026,12,31), "status": "tour"},
        "momidiya":            {"start": (2026,6,1), "end": (2026,9,30), "status": "tour"},
    }
    for akey, aval in ALWAYS_ON_TOURS.items():
        if akey not in tours:
            continue
        atour = tours[akey]
        set_year_ctx(atour)
        # 非表示・エラー・【募集終了】の随時催行ツアーはカレンダーに載せない
        if atour.get("hidden") or atour.get("error") or any(w in atour.get("title", "") for w in ("募集終了", "受付終了")):
            continue
        atitle = atour.get("title", "")
        aurl   = atour.get("url", "")
        atags = atour.get("tags", [])
        aemoji = get_emoji_from_tags(atags)
        var_url2 = f"_u_{akey.replace('-','_')}"
        lines.append(f"      var {var_url2} = '{aurl}';")
        sy, sm, sd = aval["start"]
        ey, em2, ed = aval["end"]
        cur = _dtt.date(sy, sm, sd)
        end_d = _dtt.date(ey, em2, ed)
        weekdays = aval.get("weekdays", None)  # Noneなら全日
        while cur <= end_d:
            if weekdays is None or cur.weekday() in weekdays:
                pass
            else:
                cur += _dtt.timedelta(days=1)
                continue
            k = f"{cur.year}-{cur.month}-{cur.day}"
            existing_idx = None
            for i, line in enumerate(lines):
                if f"TOUR['{k}']" in line:
                    existing_idx = i
                    break
            if existing_idx is not None:
                import re as _re
                m2 = _re.search(r"em:'([^']*)'", lines[existing_idx])
                if m2 and aemoji and aemoji not in m2.group(1):
                    lines[existing_idx] = lines[existing_idx].replace(
                        f"em:'{m2.group(1)}'", f"em:'{m2.group(1)}{aemoji}'"
                    )
            else:
                lines.append(f"      TOUR['{k}'] = {{st:'tour', ti:'{atitle}', ur:{var_url2}, nt:'{atitle}', em:'{aemoji}'}};")
            cur += _dtt.timedelta(days=1)

    return "\n".join(lines)


def build_tour_cards(tours: dict) -> str:
    """tour_data.json からツアーカードHTMLを生成"""

    # カテゴリタグ判定
    def get_tag_class(tags: list) -> tuple:
        """タグリストからCSSクラスとラベルを返す（最大2つ）"""
        mapping = {
            "イベント": ("tev", "イベント・お祭り"),
            "お祭り":   ("tev", "イベント・お祭り"),
            "伝統":     ("tev", "イベント・お祭り"),
            "ナイト":   ("tev", "イベント・お祭り"),
            "歴史":     ("th",  "歴史・社寺巡り"),
            "社寺":     ("th",  "歴史・社寺巡り"),
            "神社":     ("th",  "歴史・社寺巡り"),
            "体験":     ("te",  "体験・名所巡り"),
            "名所":     ("te",  "体験・名所巡り"),
            "景色":     ("te",  "体験・名所巡り"),
            "グルメ":   ("te",  "体験・名所巡り"),
            "ガイド":   ("te",  "体験・名所巡り"),
            "季節":     ("th",  "季節の花"),
            "花":       ("th",  "季節の花"),
        }
        result = []
        used = set()
        for tag in tags:
            for keyword, (cls, label) in mapping.items():
                if keyword in tag and label not in used:
                    result.append((cls, label))
                    used.add(label)
                    break
            if len(result) >= 2:
                break
        if not result:
            result = [("te", "体験・名所巡り")]
        return result

    # 催行状況バッジ判定
    def get_badge(statuses: list, dates: list = None) -> tuple:
        """最も重要なステータスのバッジを返す (class, text)"""
        if not statuses:
            return ("br", "募集中")
        types = [s["type"] for s in statuses]
        if "confirmed" in types:
            # 出発日が1日のみの場合は「催行確定」、複数の場合は「催行確定日あり」
            if dates is not None:
                valid_dates = [d for d in dates if re.search(r'\d+/\d+', d) and '～' not in d and not d.startswith('※') and '随時' not in d]
                if len(valid_dates) == 1:
                    return ("bc", "催行確定")
            return ("bc", "催行確定日あり")
        if "full" in types:
            return ("bfull", "満席")
        if "few" in types:
            # あと何席か
            for s in statuses:
                if s["type"] == "few":
                    return ("bfw", s["label"])
        return ("br", "募集中")

    # 日付表示文字列
    def format_dates(dates: list) -> str:
        if not dates:
            return "—"
        # caution行（期間表示）があればそちらを優先
        for d in dates:
            if "〜" in d or "~" in d or ("/" in d and "(" not in d):
                return d
        # 最初の3件を表示
        shown = [d for d in dates if re.search(r"\d+/\d+", d)][:3]
        text = "・".join(shown)
        if len(dates) > 3:
            text += " 他"
        return text or dates[0]

    bg_colors = ["#6b8e6b", "#7c6b4a", "#4a7c6b", "#3a2a1a"]
    cards_entries = []  # (sort_key, html) のリスト
    SKIP_KEYS = {"uma", "yokokuji_shuttle", "shojuin_sogei", "narihira_nishiyama", "momidiya", "nuigurumi2026", "nuigurumi2026-2"}

    import datetime as _dt2, re as _re2
    _today = _dt2.date.today()

    def is_all_past(tour):
        set_year_ctx(tour)
        """全日程が過去ならTrueを返す（随時催行でも期間終了なら非表示）"""
        dates = tour.get("dates", [])
        if not dates: return False
        has_jiji = any("随時" in str(d) for d in dates)
        future_found = False
        date_found = False
        for d in dates:
            if "随時" in str(d): continue
            ds = str(d)
            # 年付き「2026年11月18日」→ 月/日に正規化
            ds = _re2.sub(r'\d{4}年(\d{1,2})月(\d{1,2})日', r'\1/\2', ds)
            # 「11月18日」→ 月/日に正規化
            ds = _re2.sub(r'(\d{1,2})月(\d{1,2})日', r'\1/\2', ds)
            for m in _re2.finditer(r"(\d{1,2})/(\d{1,2})", ds):
                mo, day = int(m.group(1)), int(m.group(2))
                try:
                    dt = _dt2.date(infer_year(mo, day), mo, day)
                    date_found = True
                    if dt >= _today: future_found = True
                except: pass
            period = _re2.search(r"(\d{1,2})/(\d{1,2}).*?[～~].*(?<!\d)(\d{1,2})/(\d{1,2})", ds)  # 終了日の月を1桁だけ読まないよう(?<!\d)を付ける（例: 12/6 を 2/6 と誤読しない）
            if period:
                mo2, day2 = int(period.group(3)), int(period.group(4))
                try:
                    dt2 = _dt2.date(infer_year(mo2, day2), mo2, day2)
                    date_found = True
                    if dt2 >= _today: future_found = True
                except: pass
        # 随時催行のみで期間指定なし → 常時表示
        if has_jiji and not date_found: return False
        if not date_found: return False
        return not future_found

    for i, (key, tour) in enumerate(tours.items()):
        set_year_ctx(tour)
        if key in SKIP_KEYS:
            continue
        if is_all_past(tour):
            continue  # 全日程が過去のツアーは非表示
        set_year_ctx(tour)
        if tour.get("hidden"):
            continue  # 手動非表示フラグ
        if "募集終了" in tour.get("title", "") or "受付終了" in tour.get("title", ""):
            continue  # タイトルに【募集終了】が含まれるツアーは非表示
        if tour.get("error"):
            # エラーの場合は準備中カード
            cards_entries.append((_dt2.date(9999,12,31), f"""      <div class="tour-card" style="opacity:0.55;">
        <div class="tour-img" style="background:#b0a090;">
          <div style="padding:10px;text-align:center;">取得エラー<br><small>{tour['url']}</small></div>
          <div class="sbadge br">取得失敗</div>
        </div>
        <div class="tour-body">
          <div class="tour-title">データ取得に失敗しました</div>
          <div class="tour-date">—</div>
          <span class="btn-detail" style="background:#b0a090;cursor:default;">エラー</span>
        </div>
      </div>"""))
            continue

        title    = tour["title"]
        url      = tour["url"]
        image    = tour.get("image", "")
        price    = tour.get("price", "")
        tags     = tour.get("tags", [])
        statuses = tour.get("statuses", [])
        dates    = tour.get("dates", [])

        tag_items = get_tag_class(tags)
        badge_cls, badge_text = get_badge(statuses, dates)
        date_text = format_dates(dates)
        bg_color = bg_colors[i % len(bg_colors)]

        tag_html = "".join(
            f'<span class="ttag {cls}">{label}</span>'
            for cls, label in tag_items
        )

        img_html = ""
        if image:
            img_html = (
                f'<img src="{image}" alt="{title}" '
                f'style="position:absolute;top:0;left:0;width:100%;height:100%;object-fit:cover;object-position:50% 30%;" '
                f'onerror="this.style.display=\'none\'">'
            )

        # タグからフィルター用data属性を生成
        filter_tags = []
        for t in tags:
            if 'イベント' in t or 'お祭り' in t or '伝統' in t or 'ナイト' in t: filter_tags.append('event')
            if '体験' in t or '名所' in t or '景色' in t or 'グルメ' in t or 'ガイド' in t: filter_tags.append('exp')
            if '歴史' in t or '社寺' in t or '神社' in t:       filter_tags.append('history')
            if '季節' in t or '花' in t:                        filter_tags.append('flower')
            if '夏' in t:                                       filter_tags.append('summer')
            if '秋' in t:                                       filter_tags.append('autumn')
            if '冬' in t:                                       filter_tags.append('winter')
            if '春' in t:                                       filter_tags.append('spring')
        # タイトルからも季節を補完（タグに季節が含まれない場合のフォールバック）
        if '紅葉' in title or '秋' in title or 'もみじ' in title: filter_tags.append('autumn')
        if '夏' in title or '花火' in title or '納涼' in title:   filter_tags.append('summer')
        if '春' in title or '桜' in title or '梅' in title:       filter_tags.append('spring')
        if '冬' in title or '雪' in title:                         filter_tags.append('winter')
        data_tags = ' '.join(set(filter_tags)) or 'other'

        # レポートバッジ生成（月日だけで照合）
        report_badge = ""
        for report_key, report_val in TOUR_REPORTS.items():
            # report_keyは "2025-10-22" 形式 → 月日だけ取り出す
            rk_parts = report_key.split("-")
            if len(rk_parts) == 3:
                rk_md = f"{int(rk_parts[1])}/{int(rk_parts[2])}"
                # ツアーのdatesと照合
                for date_str in dates:
                    m = __import__('re').search(r'(\d+)/(\d+)', date_str)
                    if m and f"{int(m.group(1))}/{int(m.group(2))}" == rk_md:
                        report_badge = f' <a href="{report_val["page"]}" style="font-size:13px;text-decoration:none;vertical-align:middle;" title="当日のレポートを見る">📄</a>'
                        break
            if report_badge:
                break

        # 除外日を計算
        card_excluded = parse_excluded_dates(dates)

        # data-dates生成（カレンダーキーと同じ形式 "2026-M-D"・除外日は含めない）
        import datetime as _dt_card
        card_date_keys = set()
        for date_str in dates:
            # 期間形式（6/1～9/30）は期間内の全日付を展開
            pts = parse_date_range(date_str)
            if len(pts) == 2:
                try:
                    cur = _dt_card.date(*pts[0])
                    end = _dt_card.date(*pts[1])
                    # 曜日フィルターを抽出（「月・木・金・土・日・祝」→{0,3,4,5,6}）
                    _dow_map = {"月":0,"火":1,"水":2,"木":3,"金":4,"土":5,"日":6}
                    _allowed_dow = None
                    import re as _re_dow
                    _dow_m = _re_dow.search(r"[（(]([月火水木金土日・祝]+)[）)]", date_str)
                    if _dow_m:
                        _group = _dow_m.group(1)
                        # 単独曜日「(土)」は日付の曜日表記のみ→フィルターとして扱わない
                        # 複数曜日「（月・木・金・土・日）」のみ運行曜日フィルターとして認識
                        if '・' in _group or len([c for c in _group if c in _dow_map]) >= 2:
                            _allowed_dow = {_dow_map[c] for c in _group if c in _dow_map}
                    while cur <= end:
                        k = f"{cur.year}-{cur.month}-{cur.day}"
                        if k not in card_excluded:
                            if _allowed_dow is None or cur.weekday() in _allowed_dow:
                                card_date_keys.add(k)
                        cur += _dt_card.timedelta(days=1)
                except Exception:
                    pass
            elif len(pts) == 1:
                y, mo, d = pts[0]
                k = f"{y}-{mo}-{d}"
                if k not in card_excluded:
                    card_date_keys.add(k)
        for s in statuses:
            parsed = parse_date(s['date'])
            if parsed:
                y, mo, d = parsed
                k = f"{y}-{mo}-{d}"
                if k not in card_excluded:
                    card_date_keys.add(k)
        data_dates_attr = ','.join(sorted(card_date_keys))

        # ソートキー：最も近い未来の日付を取得
        _sort_key = _dt2.date(9999,12,30)  # デフォルトは末尾（随時催行の前）
        for _sd in statuses:
            _parsed = parse_date(_sd.get("date",""))
            if _parsed:
                _y,_m,_d = _parsed
                _dt_val = _dt2.date(_y,_m,_d)
                if _dt_val >= _today and _dt_val < _sort_key:
                    _sort_key = _dt_val
        for _dd in dates:
            import re as _re3
            for _mm in _re3.finditer(r"(\d{1,2})/(\d{1,2})", str(_dd)):
                try:
                    _dt_val = _dt2.date(infer_year(int(_mm.group(1)), int(_mm.group(2))), int(_mm.group(1)), int(_mm.group(2)))
                    if _dt_val >= _today and _dt_val < _sort_key:
                        _sort_key = _dt_val
                except: pass

        cards_entries.append((_sort_key, f"""      <div class="tour-card" data-tags="{data_tags}" data-dates="{data_dates_attr}" data-tour-id="{key}" data-tour-url="{url}">
        <div class="tour-img" style="background:{bg_color};position:relative;overflow:hidden;">
          {img_html}
          <div class="sbadge {badge_cls}" style="z-index:1;">{badge_text}</div>
          <button class="fav-btn" onclick="toggleFav(this)" title="お気に入り">♡</button>
        </div>
        <div class="tour-body">
          <div class="tour-tags">{tag_html}</div>
          <div class="tour-title">{title}{report_badge}</div>
          <div class="tour-date">{date_text}</div>
          <div class="tour-price">大人1名 {price}</div>
          <a href="{url}" target="_blank" class="btn-detail">詳細をみる</a>
        </div>
      </div>"""))

    # 随時催行ツアーのカードを追加（スクレイパーカードは除外）
    # 優先順位：期間限定随時催行（終了日近い順）→ 純粋な随時催行
    ALWAYS_ON_KEYS = ["uma", "yokokuji_shuttle", "shojuin_sogei", "narihira_nishiyama", "momidiya"]
    SKIP_KEYS = set(ALWAYS_ON_KEYS)  # 通常カードには表示しない
    for akey in ALWAYS_ON_KEYS:
        if akey not in tours:
            continue
        t = tours[akey]
        set_year_ctx(t)
        # 非表示・エラー・【募集終了】の随時催行ツアーはカードを出さない
        if t.get("hidden") or t.get("error") or any(w in t.get("title", "") for w in ("募集終了", "受付終了")):
            continue
        title = t.get("title", "")
        url   = t.get("url", "")
        img   = t.get("image", "")
        price = t.get("price", "")
        tags  = t.get("tags", [])
        tag_classes = get_tag_class(tags)
        tags_html = "".join(f'<span class="ttag {c}">{l}</span>' for c, l in tag_classes)
        data_tags = "event exp history flower summer autumn other"
        img_html = (f'<img src="{img}" alt="{title}" style="position:absolute;top:0;left:0;width:100%;height:100%;object-fit:cover;object-position:50% 30%;" onerror="this.style.display=\'none\'">') if img else ""

        # 期間限定かどうか確認（datesに期間形式があれば終了日でソート）
        _sort_always = _dt2.date(9999, 12, 31)  # 純粋な随時催行は末尾
        _date_label  = "随時催行"
        _badge_text  = "随時催行"
        for _ds in t.get("dates", []):
            _pts = parse_date_range(_ds)
            if len(_pts) == 2:
                # 期間限定随時催行：終了日でソート（9999/12/30より前）
                _end = _dt2.date(*_pts[1])
                _start = _dt2.date(*_pts[0])
                if _end >= _dt2.date.today():
                    _sort_always = _dt2.date(9999, 12, 30) - (_end - _dt2.date.today())
                    _date_label = f"{_start.month}/{_start.day}～{_end.month}/{_end.day} 期間限定"
                    _badge_text = "期間限定"
                break

        cards_entries.append((_sort_always, f"""      <div class="tour-card" data-tags="{data_tags}" data-dates="" data-tour-id="{akey}" data-tour-url="{url}">
        <div class="tour-img" style="background:#7c6b4a;position:relative;overflow:hidden;">
          {img_html}
          <div class="sbadge br" style="z-index:1;">{_badge_text}</div>
          <button class="fav-btn" onclick="toggleFav(this)" title="お気に入り">♡</button>
        </div>
        <div class="tour-body">
          <div class="tour-tags">{tags_html}</div>
          <div class="tour-title">{title}</div>
          <div class="tour-date">{_date_label}</div>
          <div class="tour-price">大人1名 {price}</div>
          <a href="{url}" target="_blank" class="btn-detail">詳細をみる</a>
        </div>
      </div>"""))

    # 日付近い順→随時催行の順にソート
    cards_entries.sort(key=lambda x: x[0])
    return "\n".join(html for _, html in cards_entries)


def build_momiji_pickup(tours: dict, max_items=None) -> str:
    """
    ヘッダー直下に表示する「季節のツアー ピックアップ」（カルーセル）のHTMLを生成する。
    PICKUP_SEASON で選んだテーマのタグが付いた、今後開催のツアーだけを開催日が近い順に並べる。
    （関数名・CSSクラス名は紅葉特集のときのまま momiji を使っています）
    """
    import datetime as _dt3, re as _re3
    _today = _dt3.date.today()
    SKIP_KEYS = {"uma", "yokokuji_shuttle", "shojuin_sogei", "narihira_nishiyama", "momidiya", "nuigurumi2026", "nuigurumi2026-2"}

    # ▼ 季節を切り替えるときは、ここを書き換えるだけでOK（"winter" / "momiji"）
    PICKUP_SEASON = "winter"
    PICKUP_THEMES = {
        "momiji": {
            "tags": {"momiji"},          # ツアー管理ツールの「🍁 紅葉ツアー」
            "exclude": {"kyotanba_kuromame"},
            "title": "🍁 紅葉のツアー ピックアップ",
            "sub": "この秋おすすめの紅葉ツアーをご紹介",
            "css": "",
        },
        "winter": {
            "tags": {"winter"},          # ツアー管理ツールの「冬のツアー」
            # 冬のピックアップに載せないツアー（タグはwinterでも外したいもの）
            "exclude": {
                "kayabuki_housui",           # 美山かやぶきの里 一斉放水（12/1限定）
                "youkoku_special_private",   # 誰もいない朝の楊谷寺（紅葉時期のツアー・最終12/2）
            },
            "title": "❄️ 冬のツアー ピックアップ",
            "sub": "これから開催の、この冬おすすめのツアーをご紹介",
            "css": " is-winter",
        },
    }
    THEME = PICKUP_THEMES[PICKUP_SEASON]
    PICKUP_TAGS = THEME["tags"]
    MOMIJI_MANUAL_EXCLUDE = THEME["exclude"]

    def _is_all_past(tour):
        set_year_ctx(tour)
        dates = tour.get("dates", [])
        if not dates:
            return False
        future_found = False
        date_found = False
        for d in dates:
            if "随時" in str(d):
                return False
            _ds = str(d)
            _ds = _re3.sub(r"\d{4}年(\d{1,2})月(\d{1,2})日", r"\1/\2", _ds)
            _ds = _re3.sub(r"(\d{1,2})月(\d{1,2})日", r"\1/\2", _ds)
            for m in _re3.finditer(r"(\d{1,2})/(\d{1,2})", _ds):
                mo, day = int(m.group(1)), int(m.group(2))
                try:
                    dt = _dt3.date(infer_year(mo, day), mo, day)
                    date_found = True
                    if dt >= _today:
                        future_found = True
                except Exception:
                    pass
        if not date_found:
            return False
        return not future_found

    def _nearest_date(tour):
        set_year_ctx(tour)
        best = _dt3.date(9999, 12, 30)
        for d in tour.get("dates", []):
            _ds = str(d)
            _ds = _re3.sub(r"\d{4}年(\d{1,2})月(\d{1,2})日", r"\1/\2", _ds)
            _ds = _re3.sub(r"(\d{1,2})月(\d{1,2})日", r"\1/\2", _ds)
            for m in _re3.finditer(r"(\d{1,2})/(\d{1,2})", _ds):
                mo, day = int(m.group(1)), int(m.group(2))
                try:
                    dt = _dt3.date(infer_year(mo, day), mo, day)
                    if dt >= _today and dt < best:
                        best = dt
                except Exception:
                    pass
        return best

    picked = []
    for key, tour in tours.items():
        set_year_ctx(tour)
        if key in SKIP_KEYS or key in MOMIJI_MANUAL_EXCLUDE:
            continue
        if tour.get("error") or tour.get("hidden"):
            continue
        title = tour.get("title", "")
        if "募集終了" in title or "受付終了" in title:
            continue
        if _is_all_past(tour):
            continue
        tags = tour.get("tags", [])
        # 選んだ季節のタグがないものは除外
        if not PICKUP_TAGS.intersection(tags):
            continue
        # 満席のツアーは除外する（ツアーカードのバッジ判定と同じロジック）
        statuses = tour.get("statuses", [])
        status_types = [s.get("type") for s in statuses]
        if "full" in status_types and "confirmed" not in status_types:
            continue
        picked.append((_nearest_date(tour), key, tour))

    if not picked:
        return ""

    picked.sort(key=lambda x: x[0])
    picked = picked[:max_items]

    cards = []
    for _, key, tour in picked:
        title = tour.get("title", "")
        url   = tour.get("url", "")
        image = tour.get("image", "")
        price = tour.get("price", "")
        img_html = f'<img src="{image}" alt="{title}" loading="lazy">' if image else ""
        cards.append(f"""      <a href="{url}" target="_blank" class="momiji-card">
        <div class="momiji-card-inner">
          <div class="momiji-card-img">{img_html}</div>
          <div class="momiji-card-body">
            <div class="momiji-card-title">{title}</div>
            <div class="momiji-card-price">{price}</div>
          </div>
        </div>
      </a>""")

    cards_html = "\n".join(cards)
    return f"""<div class="momiji-pickup{THEME['css']}" id="momiji-pickup-section">
  <div class="momiji-pickup-head">
    <span class="momiji-pickup-title">{THEME['title']}</span>
    <span class="momiji-pickup-sub">{THEME['sub']}</span>
  </div>
  <div class="momiji-carousel-wrap">
    <button class="momiji-btn momiji-btn-prev" onclick="momijiMove(-1)">&#8249;</button>
    <div class="momiji-track-outer">
      <div class="momiji-track" id="momiji-track">
{cards_html}
      </div>
    </div>
    <button class="momiji-btn momiji-btn-next" onclick="momijiMove(1)">&#8250;</button>
  </div>
  <div class="momiji-dots" id="momiji-dots"></div>
</div>"""


def build_sidebar_status(tours: dict) -> str:
    """直近の催行状況リストを生成（今日以降のみ・日付近い順）"""
    import datetime as _dt, re as _re
    today = _dt.date.today()

    def parse_date(date_str):
        try:
            m = _re.search(r"(\d+)/(\d+)", date_str)
            if not m: return None
            mo, d = int(m.group(1)), int(m.group(2))
            dt = _dt.date(infer_year(mo, d), mo, d)
            if dt < today: return None  # 過去日付は除外
            return dt
        except: return None

    entries = []
    SKIP_KEYS = {"uma", "yokokuji_shuttle", "shojuin_sogei", "narihira_nishiyama", "momidiya", "nuigurumi2026", "nuigurumi2026-2"}
    for key, tour in tours.items():
        set_year_ctx(tour)
        if key in SKIP_KEYS: continue
        if tour.get("hidden"): continue  # 手動非表示フラグ
        if tour.get("error"): continue
        title_short = tour["title"][:12] + ("…" if len(tour["title"]) > 12 else "")
        url = tour.get("url", "#")
        statuses = tour.get("statuses", [])
        if not statuses:
            entries.append((_dt.date(9999,12,31), "tour",
                f'      <a href="{url}" target="_blank" class="status-item" style="text-decoration:none;">'  
                f'<span class="sname">{title_short}</span>'
                f'<span class="stag" style="background:#2980b9;color:#fff">募集中</span></a>'))
            continue
        confirmed = [s for s in statuses if s["type"] == "confirmed"]
        full_list = [s for s in statuses if s["type"] == "full"]
        few_list  = [s for s in statuses if s["type"] == "few"]
        if confirmed:
            s = confirmed[0]; dt = parse_date(s["date"])
            if dt and dt >= today:
                entries.append((dt, "confirmed",
                    f'      <a href="{url}" target="_blank" class="status-item" style="text-decoration:none;">'
                    f'<span class="sname">{title_short} {s["date"]}</span>'
                    f'<span class="stag" style="background:#27ae60;color:#fff">催行確定</span></a>'))
        elif full_list:
            s = full_list[0]; dt = parse_date(s["date"])
            if dt and dt >= today:
                entries.append((dt, "full",
                    f'      <a href="{url}" target="_blank" class="status-item full-s" style="text-decoration:none;">'
                    f'<span class="sname">{title_short} {s["date"]}</span>'
                    f'<span class="stag" style="background:#c0392b;color:#fff">満席</span></a>'))
        elif few_list:
            s = few_list[0]; dt = parse_date(s["date"])
            if dt and dt >= today:
                entries.append((dt, "few",
                    f'      <a href="{url}" target="_blank" class="status-item" style="text-decoration:none;">'
                    f'<span class="sname">{title_short} {s["date"]}</span>'
                    f'<span class="stag" style="background:#e67e22;color:#fff">{s["label"]}</span></a>'))
    entries.sort(key=lambda x: x[0])
    return "\n".join(e[2] for e in entries[:5])

# ===== HTML テンプレート =====
HTML_TEMPLATE = """\
<!DOCTYPE html>
<html lang="ja">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>MKトラベル手帳 | MKトラベル</title>
  <!-- Google tag (gtag.js) -->
  <script async src="https://www.googletagmanager.com/gtag/js?id=G-C523Q39L5Q"></script>
  <script>
    window.dataLayer = window.dataLayer || [];
    function gtag(){{dataLayer.push(arguments);}}
    gtag('js', new Date());
    gtag('config', 'G-C523Q39L5Q');
  </script>
  <link href="https://fonts.googleapis.com/css2?family=Noto+Sans+JP:wght@400;500&display=swap" rel="stylesheet">
  <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/@tabler/icons-webfont@latest/tabler-icons.min.css">
  <style>
    *, *::before, *::after {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{ font-family: 'Noto Sans JP', sans-serif; font-size: 14px; color: #3c2e1e; background: #f5f0e8; }}
    a {{ text-decoration: none; color: inherit; }}
    .nav {{ background: #8b7355; display: flex; width: 100%; position: sticky; top: 0; z-index: 100; }}
    .nav a {{ color: #fff; text-align: center; padding: 14px 0; flex: 1; font-size: 13px; font-weight: 500; border-right: 1px solid rgba(255,255,255,0.2); transition: background 0.2s; }}
    .nav a:last-child {{ border-right: none; }}
    .nav a span {{ display: block; font-size: 11px; opacity: 0.7; margin-top: 2px; }}
    .nav a:hover {{ background: rgba(255,255,255,0.15); }}
    .hero {{ background: #faf8f5; color: #fff; padding: 28px 24px; text-align: center; position: relative; }}
    .hero h1 {{ font-size: 22px; font-weight: 500; margin-bottom: 6px; color: #fff; }}
    .hero p  {{ font-size: 14px; color: #fff; opacity: 0.9; }}
    .page-wrap {{ display: grid; grid-template-columns: 160px 1fr 260px; max-width: 1200px; margin: 0 auto; background: #fff; }}
    .blog-nav {{ background: #faf8f5; border-right: 1px solid #e0d8cc; padding: 16px 0; min-height: 100vh; }}
    .blog-nav-title {{ font-size: 13px; font-weight: 500; color: #5c4a32; padding: 0 14px 10px; border-bottom: 3px solid #8b7355; margin-bottom: 4px; display: flex; align-items: center; gap: 5px; }}
    .bnav-category {{ border-bottom: 1px solid #ede8e0; }}
    .bnav-cat-label {{ display: flex; align-items: center; justify-content: space-between; padding: 9px 14px; font-size: 12px; color: #5c4a32; font-weight: 500; cursor: pointer; }}
    .bnav-cat-label:hover {{ background: #f0ebe2; }}
    .bnav-sub a {{ display: flex; align-items: center; justify-content: space-between; padding: 6px 14px 6px 22px; font-size: 11px; color: #7c6040; cursor: pointer; }}
    .bnav-sub a:hover {{ background: #f0ebe2; color: #5c4a32; }}
    .bnav-sub a.active {{ color: #8b7355; font-weight: 500; background: #f5ede0; }}
    .new-badge {{ background: #c0392b; color: #fff; font-size: 10px; padding: 1px 6px; border-radius: 10px; font-weight: 500; }}
    /* 紅葉ツアー ピックアップ */
    .momiji-pickup {{ background: linear-gradient(180deg,#fdf6ec,#f7ede0); border: 1px solid #e6d5b8; border-radius: 12px; padding: 14px; margin: 14px auto; max-width: 1200px; }}
    .momiji-pickup-head {{ display:flex; align-items:baseline; gap:10px; flex-wrap:wrap; padding: 0 2px 10px; }}
    .momiji-pickup-title {{ font-size: 16px; font-weight: 500; color: #8b3a1e; }}
    .momiji-pickup-sub {{ font-size: 12px; color: #a07a4a; }}
    /* カルーセル：5枚同時表示・中央拡大 */
    .momiji-carousel-wrap {{ position:relative; padding:8px 40px 8px; }}
    .momiji-track-outer {{ overflow:hidden; padding:14px 0; }}   /* 拡大した中央カードと影が切れないよう上下に余白 */
    .momiji-track {{ display:flex; transition:transform 0.55s cubic-bezier(0.25,0.46,0.45,0.94); }}
    .momiji-card {{
      flex: 0 0 20%; padding: 4px;
      text-decoration:none; display:block;
      transform: scale(0.9);
      transition: transform 0.45s ease, box-shadow 0.45s ease;
      position:relative; z-index:0;
    }}
    .momiji-card.is-center {{
      transform: scale(1.08);
      z-index:1;
    }}
    .momiji-card-inner {{
      background:#fff; border:1px solid #e6d5b8; border-radius:10px;
      overflow:hidden; aspect-ratio:1; position:relative;
    }}
    .momiji-card.is-center .momiji-card-inner {{
      box-shadow: 0 6px 20px rgba(139,58,30,0.28);
    }}
    .momiji-card-img {{ width:100%; height:70%; background:#c9b28a; overflow:hidden; }}
    .momiji-card-img img {{ width:100%; height:100%; object-fit:cover; display:block; }}
    .momiji-card-body {{ padding: 6px 8px; height:30%; display:flex; flex-direction:column; justify-content:center; }}
    .momiji-card-title {{ font-size: 11px; font-weight: 500; color: #3c2e1e; line-height: 1.4;
      display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden; margin-bottom:2px; }}
    .momiji-card-price {{ font-size: 10px; color: #8b3a1e; font-weight:500; }}
    /* ドット */
    .momiji-dots {{ display:flex; justify-content:center; gap:6px; margin-top:10px; }}
    .momiji-dot {{ width:8px; height:8px; border-radius:50%; background:#d9c9b2; border:none; cursor:pointer; padding:0; transition:background 0.3s,transform 0.3s; }}
    .momiji-dot.active {{ background:#8b3a1e; transform:scale(1.3); }}
    /* 前後ボタン */
    .momiji-btn {{ position:absolute; top:50%; transform:translateY(-50%); background:rgba(139,58,30,0.82); color:#fff; border:none; border-radius:50%; width:34px; height:34px; font-size:20px; cursor:pointer; z-index:2; display:flex; align-items:center; justify-content:center; box-shadow:0 2px 8px rgba(0,0,0,0.18); }}
    .momiji-btn:hover {{ background:rgba(139,58,30,1); }}
    .momiji-btn-prev {{ left:4px; }}
    .momiji-btn-next {{ right:4px; }}
    /* 冬のツアー ピックアップ用の配色 */
    .momiji-pickup.is-winter {{ background: linear-gradient(180deg,#f3f6f9,#e8eef4); border-color: #cdd8e3; }}
    .momiji-pickup.is-winter .momiji-pickup-title {{ color: #2f4a66; }}
    .momiji-pickup.is-winter .momiji-pickup-sub {{ color: #6a8099; }}
    .momiji-pickup.is-winter .momiji-card-inner {{ border-color: #cdd8e3; }}
    .momiji-pickup.is-winter .momiji-card.is-center .momiji-card-inner {{ box-shadow: 0 6px 20px rgba(47,74,102,0.25); }}
    .momiji-pickup.is-winter .momiji-card-price {{ color: #2f4a66; }}
    .momiji-pickup.is-winter .momiji-dot.active {{ background: #2f4a66; }}
    .momiji-pickup.is-winter .momiji-btn {{ background: rgba(47,74,102,0.82); }}
    .momiji-pickup.is-winter .momiji-btn:hover {{ background: rgba(47,74,102,1); }}
    @media(max-width:700px) {{
      .momiji-card {{ flex: 0 0 33.333%; }}
      .momiji-carousel-wrap {{ padding: 8px 36px 8px; }}
      /* スマホは写真だけを表示（タイトル・料金の白地部分をカット） */
      .momiji-card-inner {{ aspect-ratio: 10 / 7; }}
      .momiji-card-img {{ height: 100%; }}
      .momiji-card-body {{ display: none; }}
    }}
    /* レポートビューワー */
    .report-viewer-overlay {{ display:none;position:fixed;inset:0;background:rgba(0,0,0,0.92);z-index:10000;align-items:center;justify-content:center;flex-direction:column; }}
    .report-viewer-overlay.show {{ display:flex; }}
    .report-viewer-img {{ max-width:90vw;max-height:70vh;object-fit:contain;border-radius:8px;display:block; }}
    .report-viewer-title {{ color:#fff;font-size:13px;margin-top:12px;text-align:center; }}
    .report-viewer-sub {{ color:rgba(255,255,255,0.6);font-size:11px;margin-top:4px;text-align:center; }}
    .report-viewer-nav {{ display:flex;align-items:center;gap:20px;margin-top:16px; }}
    .rv-btn {{ background:rgba(255,255,255,0.15);border:none;color:#fff;font-size:22px;width:44px;height:44px;border-radius:50%;cursor:pointer;display:flex;align-items:center;justify-content:center;transition:background 0.2s; }}
    .rv-btn:hover {{ background:rgba(255,255,255,0.3); }}
    .rv-btn:disabled {{ opacity:0.3;cursor:default; }}
    .rv-counter {{ color:rgba(255,255,255,0.7);font-size:12px;min-width:50px;text-align:center; }}
    .rv-page-btn {{ background:#8b7355;color:#fff;border:none;border-radius:6px;padding:8px 16px;font-size:12px;cursor:pointer;font-family:inherit; }}
    .rv-page-btn:hover {{ background:#7a6448; }}
    .rv-close {{ position:absolute;top:16px;right:20px;color:#fff;font-size:24px;cursor:pointer;background:none;border:none;line-height:1; }}
    .season-popup-overlay {{ display:none;position:fixed;inset:0;background:rgba(0,0,0,0.75);z-index:9999;align-items:center;justify-content:center; }}
    .season-popup-overlay.show {{ display:flex; }}
    .season-popup {{ background:#fff;border-radius:12px;overflow:hidden;max-width:420px;width:90%; }}
    .season-popup img {{ width:100%;height:220px;object-fit:cover;display:block; }}
    .season-popup-body {{ padding:16px; }}
    .season-popup-title {{ font-size:14px;font-weight:500;color:#3c2e1e;margin-bottom:8px; }}
    .season-popup-desc {{ font-size:12px;color:#7c6040;line-height:1.7;margin-bottom:12px; }}
    .season-popup-btn {{ display:block;text-align:center;background:#8b7355;color:#fff;border-radius:6px;padding:9px;font-size:13px;font-weight:500;margin-bottom:8px; }}
    .season-popup-btn:hover {{ background:#7a6448; }}
    .season-popup-close {{ display:block;text-align:center;font-size:12px;color:#999;cursor:pointer; }}
    .bnav-season-label {{ display:flex;align-items:center;justify-content:space-between;padding:7px 14px 7px 22px;font-size:11px;color:#7c6040;cursor:pointer;font-weight:500; }}
    .bnav-season-label:hover {{ background:#f0ebe2;color:#5c4a32; }}
    .bnav-season-label.open {{ color:#8b7355;background:#f5ede0; }}
    .bnav-season-label.open i {{ transform:rotate(90deg); }}
    .bnav-season-label i {{ transition:transform 0.2s; }}
    .bnav-season-body {{ display:none;padding:0 8px 6px; }}
    .blog-new-btn {{ margin: 14px 14px 0; background: #8b7355; color: #fff; border-radius: 6px; padding: 9px 10px; font-size: 12px; text-align: center; cursor: pointer; font-weight: 500; }}
    .blog-new-btn:hover {{ background: #7a6448; }}
    .content {{ padding: 18px; background: #fff; }}
    .breadcrumb {{ font-size: 12px; color: #999; margin-bottom: 14px; }}
    .breadcrumb span {{ color: #8b7355; }}
    .section-header {{ display: flex; align-items: center; justify-content: space-between; margin-bottom: 12px; }}
    .section-title {{ font-size: 14px; font-weight: 500; color: #5c4a32; border-left: 4px solid #8b7355; padding-left: 10px; }}
    .see-all {{ font-size: 12px; color: #8b7355; cursor: pointer; }}
    .see-all:hover {{ text-decoration: underline; }}
    .calendar-wrap {{ background: #fff; border: 1px solid #e0d8cc; border-radius: 10px; padding: 16px; margin-bottom: 20px; }}
    .cal-header {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; }}
    .cal-header h3 {{ font-size: 15px; font-weight: 500; color: #5c4a32; }}
    .cal-header button {{ background: none; border: 1px solid #c5b8a8; border-radius: 4px; padding: 4px 12px; cursor: pointer; color: #8b7355; font-size: 13px; }}
    .cal-header button:hover {{ background: #f5ede0; }}
    .cal-grid {{ display: grid; grid-template-columns: repeat(7, 1fr); gap: 3px; }}
    .cdl {{ text-align: center; font-size: 12px; color: #999; padding: 5px 0; font-weight: 500; }}
    .cdl.sun {{ color: #c0392b; }} .cdl.sat {{ color: #2980b9; }}
    .cd {{ text-align: center; font-size: 13px; padding: 4px 2px; border-radius: 5px; cursor: pointer; aspect-ratio: 1; display: flex; flex-direction: column; align-items: stretch; justify-content: center; min-height: 52px; }}
    .cd.has-tour  {{ background: #f0e8d8; color: #5c4a32; font-weight: 500; }}
    .cd.confirmed {{ background: #8b7355; color: #fff; font-weight: 500; }}
    .cd.full      {{ background: #c0392b; color: #fff; font-weight: 500; }}
    .cd.has-report {{ background: #e8f0e8; color: #2a5a3a; font-weight: 500; }}
    .cd.today     {{ outline: 3px solid #fff; outline-offset: -3px; box-shadow: 0 0 0 3px #8b7355; }}
    .cal-legend {{ display: flex; gap: 16px; margin-top: 10px; flex-wrap: wrap; }}
    .cl-item {{ display: flex; align-items: center; gap: 5px; font-size: 12px; color: #888; }}
    .cl-dot  {{ width: 14px; height: 14px; border-radius: 3px; flex-shrink: 0; }}
    .filter-tabs {{ display: flex; gap: 6px; flex-wrap: wrap; margin-bottom: 12px; }}
    .ftab {{ padding: 6px 14px; border-radius: 20px; font-size: 12px; cursor: pointer; border: 1px solid #8b7355; color: #8b7355; background: #fff; transition: all 0.15s; }}
    .ftab.active {{ background: #8b7355; color: #fff; }}
    .ftab:hover {{ background: #f5ede0; }}
    .tour-count {{ font-size: 12px; color: #999; margin-bottom: 10px; }}
    .tours-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 14px; margin-bottom: 20px; }}
    .tour-card.hidden {{ display: none; }}
    .cd.selected {{ outline: 2px solid #e8a0b0; outline-offset: -2px; }}
    .cd-paw {{ display: none; filter: sepia(1) saturate(3) hue-rotate(300deg) brightness(1.3); font-size: 26px; line-height: 1; text-align: center; }}
    .filter-note {{ font-size: 12px; color: var(--color-text-secondary, #888); background: #f5f0e8; border-radius: 6px; padding: 8px 12px; margin-bottom: 12px; display: none; scroll-margin-top: 70px; }}
    #tour-report-section {{ scroll-margin-top: 70px; }}
    .filter-note.show {{ display: block; }}
    .reset-link {{ font-size: 12px; color: #8b7355; cursor: pointer; text-decoration: underline; display: none; }}
    .tour-card {{ background: #fff; border: 1px solid #d0c4b0; border-radius: 10px; overflow: hidden; transition: box-shadow 0.2s; }}
    .tour-card:hover {{ box-shadow: 0 2px 10px rgba(139,115,85,0.15); }}
    .fav-btn {{ position:absolute;top:8px;left:8px;background:rgba(255,255,255,0.92);border:none;border-radius:999px;width:32px;height:32px;display:flex;align-items:center;justify-content:center;font-size:16px;cursor:pointer;z-index:2;box-shadow:0 2px 6px rgba(0,0,0,0.15);transition:transform 0.15s; }}
    .fav-btn:hover {{ transform:scale(1.15); }}
    .fav-btn.active {{ background:#fff0f0; }}
    .fav-panel {{ background:#fff;border:1px solid #e0c88a;border-radius:12px;padding:14px;margin-bottom:12px; }}
    .fav-panel-head {{ display:flex;align-items:center;justify-content:space-between;margin-bottom:10px; }}
    .fav-panel-title {{ font-size:13px;font-weight:500;color:#5c4a32; }}
    .fav-count {{ background:#8b7355;color:#fff;border-radius:999px;padding:1px 8px;font-size:11px;font-weight:500; }}
    .fav-empty {{ font-size:11px;color:#aaa;text-align:center;padding:10px 0; }}
    .fav-item {{ display:flex;align-items:center;justify-content:space-between;padding:7px 0;border-bottom:1px solid #f0e8dc;font-size:11px; }}
    .fav-item:last-child {{ border-bottom:none; }}
    .fav-item a {{ color:#5c4a32;font-weight:500;flex:1;line-height:1.4; }}
    .fav-item a:hover {{ text-decoration:underline; }}
    .fav-remove {{ border:none;background:none;color:#c0a888;cursor:pointer;font-size:13px;padding:0 0 0 6px;flex-shrink:0; }}
    .tour-img {{ width: 100%; height: 200px; position: relative; overflow: hidden; font-size: 13px; color: #fff; font-weight: 500; background: #1a1a1a; }}
    .sbadge {{ position: absolute; top: 6px; right: 6px; font-size: 11px; padding: 2px 10px; border-radius: 4px; font-weight: 500; }}
    .bc {{ background: #27ae60; color: #fff; }} .bfw {{ background: #e67e22; color: #fff; }}
    .bfull {{ background: #c0392b; color: #fff; }} .br {{ background: #2980b9; color: #fff; }}
    .tour-body {{ padding: 12px; }}
    .tour-tags {{ display: flex; gap: 4px; margin-bottom: 6px; flex-wrap: wrap; }}
    .ttag {{ font-size: 10px; padding: 2px 7px; border-radius: 3px; border: 1px solid; }}
    .th  {{ color: #7c5c2e; border-color: #c5a87a; background: #fdf5e8; }}
    .te  {{ color: #4a7c4a; border-color: #7ab87a; background: #e8f5e8; }}
    .tev {{ color: #6b4a7c; border-color: #b87ab8; background: #f5e8f5; }}
    .tour-title {{ font-size: 13px; font-weight: 500; color: #3c2e1e; margin-bottom: 5px; line-height: 1.45; }}
    .tour-date  {{ font-size: 12px; color: #888; margin-bottom: 3px; }}
    .tour-price {{ font-size: 13px; color: #5c4a32; font-weight: 500; margin-bottom: 8px; }}
    .btn-detail {{ display: block; text-align: center; background: #8b7355; color: #fff; border-radius: 5px; padding: 7px; font-size: 12px; cursor: pointer; font-weight: 500; transition: background 0.2s; }}
    .btn-detail:hover {{ background: #7a6448; }}
    .news-post {{ background: #fff; border: 1px solid #e0d8cc; border-radius: 8px; padding: 12px; margin-bottom: 8px; }}
    .article-modal-overlay {{ display:none;position:fixed;inset:0;background:rgba(0,0,0,0.6);z-index:9998;align-items:center;justify-content:center; }}
    .article-modal-overlay.show {{ display:flex; }}
    .article-modal {{ background:#fff;border-radius:12px;max-width:680px;width:90%;max-height:85vh;overflow-y:auto;padding:24px;position:relative; }}
    .article-modal-close {{ position:absolute;top:8px;right:10px;font-size:24px;line-height:1;padding:6px 8px;cursor:pointer;color:#999; }}
    #article-modal-content .news-meta {{ padding-right: 34px; }}  /* ✕ボタンとカテゴリが重ならないように */
    .news-body {{ display:flex; gap:14px; align-items:flex-start; }}
    .news-photo {{ flex:0 0 220px; max-width:220px; }}
    .news-photo img {{ width:100%; border-radius:6px; object-fit:cover; height:160px; }}
    .news-photos {{ display:grid; grid-template-columns:repeat(3,1fr); gap:6px; margin-top:10px; }}
    .news-photos img {{ width:100%; border-radius:6px; object-fit:cover; aspect-ratio:4/3; }}
    @media (max-width: 600px) {{
      .news-body {{ flex-direction:column; }}
      .news-photo {{ flex:none; max-width:100%; width:100%; }}
      .news-photo img {{ height:200px; width:100%; }}
    }}
    .news-meta {{ display: flex; align-items: center; gap: 8px; margin-bottom: 6px; }}
    .nav-avatar {{ width: 34px; height: 34px; border-radius: 50%; background: #8b7355; display: flex; align-items: center; justify-content: center; color: #fff; font-size: 14px; font-weight: 500; flex-shrink: 0; }}
    .news-author {{ font-size: 14px; font-weight: 500; color: #5c4a32; }}
    .news-dt {{ font-size: 13px; color: #888; }}
    .news-cat {{ margin-left: auto; font-size: 12px; padding: 3px 10px; border-radius: 10px; color: #fff; }}
    /* 記事のタイトル・本文（50〜60代でも読みやすい大きさ） */
    .news-title {{ font-size: 18px; font-weight: 500; color: #3c2e1e; line-height: 1.5; margin: 4px 0 10px; }}
    .news-text {{ font-size: 16px; color: #3c2e1e; line-height: 1.9; }}
    .news-text .map-btn {{ font-size: 14px !important; padding: 8px 16px !important; }}
    /* バックナンバー：年月ごとのプルダウン */
    .bn-month {{ display:flex; align-items:center; justify-content:space-between; padding:6px 8px 6px 14px; font-size:11px; color:#5c4a32; font-weight:500; cursor:pointer; border-radius:4px; }}
    .bn-month:hover {{ background:#f0ebe2; }}
    .bn-month.open {{ background:#f5ede0; color:#8b7355; }}
    .bn-arrow {{ display:inline-block; margin-right:4px; font-size:10px; transition:transform 0.2s; }}
    .bn-month.open .bn-arrow {{ transform:rotate(90deg); }}
    .bn-count {{ font-size:10px; color:#a08c70; font-weight:400; }}
    .bn-month-body {{ display:none; padding:2px 0 6px; }}
    .bn-month-sp {{ font-size:13px; padding:8px 10px; border-bottom:1px solid #ede8e0; border-radius:0; }}
    .bn-month-sp .bn-count {{ font-size:12px; }}
    /* 記事の写真：タップで拡大 */
    .news-photos img {{ cursor: zoom-in; }}
    @media (max-width: 600px) {{
      .article-modal {{ padding: 20px 16px; width: 94%; }}
      .news-title {{ font-size: 17px; }}
    }}
    .news-tag {{ color: #8b7355; font-size: 11px; margin-top: 4px; }}
    .photo-grid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 4px; margin-bottom: 20px; }}
    .pt {{ border-radius: 6px; aspect-ratio: 1; display: flex; align-items: center; justify-content: center; font-size: 11px; color: #fff; font-weight: 500; cursor: pointer; }}
    .p1{{ background:#6b8e6b; }} .p2{{ background:#c5a87a; }} .p3{{ background:#7c9cc5; }}
    .p4{{ background:#c57a9c; }} .p5{{ background:#7cc57a; }}
    .p-upload {{ background: #f5f0e8; border: 2px dashed #c5b8a8; border-radius: 6px; aspect-ratio: 1; display: flex; flex-direction: column; align-items: center; justify-content: center; cursor: pointer; gap: 4px; }}
    .p-upload:hover {{ background: #ede5d8; }}
    .p-upload i {{ font-size: 22px; color: #8b7355; }}
    .p-upload span {{ font-size: 11px; color: #8b7355; }}
    .sidebar {{ padding: 16px; border-left: 1px solid #e0d8cc; background: #faf8f5; }}
    .sb-block {{ background: #fff; border: 1px solid #e0d8cc; border-radius: 8px; padding: 12px; margin-bottom: 12px; }}
    .sb-title {{ font-size: 13px; font-weight: 500; color: #5c4a32; border-bottom: 1px solid #e0d8cc; padding-bottom: 6px; margin-bottom: 10px; }}
    .status-item {{ display: flex; justify-content: space-between; align-items: center; padding: 6px 8px; background: #faf8f5; border-radius: 4px; margin-bottom: 5px; border-left: 3px solid #8b7355; }}
    .status-item.full-s {{ border-left-color: #c0392b; }}
    .status-item.cancel-s {{ border-left-color: #95a5a6; }}
    .sname {{ color: #3c2e1e; font-weight: 500; flex: 1; margin-right: 6px; font-size: 11px; line-height: 1.3; }}
    .stag {{ font-size: 10px; padding: 2px 7px; border-radius: 3px; font-weight: 500; white-space: nowrap; }}
    .sns-btn {{ display: flex; align-items: center; gap: 8px; padding: 8px 10px; border-radius: 6px; font-size: 12px; font-weight: 500; cursor: pointer; border: 1px solid #e0d8cc; color: #3c2e1e; background: #fff; margin-bottom: 6px; width: 100%; transition: opacity 0.2s; }}
    .sns-btn:hover {{ opacity: 0.85; }}
    .sns-line {{ background: #06c755; color: #fff; border-color: #06c755; }}
    .sns-x {{ background: #000; color: #fff; border-color: #000; }}
    .sns-insta {{ background: #e1306c; color: #fff; border-color: #e1306c; }}
    .sns-youtube {{ background: #ff0000; color: #fff; border-color: #ff0000; }}
    .past-item {{ font-size: 13px; color: #8b7355; cursor: pointer; padding: 6px 0; border-bottom: 1px solid #f0e8d8; }}
    .past-item:last-child {{ border-bottom: none; }}
    .login-btn {{ background: #8b7355; color: #fff; text-align: center; padding: 8px; border-radius: 6px; font-size: 12px; cursor: pointer; margin-top: 8px; font-weight: 500; }}
    .login-btn:hover {{ background: #7a6448; }}
    .updated-note {{ font-size: 11px; color: #aaa; text-align: right; padding: 4px 18px; background: #fff; }}
    .sp-tabs {{ display:none; }}
    .sp-panel {{ display:none; }}
    @media (max-width: 900px) {{
      .sp-tabs {{
        display:flex;
        background:#faf8f5;
        border-bottom:2px solid #e0d8cc;
        position:sticky;top:0;z-index:99;
        overflow-x:auto;
      }}
      .sp-tab {{
        flex:1;min-width:80px;padding:10px 6px;text-align:center;font-size:12px;
        color:#8b7355;font-weight:500;cursor:pointer;white-space:nowrap;
        border-bottom:3px solid transparent;
      }}
      .sp-tab.active {{ border-bottom-color:#8b7355;color:#5c4a32; }}
      .sp-panel {{ display:none;background:#faf8f5;border-bottom:1px solid #e0d8cc;padding:12px 16px; }}
      .sp-panel.active {{ display:block; }}
      .sp-panel .bnav-sub {{ display:block; }}
      .sp-panel .bnav-cat-label {{ display:none; }}
      .sp-panel .bnav-season-body {{ display:none; }}
    }}
    @media (max-width: 900px) {{
      .page-wrap {{ grid-template-columns: 1fr; }}
      .blog-nav {{ display: none; }}
      .sidebar {{ border-left: none; border-top: 1px solid #e0d8cc; }}
      .tours-grid {{ grid-template-columns: 1fr 1fr; }}
    }}
    @media (max-width: 600px) {{
      .tours-grid {{ grid-template-columns: 1fr; }}
      .nav a span {{ display: none; }}
    }}
  </style>
</head>
<body>



<div class="hero" id="hero-section">
  <div style="position:absolute;inset:0;overflow:hidden;">
    <img src="https://raw.githubusercontent.com/MKtraveltour/mktraveltour/main/hero-bg.png"
         alt="ヒーロー背景"
         style="width:100%;height:100%;object-fit:cover;opacity:0.15;">
  </div>
  <div style="position:relative;z-index:1;">
    <img src="https://raw.githubusercontent.com/MKtraveltour/mktraveltour/main/logoblack.png" alt="MKグループ" style="height:40px;margin-bottom:8px;">
    <h1 style="color:#8b7355;">旅とも手帳</h1>
    <p style="color:#8b7355;">ＭＫが案内する、ここだけの京都</p>
  </div>
</div>

{momiji_pickup_html}

<!-- スマホ用タブナビ -->
<div class="sp-tabs" id="sp-tabs">
  <div class="sp-tab active" onclick="spTab('diary', this)">📔 造成日記</div>
  <div class="sp-tab" onclick="spTab('season', this)">🌸 季節・テーマ</div>
  <div class="sp-tab" onclick="spTab('past', this)">📁 過去のツアー</div>
</div>
<div class="sp-panel active" id="sp-diary">
  <div style="font-size:13px;color:#5c4a32;padding:6px 0 4px;font-weight:500;cursor:pointer;display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid #ede8e0;" onclick="var b=this.nextElementSibling;b.style.display=b.style.display==='none'?'block':'none';">すべて<span style="font-size:10px;color:#8b7355;">▼</span></div>
  <div style="display:none;padding:4px 0 6px;">
    {all_articles_nav_sp}
  </div>
  <div style="font-size:13px;color:#5c4a32;padding:6px 0 4px;font-weight:500;cursor:pointer;display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid #ede8e0;" onclick="var b=this.nextElementSibling;b.style.display=b.style.display==='none'?'block':'none';">New！<span style="font-size:10px;color:#8b7355;">▼</span></div>
  <div style="display:none;padding:4px 0 6px;">
    {new_articles_nav_sp}
  </div>
  <div style="font-size:13px;color:#5c4a32;padding:6px 0 4px;font-weight:500;cursor:pointer;display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid #ede8e0;" onclick="var b=this.nextElementSibling;b.style.display=b.style.display==='none'?'block':'none';">企画のたまご<span style="font-size:10px;color:#8b7355;">▼</span></div>
  <div style="display:none;padding:4px 0 6px;">
    {tamago_links_sp}
  </div>
  <div style="font-size:13px;color:#5c4a32;padding:6px 0 4px;font-weight:500;cursor:pointer;display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid #ede8e0;" onclick="var b=this.nextElementSibling;b.style.display=b.style.display==='none'?'block':'none';">進捗報告<span style="font-size:10px;color:#8b7355;">▼</span></div>
  <div style="display:none;padding:4px 0 6px;">
    {report_links_sp}
  </div>
  <div style="font-size:13px;color:#5c4a32;padding:6px 0 4px;font-weight:500;cursor:pointer;display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid #ede8e0;" onclick="var b=this.nextElementSibling;b.style.display=b.style.display==='none'?'block':'none';">完成！<span style="font-size:10px;color:#8b7355;">▼</span></div>
  <div style="display:none;padding:4px 0 6px;">
    {done_links_sp}
  </div>
  <div style="font-size:13px;color:#5c4a32;padding:6px 0 4px;font-weight:500;cursor:pointer;display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid #ede8e0;" onclick="var b=this.nextElementSibling;b.style.display=b.style.display==='none'?'block':'none';">ツアーレポート<span style="font-size:10px;color:#8b7355;">▼</span></div>
  <div style="display:none;padding:4px 0 6px;">
  {tour_report_nav_sp_html}
  </div>
  <div style="font-size:13px;color:#5c4a32;padding:6px 0 4px;font-weight:500;cursor:pointer;display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid #ede8e0;" onclick="var b=this.nextElementSibling;b.style.display=b.style.display==='none'?'block':'none';">バックナンバー<span style="font-size:10px;color:#8b7355;">▼</span></div>
  <div style="display:none;padding:4px 0 6px;">
    {backnumber_links_sp}
  </div>
</div>
<div class="sp-panel" id="sp-season">
{sp_season_html}
</div>
<div class="sp-panel" id="sp-past">
  <a href="https://www.mk-group.co.jp/mktravel/list_008" target="_blank" style="display:block;padding:6px 0;font-size:13px;color:#5c4a32;">📁 2026年</a>
  <a href="https://www.mk-group.co.jp/mktravel/list_008_2025" target="_blank" style="display:block;padding:6px 0;font-size:13px;color:#5c4a32;">📁 2025年</a>
  <a href="https://www.mk-group.co.jp/mktravel/list_008_2024" target="_blank" style="display:block;padding:6px 0;font-size:13px;color:#5c4a32;">📁 2024年</a>
</div>

<p class="updated-note">最終更新: {updated_at}</p>

<div class="page-wrap">

  <!-- 左：ブログナビ -->
  <aside class="blog-nav">
    <div class="blog-nav-title"><i class="ti ti-notebook"></i>ツアー日記</div>
    <div class="bnav-category">
      <div class="bnav-cat-label">造成日記</div>
      <div class="bnav-sub">
        <div class="bnav-season-label" onclick="toggleSeason(this)" id="all-label">
          <span style="display:flex;align-items:center;gap:4px;"><i class="ti ti-chevron-right" style="font-size:11px;"></i>すべて</span>
        </div>
        <div class="bnav-season-body" id="all-articles-body">
          {all_articles_nav}
        </div>
        <div class="bnav-season-label" onclick="toggleSeason(this)" id="new-label">
          <span style="display:flex;align-items:center;gap:4px;"><i class="ti ti-chevron-right" style="font-size:11px;"></i>New！</span>

        </div>
        <div class="bnav-season-body" id="new-articles-body">
          {new_articles_nav}
        </div>
        <div class="bnav-season-label" onclick="toggleSeason(this)" id="tamago-label">
          <span style="display:flex;align-items:center;gap:4px;"><i class="ti ti-chevron-right" style="font-size:11px;"></i>企画のたまご</span>
        </div>
        <div class="bnav-season-body" id="tamago-articles-body">
          {tamago_links}
        </div>
        <div class="bnav-season-label" onclick="toggleSeason(this)" id="report-label">
          <span style="display:flex;align-items:center;gap:4px;"><i class="ti ti-chevron-right" style="font-size:11px;"></i>進捗報告</span>
        </div>
        <div class="bnav-season-body" id="report-articles-body">
          {report_links}
        </div>
        <div class="bnav-season-label" onclick="toggleSeason(this)" id="done-label">
          <span style="display:flex;align-items:center;gap:4px;"><i class="ti ti-chevron-right" style="font-size:11px;"></i>完成！</span>
        </div>
        <div class="bnav-season-body" id="done-articles-body">
          {done_links}
        </div>
        <div class="bnav-season-label" onclick="toggleSeason(this)" id="tour-report-label">
          <span style="display:flex;align-items:center;gap:4px;"><i class="ti ti-chevron-right" style="font-size:11px;"></i>ツアーレポート</span>
        </div>
        <div class="bnav-season-body" id="tour-report-nav-body">
          {tour_report_nav_html}
        </div>
        <div class="bnav-season-label" onclick="toggleSeason(this)" id="backnumber-label">
          <span style="display:flex;align-items:center;gap:4px;"><i class="ti ti-chevron-right" style="font-size:11px;"></i>バックナンバー</span>
        </div>
        <div class="bnav-season-body" id="backnumber-articles-body">
          {backnumber_links}
        </div>
      </div>
    </div>
    <div class="bnav-category">
      <div class="bnav-cat-label">季節・テーマ</div>
      <div class="bnav-sub" style="padding:4px 0;">
        {left_season_html}
      </div>
    </div>

    <div class="bnav-category" style="border-bottom:none">
      <div class="bnav-cat-label">過去のツアー</div>
      <div class="bnav-sub">
        <a href="https://www.mk-group.co.jp/mktravel/list_008" target="_blank"><i class="ti ti-chevron-right"></i>📁 2026年</a>
        <a href="https://www.mk-group.co.jp/mktravel/list_008_2025" target="_blank"><i class="ti ti-chevron-right"></i>📁 2025年</a>
        <a href="https://www.mk-group.co.jp/mktravel/list_008_2024" target="_blank"><i class="ti ti-chevron-right"></i>📁 2024年</a>
      </div>
    </div>

  </aside>

  <!-- 中央：メインコンテンツ -->
  <main class="content">
    <!-- 造成日記 -->
    <div id="article-section" style="margin-bottom:16px;display:none;">
      <div class="section-header">
        <div class="section-title">
          <i class="ti ti-notebook" style="font-size:14px;vertical-align:-2px;margin-right:5px;"></i>
          ツアー日記 / 担当者からのお知らせ
        </div>
      </div>
      {articles_html}
    </div>

    <!-- カレンダー -->
    <div class="calendar-wrap">
      <div class="cal-header">
        <button onclick="calMove(-1)">&lt;</button>
        <h3>
          <i class="ti ti-calendar" style="font-size:15px;vertical-align:-2px;margin-right:5px;"></i>
          <span id="cal-month-label" style="font-size:15px;">読み込み中...</span>
        </h3>
        <button onclick="calMove(1)">&gt;</button>
      </div>
      <div id="cal-grid-area" style="display:grid;grid-template-columns:repeat(7,1fr);gap:3px;"></div>
      <div class="cal-legend" style="margin-top:10px;">
        <div class="cl-item"><div class="cl-dot" style="background:#f0e8d8;border:1px solid #c5b8a8;"></div>ツアーあり</div>
        <div class="cl-item"><div class="cl-dot" style="background:#8b7355;"></div>催行確定</div>
        <div class="cl-item"><div class="cl-dot" style="background:#c0392b;"></div>満席</div>
        <div class="cl-item"><div class="cl-dot" style="background:#e8f0e8;border:1px solid #a8c5a8;"></div>📷 催行済レポートあり</div>
        <div class="cl-item"><div class="cl-dot" style="outline:2px solid #8b7355;outline-offset:-1px;"></div>本日</div>
      </div>
      <div style="margin-top:8px;font-size:11px;color:#999;display:flex;gap:12px;flex-wrap:wrap;align-items:center;">
        <span style="font-weight:500;color:#888;">絵文字：</span>
        <span>🎇 お祭り・イベント</span>
        <span>🌸 季節の花</span>
        <span>🏯 歴史・社寺巡り</span>
        <span>💜 体験・名所めぐり</span>
      </div>
      <p style="font-size:11px;color:#999;margin-top:6px;">※色付き日付をクリックするとツアー詳細ページを開きます</p>
      <!-- 直近の催行状況（カレンダー下） -->
      <div style="margin-top:14px;border-top:1px solid #e0d8cc;padding-top:12px;">
        <div style="font-size:13px;font-weight:500;color:#5c4a32;margin-bottom:8px;"><i class="ti ti-list-check" style="font-size:13px;vertical-align:-2px;margin-right:4px;"></i>直近の催行状況</div>
        {sidebar_status}
      </div>
    </div>

    <!-- 募集中ツアー -->
    <span id="tours-anchor"></span>
    <div class="section-header">
      <div class="section-title">募集中のツアー</div>
      <div style="display:flex;align-items:center;gap:10px;">
        <span class="reset-link" id="tour-reset" onclick="tourReset()">すべて表示 ×</span>
        <a href="https://travel.mk-group.co.jp/tourkyoto/" target="_blank" class="see-all">すべて見る →</a>
      </div>
    </div>
    <div class="filter-note" id="tour-filter-note"></div>
    <div class="filter-tabs">
      <div class="ftab active" onclick="tourFilter('all', this)">すべて</div>
      <div class="ftab" onclick="tourFilter('event', this)">イベント・お祭り</div>
      <div class="ftab" onclick="tourFilter('exp', this)">体験・名所巡り</div>
      <div class="ftab" onclick="tourFilter('history', this)">歴史・社寺巡り</div>
      <div class="ftab" onclick="tourFilter('flower', this)">季節の花</div>
      <div class="ftab" onclick="tourFilter('summer', this)">夏のツアー</div>
      <div class="ftab" onclick="tourFilter('autumn', this)">秋のツアー</div>
      <div class="ftab" onclick="tourFilter('winter', this)">冬のツアー</div>
      <div class="ftab" onclick="tourFilter('spring', this)">春のツアー</div>
    </div>
    <div class="filter-tabs" style="margin-top:-4px;">
      <div class="ftab" onclick="tourFilterStatus('confirmed', this)">✅ 催行確定</div>
      <div class="ftab" onclick="tourFilterStatus('full', this)">🈵 満席</div>
      <div class="ftab" onclick="tourFilterStatus('recruiting', this)">📢 募集中</div>
    </div>
    <div class="tour-count" id="tour-count"></div>
    <div class="tours-grid" id="tours-grid">
{tour_cards}
    </div>
    <!-- ツアーレポートセクション（カレンダー日付クリック時に表示） -->
    <div id="tour-report-section" style="display:none;margin-top:16px;">
      <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:10px;">
        <div class="section-title">
          <i class="ti ti-camera" style="font-size:14px;vertical-align:-2px;margin-right:5px;"></i>
          当日の様子
        </div>
        <a id="tour-report-link" href="#" class="see-all">すべて見る →</a>
      </div>
      <div id="tour-report-photos" style="display:grid;grid-template-columns:repeat(3,1fr);gap:6px;margin-bottom:16px;"></div>
    </div>





    <!-- 当日の様子 -->
    <div class="section-header" style="margin-top:16px">
      <div class="section-title"><i class="ti ti-camera" style="font-size:14px;vertical-align:-2px;margin-right:5px;"></i>当日の様子</div>
    </div>
    <div class="photo-grid">
      {photo_grid_html}
    </div>
  </main>

  <!-- 右サイドバー -->
  <aside class="sidebar">
    <div class="sb-block">
      <div class="sb-title">SNS</div>
      <a href="https://page.line.me/620mozlm?openQrModal=true" target="_blank" class="sns-btn sns-line"><i class="ti ti-message-circle" style="font-size:15px"></i>LINE 友だち追加</a>
      <a href="https://x.com/mk_ryokou" target="_blank" class="sns-btn sns-x"><i class="ti ti-brand-x" style="font-size:15px"></i>X（ツアー担当）</a>
      <a href="https://www.instagram.com/mktravel.jp/" target="_blank" class="sns-btn sns-insta"><i class="ti ti-brand-instagram" style="font-size:15px"></i>Instagram</a>
      <a href="https://www.youtube.com/c/MKofficial_ch" target="_blank" class="sns-btn sns-youtube"><i class="ti ti-brand-youtube" style="font-size:15px"></i>YouTube</a>
    </div>

    <div class="sb-block fav-panel">
      <div class="fav-panel-head">
        <span class="fav-panel-title">♡ お気に入り</span>
        <span class="fav-count" id="fav-count">0</span>
      </div>
      <div id="fav-list"><p class="fav-empty">ツアーカードの ♡ を押して保存</p></div>
    </div>
    <div class="sb-block" style="background:#fdf5e8;border-color:#e0c88a">
      <div style="font-size:12px;font-weight:500;color:#5c4a32;margin-bottom:5px">マイページ</div>
      <div style="font-size:12px;color:#7c5c2e;margin-bottom:8px">予約確認・お気に入り管理</div>
      <a href="https://www.mk-group.co.jp/mktravel/mypage" target="_blank" class="login-btn">ログイン</a>
    </div>

    <!-- 会社情報 -->
    <div class="sb-block" style="margin-top:4px;">
      <div class="sb-title">MKトラベル</div>
      <p style="font-size:11px;color:#7c5c2e;line-height:1.8;margin-bottom:10px;">
        京都発のご旅行はMKタクシーの旅行部門MKトラベルにご相談ください
      </p>
      <hr style="border:none;border-top:0.5px solid #e0d8cc;margin-bottom:10px;">
      <p style="font-size:11px;color:#999;line-height:1.8;margin-bottom:10px;">
        京都府知事登録第2-288<br>
        総合旅行業務取扱管理者<br>
        竹内雅哉
      </p>
      <a href="https://mk-group-form.spiral-site.com/mktravel_form" target="_blank"
         style="display:block;font-size:12px;font-weight:500;color:#5c4a32;margin-bottom:6px;">お問い合わせはこちら</a>
      <a href="https://www.mk-group.co.jp/mktravel/faq" target="_blank"
         style="display:block;font-size:12px;color:#5c4a32;margin-bottom:12px;">よくある質問はこちら</a>
      <hr style="border:none;border-top:0.5px solid #e0d8cc;margin-bottom:10px;">
      <a href="https://travel.mk-group.co.jp/tour-kiyaku/" target="_blank"
         style="display:block;font-size:11px;color:#8b7355;margin-bottom:5px;">募集型企画旅行規約</a>
      <a href="https://www.mk-group.co.jp/mktravel/tokusyo" target="_blank"
         style="display:block;font-size:11px;color:#8b7355;margin-bottom:5px;">特定商取引法に基づく表記</a>
      <a href="https://www.mk-group.co.jp/mktravel/pdf/ryokin.pdf" target="_blank"
         style="display:block;font-size:11px;color:#8b7355;margin-bottom:5px;">旅行業務取扱料金表</a>
      <a href="https://www.mk-group.co.jp/privacy/" target="_blank"
         style="display:block;font-size:11px;color:#8b7355;">プライバシーポリシー</a>
    </div>
  </aside>

</div><!-- /.page-wrap -->

<!-- レポートビューワー -->
<div class="report-viewer-overlay" id="report-viewer-overlay" onclick="closeReportViewer(event)">
  <button class="rv-close" onclick="closeReportViewer()">✕</button>
  <img class="report-viewer-img" id="rv-img" src="" alt="">
  <div class="report-viewer-title" id="rv-title"></div>
  <div class="report-viewer-sub" id="rv-sub"></div>
  <div class="report-viewer-nav">
    <button class="rv-btn" id="rv-prev" onclick="reportViewerMove(-1)">&#8249;</button>
    <span class="rv-counter" id="rv-counter"></span>
    <button class="rv-btn" id="rv-next" onclick="reportViewerMove(1)">&#8250;</button>
  </div>
  <button class="rv-page-btn" id="rv-page-btn" onclick="reportViewerGoPage()" style="margin-top:12px;">📄 レポートページを見る</button>
</div>

<!-- 記事モーダル -->
<div class="article-modal-overlay" id="article-modal-overlay" onclick="closeArticleModal()">
  <div class="article-modal" onclick="event.stopPropagation()">
    <span class="article-modal-close" onclick="closeArticleModal()">✕</span>
    <div id="article-modal-content"></div>
  </div>
</div>

<!-- 季節テーマ ポップアップ -->
<div class="season-popup-overlay" id="season-popup-overlay" onclick="closeSeasonPopup()">
  <div class="season-popup" onclick="event.stopPropagation()">
    <img id="sp-img" src="" alt="">
    <div class="season-popup-body">
      <div class="season-popup-title" id="sp-title"></div>
      <div id="sp-date" style="display:none;font-size:11px;color:#8b7355;margin-bottom:8px;background:#fdf5e8;padding:4px 8px;border-radius:4px;display:inline-block;"></div>
      <div class="season-popup-desc" id="sp-desc" style="margin-top:8px;"></div>
      <div id="sp-btn-wrap"></div>
      <span class="season-popup-close" onclick="closeSeasonPopup()">閉じる ×</span>
    </div>
  </div>
</div>

<script>
  // ===== レポートポップアップデータ =====
  var REPORT_POPUP = {report_popup_js};
  var _rvKey = null, _rvIdx = 0;

  function openReportPopup(rid, idx) {{
    var d = REPORT_POPUP[rid];
    if (!d || !d.photos || d.photos.length === 0) {{
      // 写真なしの場合はページに直接遷移
      if (d && d.page && d.page !== '#') window.location.href = d.page;
      return;
    }}
    _rvKey = rid;
    _rvIdx = idx || 0;
    _updateReportViewer();
    document.getElementById('report-viewer-overlay').classList.add('show');
    document.body.style.overflow = 'hidden';
  }}

  function _updateReportViewer() {{
    var d = REPORT_POPUP[_rvKey];
    var photos = d.photos;
    document.getElementById('rv-img').src = photos[_rvIdx];
    document.getElementById('rv-img').alt = d.title;
    document.getElementById('rv-title').textContent = d.title;
    var sub = [];
    if (d.catch) sub.push(d.catch);
    if (d.shot_date) sub.push(d.shot_date);
    document.getElementById('rv-sub').textContent = sub.join('　');
    document.getElementById('rv-counter').textContent = (_rvIdx + 1) + ' / ' + photos.length;
    document.getElementById('rv-prev').disabled = (_rvIdx === 0);
    document.getElementById('rv-next').disabled = (_rvIdx === photos.length - 1);
    var pageBtn = document.getElementById('rv-page-btn');
    if (d.page && d.page !== '#') {{
      pageBtn.style.display = 'inline-block';
    }} else {{
      pageBtn.style.display = 'none';
    }}
  }}

  function reportViewerMove(delta) {{
    var d = REPORT_POPUP[_rvKey];
    if (!d) return;
    _rvIdx = Math.max(0, Math.min(d.photos.length - 1, _rvIdx + delta));
    _updateReportViewer();
  }}

  function reportViewerGoPage() {{
    var d = REPORT_POPUP[_rvKey];
    if (d && d.page && d.page !== '#') window.location.href = d.page;
  }}

  function closeReportViewer(e) {{
    if (e && e.target !== document.getElementById('report-viewer-overlay') && e.type === 'click') {{
      if (!e.target.classList.contains('report-viewer-overlay')) return;
    }}
    document.getElementById('report-viewer-overlay').classList.remove('show');
    // 記事のポップアップから開いた場合は、記事のポップアップを開いたままにする
    var am = document.getElementById('article-modal-overlay');
    document.body.style.overflow = (am && am.classList.contains('show')) ? 'hidden' : '';
    _rvKey = null;
  }}

  // ===== 記事の写真をタップで拡大（レポートビューワーを使う） =====
  document.addEventListener('click', function(e) {{
    var img = e.target;
    if (!img || img.tagName !== 'IMG') return;
    var grid = img.closest('#article-modal-content .news-photos');
    if (!grid) return;
    var imgs = Array.prototype.slice.call(grid.querySelectorAll('img'));
    var post = grid.closest('.news-post');
    var titleEl = post ? post.querySelector('.news-title') : null;
    var dateEl  = post ? post.querySelector('.news-dt') : null;
    REPORT_POPUP['__article'] = {{
      title: titleEl ? titleEl.textContent : (img.alt || ''),
      page: '',
      photos: imgs.map(function(i) {{ return i.src; }}),
      catch: '',
      shot_date: dateEl ? dateEl.textContent : ''
    }};
    openReportPopup('__article', Math.max(0, imgs.indexOf(img)));
  }}, true);  // 記事ポップアップ側でクリックの伝わりを止めているため、先に受け取る（capture）

  // キーボード操作対応
  document.addEventListener('keydown', function(e) {{
    if (!document.getElementById('report-viewer-overlay').classList.contains('show')) return;
    if (e.key === 'ArrowLeft') reportViewerMove(-1);
    if (e.key === 'ArrowRight') reportViewerMove(1);
    if (e.key === 'Escape') closeReportViewer();
  }});

  // ===== ツアーレポートデータ =====
  var TOUR_REPORTS = {tour_reports_js};

  // ===== 季節テーマ ポップアップ =====
  var SEASON_DATA = {season_data_js};

  function openSeasonPopup(key) {{
    var d = SEASON_DATA[key];
    if (!d) return;
    document.getElementById('sp-img').src = d.img;
    document.getElementById('sp-title').textContent = d.title;
    var dateEl = document.getElementById('sp-date');
    if (d.date) {{ dateEl.textContent = d.date; dateEl.style.display = 'inline-block'; }}
    else {{ dateEl.style.display = 'none'; }}
    document.getElementById('sp-desc').textContent = d.desc;
    var btnWrap = document.getElementById('sp-btn-wrap');
    btnWrap.innerHTML = '';
    if (d.links) {{
      d.links.forEach(function(l) {{
        var a = document.createElement('a');
        a.href = l.url;
        a.textContent = l.label;
        a.target = '_blank';
        a.className = 'season-popup-btn';
        a.style.marginBottom = '6px';
        btnWrap.appendChild(a);
      }});
    }} else {{
      var a = document.createElement('a');
      a.href = d.url;
      a.textContent = d.label;
      a.target = '_blank';
      a.className = 'season-popup-btn';
      btnWrap.appendChild(a);
    }}
    document.getElementById('season-popup-overlay').classList.add('show');
  }}
  function closeSeasonPopup() {{
    document.getElementById('season-popup-overlay').classList.remove('show');
  }}

  // ツアーバナークリックで季節テーマポップアップと同じ形式で表示
  function openTourBanner(el) {{
    var url   = el.getAttribute('data-url');
    var title = el.getAttribute('data-title');
    var img   = el.getAttribute('data-img');
    document.getElementById('sp-img').src = img || '';
    document.getElementById('sp-img').style.display = img ? 'block' : 'none';
    document.getElementById('sp-title').textContent = title;
    var dateEl = document.getElementById('sp-date');
    if (dateEl) dateEl.style.display = 'none';
    document.getElementById('sp-desc').textContent = '';
    var btnWrap = document.getElementById('sp-btn-wrap');
    btnWrap.innerHTML = '';
    var a = document.createElement('a');
    a.href = url;
    a.textContent = '詳細をみる →';
    a.target = '_blank';
    a.className = 'season-popup-btn';
    btnWrap.appendChild(a);
    document.getElementById('season-popup-overlay').classList.add('show');
  }}

  function spTab(id, el) {{
    document.querySelectorAll('.sp-tab').forEach(function(t) {{ t.classList.remove('active'); }});
    document.querySelectorAll('.sp-panel').forEach(function(p) {{ p.classList.remove('active'); }});
    el.classList.add('active');
    var panel = document.getElementById('sp-' + id);
    if (panel) panel.classList.toggle('active');
  }}
  function closeSp() {{
    document.querySelectorAll('.sp-panel').forEach(function(p) {{ p.classList.remove('active'); }});
    document.querySelectorAll('.sp-tab').forEach(function(t) {{ t.classList.remove('active'); }});
  }}

  function toggleSection(el) {{
    var sub = el.nextElementSibling;
    var icon = el.querySelector('i');
    if (sub.style.display === 'none' || sub.style.display === '') {{
      sub.style.display = 'block';
      if (icon) icon.style.transform = 'rotate(180deg)';
    }} else {{
      sub.style.display = 'none';
      if (icon) icon.style.transform = '';
    }}
  }}

  function tourFilterStatus(status, el) {{
    var cards = document.querySelectorAll('.tour-card');
    var tabs = document.querySelectorAll('.ftab');
    var count = 0;
    tabs.forEach(function(t) {{ t.classList.remove('active'); }});
    if (el) el.classList.add('active');
    cards.forEach(function(c) {{
      var badge = c.querySelector('.sbadge');
      var badgeText = badge ? badge.textContent : '';
      var show = false;
      if (status === 'confirmed') show = badgeText.indexOf('催行確定') !== -1;
      else if (status === 'full') show = badgeText === '満席';
      else if (status === 'recruiting') show = badgeText === '募集中';
      if (show) {{ c.classList.remove('hidden'); count++; }}
      else {{ c.classList.add('hidden'); }}
    }});
    var note = document.getElementById('tour-count');
    if (note) note.textContent = count + '件のツアーを表示中';
  }}

  function scrollToArticle(id) {{
    var el = document.getElementById('article-' + id);
    if (!el) return;
    // モーダルで表示
    var content = el.cloneNode(true);
    content.style.display = 'block';
    content.style.border = 'none';
    content.style.padding = '0';
    content.style.marginBottom = '0';
    var modal = document.getElementById('article-modal-content');
    modal.innerHTML = '';
    modal.appendChild(content);
    document.getElementById('article-modal-overlay').classList.add('show');
    document.body.style.overflow = 'hidden';
  }}

  function closeArticleModal() {{
    document.getElementById('article-modal-overlay').classList.remove('show');
    document.body.style.overflow = '';
    var a = document.getElementById('ss-modal-audio');
    if (a) {{ a.pause(); a.remove(); }}
  }}

  function startSlideshow(aid, photos, audioUrl, audioLabel) {{
    if (!photos || photos.length === 0) return;
    var existing = document.getElementById('ss-modal-audio');
    if (existing) {{ existing.pause(); existing.remove(); }}
    // モーダル内のwrap要素を優先して探す
    var modal = document.getElementById('article-modal-content');
    var wrap = modal ? modal.querySelector('[id="ss-wrap-' + aid + '"]') : null;
    if (!wrap) wrap = document.getElementById('ss-wrap-' + aid);
    var ssHtml = '<div style="border-radius:10px;overflow:hidden;position:relative;background:#111;height:280px;margin-bottom:12px;" id="ss-modal-inner">';
    photos.forEach(function(p, i) {{
      ssHtml += '<div class="ss-slide' + (i===0?' active':'') + '" style="position:absolute;inset:0;opacity:'+(i===0?'1':'0')+';transition:opacity 2s ease;background-size:cover;background-position:center;background-image:url(' + p + ');"></div>';
    }}); // ← ここに }});
    ssHtml += '<div style="position:absolute;inset:0;background:linear-gradient(to bottom,rgba(0,0,0,0.05),rgba(0,0,0,0.4));"></div>';
    ssHtml += '<div style="position:absolute;top:10px;right:10px;display:flex;align-items:center;gap:6px;">';
    ssHtml += '<span style="font-size:11px;color:rgba(255,255,255,0.9);background:rgba(0,0,0,0.35);padding:3px 9px;border-radius:20px;" id="ss-modal-label">🎵 ' + audioLabel + '</span>';
    ssHtml += '<button style="background:rgba(255,255,255,0.2);border:none;color:#fff;width:30px;height:30px;border-radius:50%;cursor:pointer;font-size:13px;" onclick="ssMuteModal()" id="ss-modal-mute"><i class="ti ti-volume"></i></button>';
    ssHtml += '<button style="background:rgba(255,255,255,0.2);border:none;color:#fff;width:30px;height:30px;border-radius:50%;cursor:pointer;font-size:13px;" onclick="ssPauseModal()" id="ss-modal-pause"><i class="ti ti-player-pause"></i></button>';
    ssHtml += '</div>';
    ssHtml += '<div style="position:absolute;bottom:0;left:0;right:0;height:2px;background:rgba(255,255,255,0.2);"><div id="ss-modal-bar" style="height:100%;background:rgba(255,255,255,0.7);width:0%;transition:width 0.1s linear;"></div></div>';
    ssHtml += '</div>';
    if (wrap) wrap.innerHTML = ssHtml;
    var audio = document.createElement('audio');
    audio.id = 'ss-modal-audio';
    audio.src = audioUrl;
    audio.loop = true;
    audio.volume = 0.6;
    document.body.appendChild(audio);
    audio.play().catch(function(){{}});
    var cur = 0, prog = 0, paused = false, muted = false;
    var slides = document.querySelectorAll('#ss-modal-inner .ss-slide');
    setInterval(function() {{
      if (paused) return;
      prog += 100 / 50;
      if (prog >= 100) {{
        slides[cur].style.opacity = '0';
        cur = (cur + 1) % slides.length;
        slides[cur].style.opacity = '1';
        prog = 0;
      }}
      var bar = document.getElementById('ss-modal-bar');
      if (bar) bar.style.width = prog + '%';
    }}, 100);
    window.ssPauseModal = function() {{
      paused = !paused;
      var btn = document.getElementById('ss-modal-pause');
      if (btn) btn.innerHTML = paused ? '<i class="ti ti-player-play"></i>' : '<i class="ti ti-player-pause"></i>';
      paused ? audio.pause() : audio.play();
    }};
    window.ssMuteModal = function() {{
      muted = !muted; audio.muted = muted;
      var btn = document.getElementById('ss-modal-mute');
      if (btn) btn.innerHTML = muted ? '<i class="ti ti-volume-off"></i>' : '<i class="ti ti-volume"></i>';
      var lbl = document.getElementById('ss-modal-label');
      if (lbl) lbl.style.opacity = muted ? '0.4' : '1';
    }};
  }}

  function filterArticles(cat, el) {{
    var posts = document.querySelectorAll('.news-post');
    var visible = [];
    posts.forEach(function(p) {{
      var isBn = p.getAttribute('data-backnumber') === 'true';
      if (cat === 'backnumber') {{
        if (isBn) visible.push(p);
      }} else if (cat === 'all') {{
        if (!isBn) visible.push(p);
      }} else {{
        if (!isBn && p.getAttribute('data-category') === cat) visible.push(p);
      }}
    }});
    if (cat !== 'all' && visible.length > 0) {{
      var aid = visible[0].id ? visible[0].id.replace('article-', '') : null;
      if (aid) scrollToArticle(aid);
    }}
  }}

  function openArticleList(posts) {{
    var modal = document.getElementById('article-modal-content');
    modal.innerHTML = '<div style="font-size:14px;font-weight:500;color:#5c4a32;border-left:4px solid #8b7355;padding-left:10px;margin-bottom:14px;">造成日記 一覧</div>';
    posts.forEach(function(p) {{
      var title = p.querySelector('.news-title');
      var meta  = p.querySelector('.news-dt');
      var cat   = p.getAttribute('data-category') || '';
      var aid   = p.id ? p.id.replace('article-', '') : null;
      var catColors = {{'New！':'#c0392b','企画のたまご':'#e67e22','進捗報告':'#2980b9','完成！':'#27ae60'}};
      var catColor = catColors[cat] || '#8b7355';
      var item = document.createElement('div');
      item.style.cssText = 'display:flex;align-items:center;justify-content:space-between;padding:10px 12px;border:1px solid #e0d8cc;border-radius:6px;margin-bottom:6px;cursor:pointer;background:#fff;';
      item.innerHTML = (
        '<div>'
        + '<div style="font-size:13px;font-weight:500;color:#3c2e1e;">' + (title ? title.textContent.replace('📄','').trim() : '') + '</div>'
        + '<div style="font-size:11px;color:#999;margin-top:2px;">' + (meta ? meta.textContent : '') + '</div>'
        + '</div>'
        + '<span style="font-size:10px;padding:2px 8px;border-radius:10px;background:' + catColor + ';color:#fff;flex-shrink:0;margin-left:8px;">' + cat + '</span>'
      );
      if (aid) {{
        (function(id) {{
          item.onclick = function() {{ closeArticleModal(); setTimeout(function(){{scrollToArticle(id);}}, 100); }};
        }})(aid);
      }}
      modal.appendChild(item);
    }});
    document.getElementById('article-modal-overlay').classList.add('show');
    document.body.style.overflow = 'hidden';
  }}

  // バックナンバーの年月プルダウンを開く／閉じる
  function toggleBnMonth(el) {{
    var body = el.nextElementSibling;
    var isOpen = el.classList.contains('open');
    el.classList.toggle('open', !isOpen);
    if (body) body.style.display = isOpen ? 'none' : 'block';
  }}

  function toggleSeason(el) {{
    var body = el.nextElementSibling;
    var isOpen = el.classList.contains('open');
    el.classList.toggle('open', !isOpen);
    body.style.display = isOpen ? 'none' : 'block';
  }}

  function tourFilter(tag, el) {{
    var cards = document.querySelectorAll('.tour-card');
    var tabs  = document.querySelectorAll('.ftab');
    var count = 0;
    tabs.forEach(function(t) {{ t.classList.remove('active'); }});
    if (el) el.classList.add('active');
    cards.forEach(function(c) {{
      var tags = c.getAttribute('data-tags') || '';
      if (tag === 'all' || tags.indexOf(tag) !== -1) {{
        c.classList.remove('hidden'); count++;
      }} else {{
        c.classList.add('hidden');
      }}
    }});
    var note = document.getElementById('tour-count');
    if (note) note.textContent = count + '件のツアーを表示中';
  }}

  // ===== 紅葉カルーセル（5枚表示・1枚ずつ3秒スライド・無限ループ）=====
  (function() {{
    var _cur = 0, _real = 0, _timer = null;
    var PER = 5; // 同時表示枚数

    function _updateCenter(cards) {{
      // 現在先頭から数えてPER/2枚目（中央）をis-centerに
      var centerOff = Math.floor(PER / 2);
      cards.forEach(function(c, i) {{
        c.classList.toggle('is-center', i === _cur + centerOff);
      }});
    }}

    function _updateDots() {{
      document.querySelectorAll('.momiji-dot').forEach(function(d, i) {{
        d.classList.toggle('active', i === (_cur % _real));
      }});
    }}

    function _slide(n, animate) {{
      var track = document.getElementById('momiji-track');
      if (!track) return;
      var cards = Array.prototype.slice.call(track.querySelectorAll('.momiji-card'));
      var total = cards.length; // 複製込みの総数
      _cur = n;
      if (!animate) track.style.transition = 'none';
      track.style.transform = 'translateX(-' + (_cur * (100 / PER)) + '%)';
      if (!animate) void track.offsetWidth; // reflow
      if (!animate) track.style.transition = '';
      _updateCenter(cards);
      _updateDots();
    }}

    function _next() {{
      _cur++;
      // 無限ループ：複製部分に達したら先頭にリセット
      if (_cur >= _real) {{
        _slide(_cur, true);
        setTimeout(function() {{ _slide(0, false); }}, 600);
        return;
      }}
      _slide(_cur, true);
    }}

    function _startTimer() {{
      clearInterval(_timer);
      _timer = setInterval(_next, 3000);
    }}

    window.momijiMove = function(dir) {{
      _cur = Math.max(0, Math.min(_cur + dir, _real - 1));
      _slide(_cur, true);
      _startTimer();
    }};

    window._momijiInit = function() {{
      var track = document.getElementById('momiji-track');
      if (!track) return;
      var origCards = Array.prototype.slice.call(track.querySelectorAll('.momiji-card'));
      _real = origCards.length;
      if (!_real) return;

      // 無限ループ用：先頭PER枚を末尾に複製
      for (var i = 0; i < PER; i++) {{
        track.appendChild(origCards[i % _real].cloneNode(true));
      }}

      // ドット生成（元のカード数分）
      var dotsEl = document.getElementById('momiji-dots');
      if (dotsEl) {{
        dotsEl.innerHTML = '';
        for (var j = 0; j < _real; j++) {{
          (function(idx) {{
            var d = document.createElement('button');
            d.className = 'momiji-dot' + (idx === 0 ? ' active' : '');
            d.onclick = function() {{ _slide(idx, true); _startTimer(); }};
            dotsEl.appendChild(d);
          }})(j);
        }}
      }}

      _slide(0, false);
      _startTimer();
    }};
  }})();

  // ===== お気に入り機能 =====
  function getFavs() {{ try {{ return JSON.parse(localStorage.getItem('mk_favs') || '[]'); }} catch(e) {{ return []; }} }}
  function saveFavs(list) {{ localStorage.setItem('mk_favs', JSON.stringify(list)); }}
  function toggleFav(btn) {{
    var card = btn.closest('.tour-card');
    var id   = card.getAttribute('data-tour-id');
    var name = card.querySelector('.tour-title') ? card.querySelector('.tour-title').textContent.replace('📄','').trim() : '';
    var url  = card.getAttribute('data-tour-url') || '#';
    var favs = getFavs();
    var found = false;
    for (var i = 0; i < favs.length; i++) {{ if (favs[i].id === id) {{ favs.splice(i,1); found=true; break; }} }}
    if (!found) favs.push({{id:id, name:name, url:url}});
    saveFavs(favs); renderFavs();
  }}
  function removeFav(id) {{ saveFavs(getFavs().filter(function(f){{return f.id!==id;}})); renderFavs(); }}
  function renderFavs() {{
    var favs = getFavs();
    // id重複対策: querySelectorAllで全ての要素を更新
    document.querySelectorAll('#fav-count, .fav-count').forEach(function(el) {{
      el.textContent = favs.length;
    }});
    document.querySelectorAll('.fav-btn').forEach(function(btn) {{
      var id = btn.closest('.tour-card').getAttribute('data-tour-id');
      var active = favs.some(function(f){{return f.id===id;}});
      btn.classList.toggle('active', active);
      btn.textContent = active ? '♥' : '♡';
    }});
    document.querySelectorAll('#fav-list').forEach(function(listEl) {{
      if (!favs.length) {{ listEl.innerHTML = '<p class="fav-empty">ツアーカードの ♡ を押して保存</p>'; return; }}
      listEl.innerHTML = favs.map(function(f) {{
        return '<div class="fav-item"><a href="'+f.url+'" target="_blank">'+f.name+'</a>'
             + '<button class="fav-remove" data-fid="'+f.id+'" onclick="removeFav(this.dataset.fid)" title="解除">✕</button></div>';
      }}).join('');
    }});
  }}

  // 初期カウント表示
  window.addEventListener('load', function() {{
    var cards = document.querySelectorAll('.tour-card');
    var note  = document.getElementById('tour-count');
    if (note) note.textContent = cards.length + '件のツアーを表示中';
    // お気に入り初期表示
    renderFavs();
    // 紅葉カルーセル初期化
    if (document.getElementById('momiji-track')) {{
      setTimeout(window._momijiInit, 100);
    }}
  }});

  // 正寿院（宇治田原）は木(3)金(4)土(5)日(0)のみ表示
  var SHOJUIN_WEEKDAYS = [0, 4, 5, 6]; // JS: 日=0,月=1,火=2,水=3,木=4,金=5,土=6
  function tourFilterByDate(dateKey) {{
    var parts = dateKey.split('-');
    var pY = parseInt(parts[0]), pM = parseInt(parts[1]), pD = parseInt(parts[2]);
    var d = new Date(pY, pM-1, pD);
    var dow = d.getDay(); // 0=日,1=月,...,6=土
    // TOUR_REPORTSはゼロ埋め形式（例: 2026-09-05）で保存されているため、
    // dateKey（ゼロ埋めなし。例: 2026-9-5）とは別にnormKeyを作って検索に使う
    var normKey = pY + '-' + String(pM).padStart(2,'0') + '-' + String(pD).padStart(2,'0');
    var todayMidF = new Date();
    todayMidF = new Date(todayMidF.getFullYear(), todayMidF.getMonth(), todayMidF.getDate());
    var isPast = d < todayMidF;
    // ref（他日への参照）があれば解決する（drawCalと同じロジック）
    var rawReport = TOUR_REPORTS[normKey];
    var reportResolved = rawReport;
    if (rawReport && rawReport.ref && TOUR_REPORTS[rawReport.ref]) {{
      reportResolved = Object.assign({{}}, TOUR_REPORTS[rawReport.ref], {{title: rawReport.title || TOUR_REPORTS[rawReport.ref].title}});
    }}
    var cards = document.querySelectorAll('#tours-grid .tour-card');
    var count = 0;
    cards.forEach(function(card) {{
      var datesAttr = card.getAttribute('data-dates') || '';
      var dates = datesAttr.split(',');
      var title = card.querySelector('.tour-title') ? card.querySelector('.tour-title').textContent : '';
      var isShojuin = title.indexOf('宇治田原') !== -1;
      // 随時催行（data-dates空）の場合
      if (datesAttr === '') {{
        // 正寿院は木金土日のみ
        if (isShojuin && SHOJUIN_WEEKDAYS.indexOf(dow) === -1) {{
          card.classList.add('hidden');
        }} else {{
          card.classList.remove('hidden'); count++;
        }}
      }} else if (dates.indexOf(dateKey) !== -1) {{
        card.classList.remove('hidden'); count++;
      }} else {{
        card.classList.add('hidden');
      }}
    }});
    document.querySelectorAll('.cd').forEach(function(c) {{
      c.classList.remove('selected');
      var paw = c.querySelector('.cd-paw');
      var num = c.querySelector('.cd-num');
      if (paw) paw.style.display = 'none';
      if (num) num.style.display = '';
    }});
    document.querySelectorAll('.cd').forEach(function(c) {{
      var parts = dateKey.split('-');
      var d = parts[2];
      var numEl = c.querySelector('.cd-num');
      if (numEl && numEl.textContent == String(parseInt(d)) &&
          (c.classList.contains('has-tour') || c.classList.contains('confirmed') ||
           c.classList.contains('full') || c.classList.contains('few'))) {{
        c.classList.add('selected');
        numEl.style.display = 'none';
        var paw = c.querySelector('.cd-paw');
        if (paw) paw.style.display = 'block';
      }}
    }});
    var note = document.getElementById('tour-filter-note');
    var mParts = dateKey.split('-');
    var label = mParts.length === 3 ? mParts[1] + '/' + mParts[2] : dateKey;
    if (note) {{ note.textContent = label + ' のツアーを表示中（' + count + '件）'; note.classList.add('show'); }}
    var reset = document.getElementById('tour-reset');
    if (reset) reset.style.display = 'inline';
    var noResult = document.getElementById('tour-no-result');
    if (noResult) noResult.style.display = count === 0 ? 'block' : 'none';
    var tabNote = document.getElementById('tour-count');
    if (tabNote) tabNote.textContent = count + '件のツアーを表示中';

    // ツアーレポート表示
    var reportSection = document.getElementById('tour-report-section');
    var reportPhotos  = document.getElementById('tour-report-photos');
    var reportLink    = document.getElementById('tour-report-link');
    if (reportSection && reportResolved) {{
      var report = reportResolved;
      reportSection.style.display = 'block';
      reportLink.href = report.page;
      reportPhotos.innerHTML = '';
      report.photos.forEach(function(url) {{
        var a = document.createElement('a');
        a.href = report.page;
        a.style.cssText = 'border-radius:8px;overflow:hidden;aspect-ratio:1;display:block;';
        var img = document.createElement('img');
        img.src = url;
        img.style.cssText = 'width:100%;height:100%;object-fit:cover;display:block;';
        img.alt = report.title;
        a.appendChild(img);
        reportPhotos.appendChild(a);
      }});
    }} else if (reportSection) {{
      reportSection.style.display = 'none';
    }}

    // 日付クリック後にツアー欄へジャンプ
    setTimeout(function() {{
      var jumpEl = (isPast && reportResolved && reportSection)
        ? reportSection
        : document.getElementById('tours-grid');
      if (!jumpEl) return;
      var navH = 0;
      var nav = document.querySelector('.nav');
      if (nav) navH = nav.offsetHeight;
      var rect = jumpEl.getBoundingClientRect();
      window.scrollBy(0, rect.top - navH - 8);
    }}, 50);
  }}

  function tourReset() {{
    document.querySelectorAll('#tours-grid .tour-card').forEach(function(c) {{ c.classList.remove('hidden'); }});
    document.querySelectorAll('.cd').forEach(function(c) {{
      c.classList.remove('selected');
      var paw = c.querySelector('.cd-paw');
      var num = c.querySelector('.cd-num');
      if (paw) paw.style.display = 'none';
      if (num) num.style.display = '';
    }});
    var note = document.getElementById('tour-filter-note');
    if (note) note.classList.remove('show');
    var reset = document.getElementById('tour-reset');
    if (reset) reset.style.display = 'none';
    var noResult = document.getElementById('tour-no-result');
    if (noResult) noResult.style.display = 'none';
    var cards = document.querySelectorAll('#tours-grid .tour-card');
    var tabNote = document.getElementById('tour-count');
    if (tabNote) tabNote.textContent = cards.length + '件のツアーを表示中';
    var reportSection = document.getElementById('tour-report-section');
    if (reportSection) reportSection.style.display = 'none';
  }}

  var TOUR = {{}};
{tour_js}

  var MN = ['1月','2月','3月','4月','5月','6月','7月','8月','9月','10月','11月','12月'];
  var DL = ['日','月','火','水','木','金','土'];
  var DC = ['cdl sun','cdl','cdl','cdl','cdl','cdl','cdl sat'];
  var CY = new Date().getFullYear();
  var CM = new Date().getMonth() + 1;


  function drawCal(y, m) {{
    var lbl  = document.getElementById('cal-month-label');
    var grid = document.getElementById('cal-grid-area');
    if (!lbl || !grid) {{ return; }}
    lbl.textContent = y + '年' + MN[m-1] + '　催行カレンダー';
    grid.innerHTML = '';
    for (var i = 0; i < 7; i++) {{
      var h = document.createElement('div');
      h.className = DC[i]; h.textContent = DL[i];
      grid.appendChild(h);
    }}
    var fd = new Date(y, m-1, 1).getDay();
    var ld = new Date(y, m, 0).getDate();
    var td = new Date();
    for (var i = 0; i < fd; i++) {{
      var b = document.createElement('div'); b.className = 'cd'; grid.appendChild(b);
    }}
    for (var d = 1; d <= ld; d++) {{
      var c = document.createElement('div');
      var k = y + '-' + m + '-' + d;
      var t = TOUR[k];
      // 過去日でTOUR_REPORTSにレポートがある日をマーク
      var rk = y + '-' + String(m).padStart(2,'0') + '-' + String(d).padStart(2,'0');
      var cellDate = new Date(y, m-1, d);
      var todayMid2 = new Date(td.getFullYear(), td.getMonth(), td.getDate());
      // 過去・未来で別判定
      var isPast = cellDate < todayMid2;
      // TOUR_REPORTSは過去日のみ参照（未来は催行確定が優先のため不要）
      var rpt = (isPast && TOUR_REPORTS) ? (TOUR_REPORTS[rk] || null) : null;
      // refフィールドがあれば参照先のデータを使う
      var rptResolved = rpt;
      if (rpt && rpt.ref && TOUR_REPORTS[rpt.ref]) {{
        rptResolved = Object.assign({{}}, TOUR_REPORTS[rpt.ref], {{title: rpt.title || TOUR_REPORTS[rpt.ref].title}});
      }}
      var hasContent = rptResolved && ((rptResolved.photos && rptResolved.photos.length > 0) || (rptResolved.page && rptResolved.page !== ''));
      var isT = (y === td.getFullYear() && m === td.getMonth()+1 && d === td.getDate());
      var cl = 'cd';

      if (isPast) {{
        // 過去: レポートあり（写真orページ）> 催行確定
        if (hasContent) {{
          cl += ' has-report';
        }} else if ((t && t.st === 'confirmed') || (rpt && rpt.st === 'confirmed')) {{
          cl += ' confirmed';
        }} else if (t && t.st === 'full') {{
          cl += ' full';
        }} else if (t || rpt) {{
          cl += ' has-tour';
        }}
      }} else {{
        // 未来/当日: 催行確定 > レポートあり（TOURデータ優先）
        if (t) {{ cl += t.st === 'confirmed' ? ' confirmed' : t.st === 'full' ? ' full' : ' has-tour'; }}
      }}
      if (isT) {{ cl += ' today'; }}
      c.className = cl;

      // innerHTML・onclick: 過去でレポートありならレポート優先
      if (hasContent) {{
        c.innerHTML = '<span class="cd-num" style="display:block;text-align:center;">' + d + '</span><span class="cd-paw" style="display:none;text-align:center;font-size:18px;">📷</span><span style="display:block;text-align:right;font-size:9px;line-height:1;margin-top:1px;padding-right:2px;"></span>';
        c.title = rptResolved.title || rpt.title;
        c.style.cursor = 'pointer';
        (function(k) {{ c.onclick = function() {{ tourFilterByDate(k); }}; }})(k);
      }} else if (t) {{
        c.innerHTML = '<span class="cd-num" style="display:block;text-align:center;">' + d + '</span><span class="cd-paw" style="display:none;text-align:center;">🐾</span><span style="display:block;text-align:right;font-size:9px;line-height:1;margin-top:1px;padding-right:2px;">' + (t.em || '') + '</span>';
        c.title = t.nt;
        c.style.cursor = 'pointer';
        (function(k) {{ c.onclick = function() {{ tourFilterByDate(k); }}; }})(k);
      }} else if (rpt) {{
        c.innerHTML = '<span class="cd-num" style="display:block;text-align:center;">' + d + '</span><span class="cd-paw" style="display:none;text-align:center;">🐾</span><span style="display:block;text-align:right;font-size:9px;line-height:1;margin-top:1px;padding-right:2px;"></span>';
        c.title = rpt.title;
        c.style.cursor = 'pointer';
        (function(k) {{ c.onclick = function() {{ tourFilterByDate(k); }}; }})(k);
      }} else {{
        c.innerHTML = '<span class="cd-num">' + d + '</span><span class="cd-paw">🐾</span>';
      }}
      grid.appendChild(c);
    }}
  }}

  function calMove(delta) {{
    CM += delta;
    if (CM > 12) {{ CM = 1; CY++; }}
    if (CM < 1)  {{ CM = 12; CY--; }}
    drawCal(CY, CM);
  }}

  drawCal(CY, CM);
</script>
</body>
</html>
"""



# ===== 記事本文のURLをタップできるリンクにする =====
_MAP_URL_RE = r"(?:google\.[a-z.]+/maps|maps\.google\.|maps\.app\.goo\.gl|goo\.gl/maps)"

def linkify_article_text(text: str) -> str:
    """
    記事本文（[BANNER]以外）を表示用HTMLにする。
    ・Googleマップのリンク → 「📍 地図を開く」ボタン（スマホではマップアプリが開く）
      同じ行のURLの前に短い場所名を書くと、ボタンにその名前を表示（例: 光明寺 https://maps.app.goo.gl/xxxx）
    ・それ以外のURL → タップできる普通のリンク
    ・改行 → <br>
    """
    import re as _r
    from html import escape as _esc
    url_re = _r.compile(r"https?://[^\s<>「」『』（）()、。]+")
    out_lines = []
    for line in text.split("\n"):
        pieces, pos = [], 0
        for m in url_re.finditer(line):
            url = m.group(0)
            before = line[pos:m.start()]
            if _r.search(_MAP_URL_RE, url):
                label_src = before.strip().rstrip("：:→").strip()
                if label_src and len(label_src) <= 25:
                    label = "📍 " + label_src.lstrip("📍").strip() + "の地図を開く"
                    before = ""
                else:
                    label = "📍 地図を開く"
                pieces.append(before)
                pieces.append(
                    f'<a class="map-btn" href="{_esc(url, quote=True)}" target="_blank" rel="noopener" '
                    f'onclick="event.stopPropagation();" '
                    f'style="display:inline-block;margin:4px 0;padding:6px 14px;border-radius:999px;'
                    f'background:#8b7355;color:#fff;font-size:12px;text-decoration:none;">{_esc(label)}</a>'
                )
            else:
                pieces.append(before)
                pieces.append(
                    f'<a href="{_esc(url, quote=True)}" target="_blank" rel="noopener" '
                    f'onclick="event.stopPropagation();" '
                    f'style="color:#7a4a1e;text-decoration:underline;word-break:break-all;">{_esc(url)}</a>'
                )
            pos = m.end()
        pieces.append(line[pos:])
        out_lines.append("".join(pieces))
    return "<br>".join(out_lines)

def generate(data_path: Path, output_path: Path, articles_path: Path = None) -> None:
    """tour_data.json を読み込んでindex.htmlを生成"""
    with open(data_path, "r", encoding="utf-8") as f:
        tours = json.load(f)

    # 造成日記記事を読み込む
    articles_path = Path(data_path).parent / "articles.json"
    articles = []
    if articles_path.exists():
        with open(articles_path, "r", encoding="utf-8") as f:
            articles = json.load(f).get("articles", [])
        # 日付の新しい順に並べる
        articles.sort(key=lambda x: x.get("date", ""), reverse=True)
        # publish_atが設定されている場合は現在時刻と比較して非表示
        from datetime import datetime as _dt
        now = _dt.now()
        filtered = []
        for a in articles:
            pa = a.get("publish_at", "")
            if not pa:
                # publish_at未設定 → 即時公開
                filtered.append(a)
            else:
                try:
                    pub_time = _dt.strptime(pa, "%Y-%m-%d %H:%M")
                    if pub_time <= now:
                        filtered.append(a)
                    else:
                        print(f"  ⏰ 予約投稿待機中: 「{a.get('title','')}」→ {pa}")
                except ValueError:
                    # 形式が不正な場合は即時公開として扱う
                    print(f"  ⚠️ publish_atの形式エラー（即時公開扱い）: {pa}")
                    filtered.append(a)
        articles = filtered

    updated_at = datetime.now().strftime("%Y年%m月%d日 %H:%M")
    tour_js       = build_tour_js(tours)
    tour_cards    = build_tour_cards(tours)
    momiji_pickup_html = build_momiji_pickup(tours)
    sidebar_status = build_sidebar_status(tours)

    # TOUR_REPORTSをJSオブジェクトに変換
    import json as _json
    tour_reports_js = _json.dumps(TOUR_REPORTS, ensure_ascii=False)

    # ===== 季節・テーマ データを動的生成 =====
    SEASON_ORDER = ["spring", "summer", "autumn", "winter"]
    SEASON_HEADER = {
        "spring": "🌸 春の京都",
        "summer": "☀️ 夏祭り",
        "autumn": "🍁 紅葉の秋",
        "winter": "❄️ 冬の情緒",
    }

    # スマホナビ
    sp_season_lines = []
    cur_season_sp = None
    for s in SEASON_DATA_LIST:
        if s["season"] != cur_season_sp:
            cur_season_sp = s["season"]
            hdr = SEASON_HEADER.get(cur_season_sp, "")
            mt = ' style="font-size:13px;color:#8b7355;font-weight:500;padding:6px 0 4px;margin-top:8px;"' if sp_season_lines else ' style="font-size:13px;color:#8b7355;font-weight:500;padding:4px 0;"'
            sp_season_lines.append(f'  <div{mt}>{hdr}</div>')
        _key    = s["key"]
        img_url = s.get("img", "")
        thumb   = s.get("thumb_title", s.get("label", s["title"]))
        sp_season_lines.append(
            f'  <div onclick="openSeasonPopup(\'{_key}\');closeSp();" '
            f'style="display:block;border-radius:6px;overflow:hidden;margin-bottom:6px;cursor:pointer;">'
            f'\n    <div style="position:relative;height:80px;overflow:hidden;border-radius:6px;">'
            f'\n      <img src="{img_url}" style="width:100%;height:100%;object-fit:cover;object-position:center top;display:block;">'
            f'\n      <div style="position:absolute;inset:0;background:linear-gradient(transparent,rgba(0,0,0,0.5));"></div>'
            f'\n      <span style="position:absolute;bottom:6px;left:10px;color:#fff;font-size:12px;font-weight:500;text-shadow:0 1px 3px rgba(0,0,0,0.7);">{thumb}</span>'
            f'\n    </div>\n  </div>'
        )
    sp_season_html = "\n".join(sp_season_lines)

    # 左ナビ
    left_season_lines = []
    cur_season_left = None
    for s in SEASON_DATA_LIST:
        if s["season"] != cur_season_left:
            # 前のシーズンの閉じタグ
            if cur_season_left is not None:
                left_season_lines.append("        </div>")
            cur_season_left = s["season"]
            hdr = SEASON_HEADER.get(cur_season_left, "")
            left_season_lines.append(
                f'        <div class="bnav-season-label" onclick="toggleSeason(this)">'
                f'\n          <span>{hdr}</span>'
                f'<i class="ti ti-chevron-right" style="font-size:11px;"></i>\n        </div>'
                f'\n        <div class="bnav-season-body">'
            )
        _key    = s["key"]
        img_url = s.get("img", "")
        thumb   = s.get("thumb_title", s.get("label", s["title"]))
        left_season_lines.append(
            f'          <div onclick="openSeasonPopup(\'{_key}\')" '
            f'style="display:block;border-radius:6px;overflow:hidden;margin-bottom:4px;cursor:pointer;">'
            f'\n            <div style="position:relative;height:60px;overflow:hidden;border-radius:6px;">'
            f'\n              <img src="{img_url}" style="width:100%;height:100%;object-fit:cover;object-position:center top;display:block;">'
            f'\n              <div style="position:absolute;inset:0;background:linear-gradient(transparent,rgba(0,0,0,0.5));"></div>'
            f'\n              <span style="position:absolute;bottom:4px;left:7px;color:#fff;font-size:10px;font-weight:500;">{thumb}</span>'
            f'\n            </div>\n          </div>'
        )
    if cur_season_left:
        left_season_lines.append("        </div>")
    left_season_html = "\n".join(left_season_lines)

    # SEASON_DATA JS（JSONオブジェクト形式）
    import json as _jsd
    season_js_dict = {}
    for s in SEASON_DATA_LIST:
        links_js = [{"url": lk["url"], "label": lk["label"]} for lk in s.get("links", [])]
        season_js_dict[s["key"]] = {
            "img":   s.get("img", ""),
            "title": s.get("title", ""),
            "date":  s.get("date", ""),
            "desc":  s.get("desc", ""),
            "links": links_js,
        }
    season_data_js = _jsd.dumps(season_js_dict, ensure_ascii=False)

    # 当日の様子フォトグリッドをTOUR_REPORTSから動的生成（新しい順・件数制限なし）
    import json as _jreport
    photo_grid_items = []
    report_popup_data = {}  # ポップアップ用データ
    for report_date in sorted(TOUR_REPORTS.keys(), reverse=True):
        r = TOUR_REPORTS[report_date]
        title     = r.get("title", "")
        page      = r.get("page", "#")
        photos    = r.get("photos", [])
        catch_txt = r.get("catch", "")
        shot_date = r.get("shot_date", "")
        rid = report_date.replace("-", "")
        report_popup_data[rid] = {
            "title": title, "page": page, "photos": photos,
            "catch": catch_txt, "shot_date": shot_date,
        }
        # アイコン画像：heroが設定されていればhero優先、なければphotos[0]
        hero_img = r.get("hero", "")
        icon_img = hero_img if hero_img else (photos[0] if photos else "")
        # pageが空の場合はポップアップで写真を表示
        if page:
            link_attr = f'href="{page}"'
        else:
            link_attr = f'href="#" onclick="openReportPopup(\'{rid}\',0);return false;"'
        if icon_img:
            card_html = (
            f'<a {link_attr} class="pt" style="position:relative;overflow:hidden;background:#1a1a1a;">'
            f'<img src="{icon_img}" style="position:absolute;inset:0;width:100%;height:100%;object-fit:cover;opacity:0.85;" alt="{title}">'
            f'<span style="position:absolute;bottom:8px;left:8px;color:#fff;font-size:11px;font-weight:500;text-shadow:0 1px 3px rgba(0,0,0,0.8);">{title}</span>'
            f'</a>'
            )
            photo_grid_items.append(card_html)
    report_popup_js = _jreport.dumps(report_popup_data, ensure_ascii=False)
    photo_grid_html = "\n".join(photo_grid_items) if photo_grid_items else '      <div class="pt p2" style="color:#aaa;">レポートはまだありません</div>'

    # ツアーレポートナビ（左ナビ・スマホナビ用）：新しい順にヒーロー画像＋タイトルのカードリスト
    tour_report_nav_items = []
    tour_report_nav_sp_items = []
    for report_date in sorted(TOUR_REPORTS.keys(), reverse=True):
        r = TOUR_REPORTS[report_date]
        title = r.get("title", "")
        page  = r.get("page", "#")
        hero_img = r.get("hero", "")
        icon_img = hero_img if hero_img else (r.get("photos", [""])[0] if r.get("photos") else "")
        if icon_img:
            nav_link = f'href="{page}"' if page else f'href="#" onclick="openReportPopup(\'{rid}\',0);return false;"'
            card = (
                f'<a {nav_link} style="display:block;border-radius:6px;overflow:hidden;'
                f'margin-bottom:8px;text-decoration:none;">'
                f'<div style="aspect-ratio:1/1;overflow:hidden;border-radius:6px 6px 6px 6px;">'
                f'<img src="{icon_img}" style="width:100%;height:100%;object-fit:cover;object-position:center top;display:block;">'
                f'</div>'
                f'<div style="padding:4px 6px 5px;background:#f5f0ea;border-radius:0 0 6px 6px;">'
                f'<span style="font-size:10px;color:#3c2e1e;font-weight:500;line-height:1.5;word-break:break-all;">{title}</span>'
                f'</div></a>'
            )
        else:
            card = (
                f'<a href="{page}" style="display:block;padding:4px 8px;font-size:10px;'
                f'color:#7c6040;text-decoration:none;margin-bottom:2px;">'
                f'📄 {title}</a>'
            )
        tour_report_nav_items.append(card)
        # スマホ用はフォントをやや大きめ
        sp_card = card.replace('font-size:10px;color:#3c2e1e', 'font-size:11px;color:#3c2e1e')
        tour_report_nav_sp_items.append(sp_card)
    tour_report_nav_html    = "\n".join(tour_report_nav_items) if tour_report_nav_items else '<div style="font-size:10px;color:#aaa;padding:4px 8px;">レポートはまだありません</div>'
    tour_report_nav_sp_html = "\n".join(tour_report_nav_sp_items) if tour_report_nav_sp_items else ''

    # 造成日記記事HTMLを生成
    articles_html = ""
    new_count = sum(1 for a in articles if a.get("category") == "New！")
    # ナビ用：New！記事のタイトルリスト
    new_articles_nav = ""
    tamago_links = ""
    report_links = ""
    done_links = ""
    all_articles_nav = ""
    backnumber_links = ""
    # スマホ用（タップでモーダルを開くリンク、closeSp付き）
    new_articles_nav_sp = ""
    tamago_links_sp = ""
    report_links_sp = ""
    done_links_sp = ""
    all_articles_nav_sp = ""
    backnumber_links_sp = ""
    from datetime import datetime as _dt, timedelta as _td
    _cutoff = _dt.now() - _td(days=30)
    _bn_groups = {}  # バックナンバー： {"2026-06": [(PC用リンク, スマホ用リンク), ...]}
    for art in articles:
        aid = art.get("id", "")
        title = art.get("title", "")
        cat = art.get("category", "")
        # 30日以上前の記事はバックナンバー扱い
        try:
            art_date = _dt.strptime(art.get("date", "2000-01-01"), "%Y-%m-%d")
            is_backnumber = (art_date < _cutoff) and not art.get("pinned", False)
        except:
            is_backnumber = False
        cat_color = {"New！": "#c0392b", "企画のたまご": "#e67e22", "進捗報告": "#2980b9", "完成！": "#27ae60"}.get(cat, "#8b7355")
        lnk = '<a href="#article-' + aid + '" style="padding-left:30px;font-size:10px;" onclick="scrollToArticle(\''+aid+'\')">' + title + '</a>'
        lnk_sp = '<a href="#article-' + aid + '" style="display:block;padding:5px 12px;font-size:12px;color:#5c4a32;" onclick="closeSp();scrollToArticle(\''+aid+'\')">' + title + '</a>'
        badge = f'<span style="font-size:9px;padding:1px 5px;border-radius:8px;background:{cat_color};color:#fff;margin-left:4px;">{cat}</span>'
        all_lnk = f'<a href="#article-{aid}" style="display:flex;align-items:center;justify-content:space-between;padding:4px 8px 4px 14px;font-size:10px;" onclick="scrollToArticle(\'{aid}\')">{title}{badge}</a>'
        if is_backnumber:
            # バックナンバーは年月ごとにまとめる（後でプルダウン形式のHTMLにする）
            _ym = art.get("date", "")[:7]  # "2026-06"
            _bn_groups.setdefault(_ym, []).append((lnk, lnk_sp))
        else:
            all_articles_nav += all_lnk
            all_articles_nav_sp += lnk_sp
            if cat == "New！":
                new_articles_nav += lnk
                new_articles_nav_sp += lnk_sp
            elif cat == "企画のたまご":
                tamago_links += lnk
                tamago_links_sp += lnk_sp
            elif cat == "進捗報告":
                report_links += lnk
                report_links_sp += lnk_sp
            elif cat == "完成！":
                done_links += lnk
                done_links_sp += lnk_sp

    # ===== バックナンバーを年月ごとのプルダウンにまとめる（新しい月が上） =====
    for _ym in sorted(_bn_groups.keys(), reverse=True):
        _items = _bn_groups[_ym]
        try:
            _y, _m = _ym.split("-")
            _ym_label = f"{int(_y)}年{int(_m)}月"
        except ValueError:
            _ym_label = "日付なし"
        _pc_links = "".join(i[0] for i in _items)
        _sp_links = "".join(i[1] for i in _items)
        backnumber_links += (
            f'<div class="bn-month" onclick="toggleBnMonth(this)">'
            f'<span><span class="bn-arrow">▸</span>{_ym_label}</span>'
            f'<span class="bn-count">{len(_items)}件</span></div>'
            f'<div class="bn-month-body">{_pc_links}</div>'
        )
        backnumber_links_sp += (
            f'<div class="bn-month bn-month-sp" onclick="toggleBnMonth(this)">'
            f'<span><span class="bn-arrow">▸</span>{_ym_label}</span>'
            f'<span class="bn-count">{len(_items)}件</span></div>'
            f'<div class="bn-month-body">{_sp_links}</div>'
        )

    for art in articles:
        cat = art.get("category", "")
        cat_color = {"New！": "#c0392b", "企画のたまご": "#e67e22", "進捗報告": "#2980b9", "完成！": "#27ae60"}.get(cat, "#8b7355")
        photos = art.get("photos", [])
        audio_file = art.get("audio", "")
        audio_label = art.get("audio_label", "自然の音")
        photos_html = ""
        if photos and audio_file:
            # 音声付き→スライドショーバッジ表示（モーダル内でJS起動）
            aid_key = art.get("id", "")
            audio_url = f"https://raw.githubusercontent.com/MKtraveltour/mktraveltour/main/{audio_file}"
            slides_json = json.dumps(photos, ensure_ascii=False).replace('"', '&quot;')
            photos_html = (
                f'<div style="margin-top:8px;" id="ss-wrap-{aid_key}">'
                f'<div style="font-size:11px;color:#8b7355;background:#f5f0e8;padding:5px 10px;border-radius:6px;display:inline-block;cursor:pointer;margin-bottom:6px;" '
                f'onclick="startSlideshow(\'{aid_key}\',{slides_json},\'{audio_url}\',\'{audio_label}\')">'
                f'▶ 🎵 {audio_label}</div>'
                f'<div class="news-photos" style="grid-template-columns:repeat(3,1fr);">'
                + "".join(f'<img src="{p}" alt="{art.get("title","")}">' for p in photos[:3])
                + ('…' if len(photos) > 3 else '')
                + '</div></div>'
            )
        elif photos:
            cols = min(len(photos), 3)
            imgs = "".join(f'<img src="{p}" alt="{art.get("title","")}">' for p in photos)
            photos_html = f'<div class="news-photos" style="grid-template-columns:repeat({cols},1fr);">{imgs}</div>'
        # バナータグ[BANNER]...[/BANNER]をそのままHTMLとして展開
        _raw_text = art.get("text", "")
        import re as _re_banner
        # [BANNER]タグ内はHTMLそのまま、それ以外は改行→<br>
        _parts = _re_banner.split(r"(\[BANNER\].*?\[/BANNER\])", _raw_text, flags=_re_banner.DOTALL)
        _html_parts = []
        for _p in _parts:
            if _p.startswith("[BANNER]"):
                _html_parts.append(_p[8:-9])  # [BANNER]と[/BANNER]を除去
            else:
                _html_parts.append(linkify_article_text(_p))
        text_html = "".join(_html_parts)
        aid = art.get("id", "")
        # バックナンバー判定
        try:
            art_date = _dt.strptime(art.get("date", "2000-01-01"), "%Y-%m-%d")
            bn_attr = ' data-backnumber="true"' if (art_date < _cutoff and not art.get("pinned", False)) else ''
        except:
            bn_attr = ''

        articles_html += f'''
      <div class="news-post" data-category="{cat}"{bn_attr} id="article-{aid}">
        <div class="news-meta">
          <div class="nav-avatar">{art.get("author","?")[0]}</div>
          <div>
            <div class="news-author">{art.get("author","")}</div>
            <div class="news-dt">{art.get("date","")}</div>
          </div>
          <span class="news-cat" style="background:{cat_color};">{cat}</span>
        </div>
        <div style="flex:1;min-width:0;">
          <div class="news-title">{art.get("title","")}</div>
          <div class="news-text">{text_html}</div>
          {photos_html}
        </div>
      </div>'''

    html = HTML_TEMPLATE.format(
        updated_at=updated_at,
        tour_js=tour_js,
        tour_cards=tour_cards,
        momiji_pickup_html=momiji_pickup_html,
        sidebar_status=sidebar_status,
        tour_reports_js=tour_reports_js,
        photo_grid_html=photo_grid_html,
        report_popup_js=report_popup_js,
        sp_season_html=sp_season_html,
        left_season_html=left_season_html,
        season_data_js=season_data_js,
        articles_html=articles_html,
        all_articles_nav=all_articles_nav,
        new_articles_nav=new_articles_nav,
        tamago_links=tamago_links,
        report_links=report_links,
        done_links=done_links,
        new_count=new_count,
        backnumber_links=backnumber_links,
        all_articles_nav_sp=all_articles_nav_sp,
        new_articles_nav_sp=new_articles_nav_sp,
        tamago_links_sp=tamago_links_sp,
        report_links_sp=report_links_sp,
        done_links_sp=done_links_sp,
        backnumber_links_sp=backnumber_links_sp,
        tour_report_nav_html=tour_report_nav_html,
        tour_report_nav_sp_html=tour_report_nav_sp_html,
    )

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"✅ index.html を生成しました: {output_path}")


def main():
    base = Path(__file__).parent
    data_path     = base / "tour_data.json"
    articles_path = base / "articles.json"
    output_path   = base / "index.html"

    if not data_path.exists():
        print(f"❌ {data_path} が見つかりません。先に scraper.py を実行してください。")
        sys.exit(1)

    generate(data_path, output_path, articles_path)


if __name__ == "__main__":
    main()
