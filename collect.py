"""Ban tin BTC: lay du lieu thi truong va tinh chi bao ky thuat.

python collect.py snapshot            -> in snapshot JSON (gia, chi bao, vung gia)
python collect.py merge entry.json    -> gop snapshot + nhan dinh vao data.json (giu 90 ngay)
"""
import json, sys, os, urllib.request, datetime, time

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data.json")  # script nam trong repo, canh data.json
VN = datetime.timezone(datetime.timedelta(hours=7), "ICT")  # gio Viet Nam, khong doi theo may chay
UA = {"User-Agent": "btc-bulletin/1.0"}


def get_once(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode())


def get(url):
    """api.binance.com bi chan o mot so khu vuc (vd may chu My): thu them may chu du lieu cong khai."""
    urls = [url]
    if url.startswith("https://api.binance.com"):
        urls.append(url.replace("https://api.binance.com", "https://data-api.binance.vision"))
    err = None
    for u in urls:
        for _ in range(2):
            try:
                return get_once(u)
            except Exception as e:
                err = e
                time.sleep(2)
    raise err


def klines(interval, limit):
    for host in ("https://api.binance.com", "https://data-api.binance.vision"):
        try:
            rows = get_once(f"{host}/api/v3/klines?symbol=BTCUSDT&interval={interval}&limit={limit}")
            return [{"t": r[0], "o": float(r[1]), "h": float(r[2]), "l": float(r[3]),
                     "c": float(r[4]), "v": float(r[5]), "q": float(r[7])} for r in rows]
        except Exception:
            continue
    raise RuntimeError("Khong lay duoc nen Binance")


def sma(xs, n):
    return sum(xs[-n:]) / n if len(xs) >= n else None


def ema_series(xs, n):
    k, out = 2 / (n + 1), []
    for i, x in enumerate(xs):
        out.append(x if i == 0 else x * k + out[-1] * (1 - k))
    return out


def rsi(xs, n=14):
    gains, losses = [], []
    for a, b in zip(xs, xs[1:]):
        d = b - a
        gains.append(max(d, 0)); losses.append(max(-d, 0))
    ag, al = sum(gains[:n]) / n, sum(losses[:n]) / n
    for g, l in zip(gains[n:], losses[n:]):
        ag = (ag * (n - 1) + g) / n
        al = (al * (n - 1) + l) / n
    return 100.0 if al == 0 else 100 - 100 / (1 + ag / al)


def atr(k, n=14):
    trs = [max(b["h"] - b["l"], abs(b["h"] - a["c"]), abs(b["l"] - a["c"])) for a, b in zip(k, k[1:])]
    v = sum(trs[:n]) / n
    for t in trs[n:]:
        v = (v * (n - 1) + t) / n
    return v


def swings(k, w=3):
    """Dinh/day fractal: cao/thap nhat trong +-w nen."""
    hi, lo = [], []
    for i in range(w, len(k) - w):
        seg = k[i - w:i + w + 1]
        if k[i]["h"] == max(b["h"] for b in seg):
            hi.append(k[i]["h"])
        if k[i]["l"] == min(b["l"] for b in seg):
            lo.append(k[i]["l"])
    return hi, lo


def cluster(levels, price, side, tol=0.012, take=3):
    pts = sorted(x for x in levels if (x > price if side == "up" else x < price))
    if side == "down":
        pts = pts[::-1]
    out = []
    for p in pts:
        if all(abs(p - q) / q > tol for q in out):
            out.append(p)
        if len(out) == take:
            break
    return [round(x) for x in out]


def vol_label(r):
    return ("Rất lớn" if r >= 2 else "Lớn" if r >= 1.3 else "Bình thường" if r >= 0.8
            else "Nhỏ" if r >= 0.5 else "Rất nhỏ")


def trend4(h, p):
    """Cung logic voi trend4() trong index.html."""
    bear = h["ema20"] < h["ema50"] < h["ema200"]
    bull = h["ema20"] > h["ema50"] > h["ema200"]
    if p < h["ema200"]:
        if p < h["ema20"] and p < h["ema50"] and bear:
            return "Giảm mạnh", "down"
        if p >= h["ema20"]:
            return "Giảm, đang hồi", "down"
        return "Giảm", "down"
    if p > h["ema20"] and p > h["ema50"] and bull:
        return "Tăng mạnh", "up"
    if p < h["ema20"]:
        return "Tăng, đang điều chỉnh", "up"
    return "Tăng", "up"


def volume_block(k, d, vol24):
    """Khoi luong nen 4H vua dong so voi trung binh 42 nen (7 ngay) truoc do. Nguon: Binance BTC/USDT."""
    closed = k[:-1] if (time.time() * 1000 - k[-1]["t"]) < 4 * 3600 * 1000 else k
    last, base = closed[-1], closed[-43:-1]
    avg = sum(b["q"] for b in base) / len(base)
    ratio = last["q"] / avg
    dbase = [b["q"] for b in d[-8:-1]]
    davg = sum(dbase) / len(dbase)
    move = (last["c"] / last["o"] - 1) * 100
    return {
        "t": last["t"], "usd": last["q"], "btc": last["v"], "avg_usd": avg,
        "ratio": ratio, "label": vol_label(ratio),
        "dir": "up" if last["c"] >= last["o"] else "down", "move_pct": move,
        "o": last["o"], "c": last["c"], "h": last["h"], "l": last["l"],
        "max7d": max(b["q"] for b in base), "min7d": min(b["q"] for b in base),
        "d24_usd": vol24, "d_avg_usd": davg, "d24_ratio": vol24 / davg,
        "bars": [[b["t"], round(b["q"]), 1 if b["c"] >= b["o"] else 0] for b in closed[-30:]],
    }


def rsi_series(xs, n=14):
    """RSI tung nen, cung cach tinh voi rsi(); cac nen dau chua du du lieu la None."""
    out = [None] * len(xs)
    if len(xs) <= n:
        return out
    d = [b - a for a, b in zip(xs, xs[1:])]
    ag = sum(max(x, 0) for x in d[:n]) / n
    al = sum(max(-x, 0) for x in d[:n]) / n
    out[n] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    for i in range(n, len(d)):
        ag = (ag * (n - 1) + max(d[i], 0)) / n
        al = (al * (n - 1) + max(-d[i], 0)) / n
        out[i + 1] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


# ma tin hieu: (huong, ten ngan trong bang thong ke, cau mo ta khi vua xuat hien)
SIG = {
    "ema20_up": ("up", "Vượt lên EMA20", "Nến 4H vừa đóng trên EMA20, nến trước còn ở dưới."),
    "ema20_down": ("down", "Rơi xuống dưới EMA20", "Nến 4H vừa đóng dưới EMA20, nến trước còn ở trên."),
    "ema50_up": ("up", "EMA20 cắt lên EMA50", "EMA20 4H vừa cắt lên EMA50 4H."),
    "ema50_down": ("down", "EMA20 cắt xuống EMA50", "EMA20 4H vừa cắt xuống EMA50 4H."),
    "macd_up": ("up", "MACD chuyển dương", "MACD 4H vừa chuyển sang dương: động lượng đổi chiều sang tăng."),
    "macd_down": ("down", "MACD chuyển âm", "MACD 4H vừa chuyển sang âm: động lượng đổi chiều sang giảm."),
    "rsi_out": ("up", "RSI thoát quá bán", "RSI 4H vừa thoát vùng quá bán (lên trên 30)."),
    "rsi_in": ("down", "RSI rơi vào quá bán", "RSI 4H vừa rơi vào vùng quá bán (dưới 30)."),
    "rsi_hot": ("side", "RSI vào quá mua", "RSI 4H vừa vào vùng quá mua (trên 70)."),
    "hi7": ("up", "Lập đỉnh 7 ngày", "Nến 4H vừa lập đỉnh cao nhất 7 ngày."),
    "lo7": ("down", "Lập đáy 7 ngày", "Nến 4H vừa lập đáy thấp nhất 7 ngày."),
}
COMBO = {  # tin hieu goc xuat hien cung nen co khoi luong lon (>= 1,3 lan trung binh 7 ngay)
    "ema20_up_vol": ("ema20_up", "up", "Vượt EMA20 + khối lượng lớn"),
    "ema20_down_vol": ("ema20_down", "down", "Mất EMA20 + khối lượng lớn"),
    "hi7_vol": ("hi7", "up", "Đỉnh 7 ngày + khối lượng lớn"),
    "lo7_vol": ("lo7", "down", "Đáy 7 ngày + khối lượng lớn"),
}


def series4(k):
    c = [b["c"] for b in k]
    macd = [a - b for a, b in zip(ema_series(c, 12), ema_series(c, 26))]
    return {"k": k, "c": c, "e20": ema_series(c, 20), "e50": ema_series(c, 50), "e200": ema_series(c, 200),
            "hist": [m - x for m, x in zip(macd, ema_series(macd, 9))], "rsi": rsi_series(c)}


def vol_ratio(k, i):
    base = k[i - 42:i]
    return k[i]["q"] / (sum(b["q"] for b in base) / len(base))


def events_at(x, i):
    """Tin hieu o nen i, chi dung du lieu toi nen i."""
    k, c, a, b, h, r, j = x["k"], x["c"], x["e20"], x["e50"], x["hist"], x["rsi"], i - 1
    prev = k[i - 42:i]
    on = {
        "ema20_up": c[j] < a[j] and c[i] > a[i], "ema20_down": c[j] > a[j] and c[i] < a[i],
        "ema50_up": a[j] < b[j] and a[i] > b[i], "ema50_down": a[j] > b[j] and a[i] < b[i],
        "macd_up": h[j] < 0 <= h[i], "macd_down": h[j] > 0 >= h[i],
        "rsi_out": r[j] < 30 <= r[i], "rsi_in": r[j] >= 30 > r[i], "rsi_hot": r[j] <= 70 < r[i],
        "hi7": k[i]["h"] > max(p["h"] for p in prev), "lo7": k[i]["l"] < min(p["l"] for p in prev),
    }
    keys = [s for s, v in on.items() if v]
    if keys and vol_ratio(k, i) >= 1.3:
        up = k[i]["c"] >= k[i]["o"]
        keys += [s for s, (base, d, _) in COMBO.items() if on[base] and up == (d == "up")]
    return keys


def last_closed(k):
    return len(k) - (2 if time.time() * 1000 - k[-1]["t"] < 4 * 3600 * 1000 else 1)


def highlight(keys):
    """Tin hieu noi bat: co khoi luong lon di kem, hoac tu 2 tin hieu cung huong o cung mot nen."""
    combo = [s for s in keys if s in COMBO]
    dirs = [SIG[s][0] for s in keys if s in SIG]
    up, down = dirs.count("up"), dirs.count("down")
    if not combo and max(up, down) < 2:
        return None
    kinds = {COMBO[s][1] for s in combo}
    kind = "side" if up and down or len(kinds) > 1 else "up" if up else "down"
    why = [COMBO[s][2] for s in combo]
    why += [SIG[s][1] for s in keys if s in SIG and s not in {COMBO[z][0] for z in combo}]
    return {"kind": kind, "why": why}


def votes(x, i, d):
    """Moi chi bao mot phieu, tinh tai nen 4H vua dong. Chi mo ta, khong phai khuyen nghi."""
    c, a, b, e, h, r = x["c"][i], x["e20"][i], x["e50"][i], x["e200"][i], x["hist"][i], x["rsi"][i]
    vr, bar = vol_ratio(x["k"], i), x["k"][i]
    s50 = sma([z["c"] for z in d], 50)
    ud = lambda t: "up" if t else "down"
    f = lambda n: f"{n:.1f}".replace(".", ",")
    return [
        ["Giá so với EMA20", ud(c > a), "Giá trên EMA20" if c > a else "Giá dưới EMA20"],
        ["EMA20 so với EMA50", ud(a > b), "EMA20 trên EMA50" if a > b else "EMA20 dưới EMA50"],
        ["Giá so với EMA200", ud(c > e), "Giá trên EMA200" if c > e else "Giá dưới EMA200"],
        ["MACD 4H", ud(h > 0), "Động lượng dương" if h > 0 else "Động lượng âm"],
        ["RSI 4H", "up" if r > 55 else "down" if r < 45 else "side",
         f"RSI {r:.0f}" + (", vùng quá bán" if r < 30 else ", vùng quá mua" if r > 70 else "")],
        ["Khối lượng", ("up" if bar["c"] >= bar["o"] else "down") if vr >= 1.3 else "side",
         f"{f(vr)} lần trung bình" + ("" if vr >= 1.3 else ", chưa đủ lớn")],
        ["Khung ngày (MA50)", ud(c > s50), "Giá trên MA50 ngày" if c > s50 else "Giá dưới MA50 ngày"],
    ]


def h4_block(k, price, d):
    """Chi bao khung 4 gio + chuoi 60 nen gan nhat cho bieu do nho."""
    x = series4(k)
    c, e20, e50, e200, hist = x["c"], x["e20"], x["e50"], x["e200"], x["hist"]
    keys = events_at(x, last_closed(k))
    hi, lo = swings(k[-150:])
    last42 = k[-42:]
    out = {
        "ema20": e20[-1], "ema50": e50[-1], "ema200": e200[-1],
        "rsi": rsi(c), "rsi_prev": rsi(c[:-3]),
        "macd_hist": hist[-4:],
        "atr": atr(k[-60:]),
        "resistance": cluster(hi + lo, price, "up"),
        "support": cluster(hi + lo, price, "down"),
        "high7d": round(max(b["h"] for b in last42)), "low7d": round(min(b["l"] for b in last42)),
        "closes": [[b["t"], round(b["c"])] for b in k[-60:]],
        "ema20_series": [round(x) for x in e20[-60:]],
        "ema50_series": [round(x) for x in e50[-60:]],
        "signals": [[SIG[s][0], SIG[s][2]] for s in keys if s in SIG],
        "signal_keys": keys,
        "highlight": highlight(keys),
        "votes": votes(x, last_closed(k), d),
    }
    out["trend"] = list(trend4(out, price))
    return out


def _ratio_obj(ratio, prev_ratio=None):
    long_pct = round(ratio / (1 + ratio) * 100, 2)
    out = {"long_pct": long_pct, "short_pct": round(100 - long_pct, 2), "ratio": round(ratio, 2)}
    if prev_ratio is not None:
        out["prev_long_pct"] = round(prev_ratio / (1 + prev_ratio) * 100, 2)
    return out


def fetch_deriv(price):
    """Lay du lieu phai sinh: uu tien Binance Futures, tu chuyen sang OKX/Bybit neu may chu My bi chan 451."""
    # 1. Binance Futures
    try:
        prem = get_once("https://fapi.binance.com/fapi/v1/premiumIndex?symbol=BTCUSDT")
        oi = get_once("https://fapi.binance.com/fapi/v1/openInterest?symbol=BTCUSDT")
        oi_btc = float(oi["openInterest"])
        deriv = {
            "source": "Binance",
            "funding_pct": float(prem["lastFundingRate"]) * 100,
            "open_interest_btc": oi_btc,
            "open_interest_usd": round(oi_btc * price),
        }
        try:
            oih = get_once("https://fapi.binance.com/futures/data/openInterestHist?symbol=BTCUSDT&period=4h&limit=7")
            if oih:
                cur_oi = float(oih[-1]["sumOpenInterest"])
                deriv["open_interest_usd"] = round(float(oih[-1]["sumOpenInterestValue"]))
                if len(oih) >= 2 and float(oih[-2]["sumOpenInterest"]):
                    deriv["oi_chg_4h_pct"] = round((cur_oi / float(oih[-2]["sumOpenInterest"]) - 1) * 100, 2)
                if len(oih) >= 7 and float(oih[0]["sumOpenInterest"]):
                    deriv["oi_chg_24h_pct"] = round((cur_oi / float(oih[0]["sumOpenInterest"]) - 1) * 100, 2)
        except Exception:
            pass
        try:
            tp = get_once("https://fapi.binance.com/futures/data/topLongShortPositionRatio?symbol=BTCUSDT&period=4h&limit=2")
            if tp:
                last = tp[-1]
                deriv["top_pos"] = {
                    "long_pct": round(float(last["longAccount"]) * 100, 2),
                    "short_pct": round(float(last["shortAccount"]) * 100, 2),
                    "ratio": round(float(last["longShortRatio"]), 2),
                    "prev_long_pct": round(float(tp[-2]["longAccount"]) * 100, 2) if len(tp) >= 2 else None,
                }
        except Exception:
            pass
        try:
            ta = get_once("https://fapi.binance.com/futures/data/topLongShortAccountRatio?symbol=BTCUSDT&period=4h&limit=2")
            if ta:
                last = ta[-1]
                deriv["top_acc"] = {
                    "long_pct": round(float(last["longAccount"]) * 100, 2),
                    "short_pct": round(float(last["shortAccount"]) * 100, 2),
                    "ratio": round(float(last["longShortRatio"]), 2),
                }
        except Exception:
            pass
        try:
            ga = get_once("https://fapi.binance.com/futures/data/globalLongShortAccountRatio?symbol=BTCUSDT&period=4h&limit=2")
            if ga:
                last = ga[-1]
                deriv["global_acc"] = {
                    "long_pct": round(float(last["longAccount"]) * 100, 2),
                    "short_pct": round(float(last["shortAccount"]) * 100, 2),
                    "ratio": round(float(last["longShortRatio"]), 2),
                }
        except Exception:
            pass
        try:
            tk = get_once("https://fapi.binance.com/futures/data/takerlongshortRatio?symbol=BTCUSDT&period=4h&limit=2")
            if tk:
                last = tk[-1]
                deriv["taker"] = {
                    "ratio": round(float(last["buySellRatio"]), 2),
                    "buy_vol": round(float(last["buyVol"]), 1),
                    "sell_vol": round(float(last["sellVol"]), 1),
                }
        except Exception:
            pass
        return deriv
    except Exception:
        pass

    # 2. OKX Futures fallback (hoat dong tot tu may chu GitHub Actions My)
    try:
        fr = get_once("https://www.okx.com/api/v5/public/funding-rate?instId=BTC-USDT-SWAP")["data"][0]
        oi = get_once("https://www.okx.com/api/v5/public/open-interest?instType=SWAP&instId=BTC-USDT-SWAP")["data"][0]
        oi_btc = float(oi["oiCcy"])
        deriv = {
            "source": "OKX",
            "funding_pct": float(fr["fundingRate"]) * 100,
            "open_interest_btc": round(oi_btc, 2),
            "open_interest_usd": round(float(oi.get("oiUsd") or oi_btc * price)),
        }
        try:
            oih = get_once("https://www.okx.com/api/v5/rubik/stat/contracts/open-interest-history?instId=BTC-USDT-SWAP&period=4H&limit=7")["data"]
            if oih:
                cur_oi = float(oih[0][2])
                if len(oih) >= 2 and float(oih[1][2]):
                    deriv["oi_chg_4h_pct"] = round((cur_oi / float(oih[1][2]) - 1) * 100, 2)
                if len(oih) >= 7 and float(oih[-1][2]):
                    deriv["oi_chg_24h_pct"] = round((cur_oi / float(oih[-1][2]) - 1) * 100, 2)
        except Exception:
            pass
        try:
            tp = get_once("https://www.okx.com/api/v5/rubik/stat/contracts/long-short-position-ratio-contract-top-trader?instId=BTC-USDT-SWAP&period=4H&limit=2")["data"]
            if tp:
                deriv["top_pos"] = _ratio_obj(float(tp[0][1]), float(tp[1][1]) if len(tp) >= 2 else None)
        except Exception:
            pass
        try:
            ta = get_once("https://www.okx.com/api/v5/rubik/stat/contracts/long-short-account-ratio-contract-top-trader?instId=BTC-USDT-SWAP&period=4H&limit=2")["data"]
            if ta:
                deriv["top_acc"] = _ratio_obj(float(ta[0][1]))
        except Exception:
            pass
        try:
            ga = get_once("https://www.okx.com/api/v5/rubik/stat/contracts/long-short-account-ratio-contract?instId=BTC-USDT-SWAP&period=4H&limit=2")["data"]
            if ga:
                deriv["global_acc"] = _ratio_obj(float(ga[0][1]))
        except Exception:
            pass
        try:
            tk = get_once("https://www.okx.com/api/v5/rubik/stat/taker-volume-contract?instId=BTC-USDT-SWAP&period=4H&unit=1&limit=2")["data"]
            if tk:
                sell_v, buy_v = float(tk[0][1]), float(tk[0][2])
                if sell_v > 0:
                    deriv["taker"] = {"ratio": round(buy_v / sell_v, 2), "buy_vol": round(buy_v, 1), "sell_vol": round(sell_v, 1)}
        except Exception:
            pass
        return deriv
    except Exception:
        pass

    # 3. Bybit V5 fallback
    try:
        oih = get_once("https://api.bybit.com/v5/market/open-interest?category=linear&symbol=BTCUSDT&intervalTime=4h&limit=2")["result"]["list"]
        fr = get_once("https://api.bybit.com/v5/market/funding/history?category=linear&symbol=BTCUSDT&limit=1")["result"]["list"][0]
        oi_btc = float(oih[0]["openInterest"])
        deriv = {
            "source": "Bybit",
            "funding_pct": float(fr["fundingRate"]) * 100,
            "open_interest_btc": round(oi_btc, 2),
            "open_interest_usd": round(oi_btc * price),
        }
        if len(oih) >= 2 and float(oih[1]["openInterest"]):
            deriv["oi_chg_4h_pct"] = round((oi_btc / float(oih[1]["openInterest"]) - 1) * 100, 2)
        try:
            ls = get_once("https://api.bybit.com/v5/market/account-ratio?category=linear&symbol=BTCUSDT&period=4h&limit=2")["result"]["list"]
            if ls:
                b, s = float(ls[0]["buyRatio"]), float(ls[0]["sellRatio"])
                deriv["global_acc"] = {"long_pct": round(b * 100, 2), "short_pct": round(s * 100, 2), "ratio": round(b / s, 2) if s else 0}
                deriv["top_pos"] = deriv["global_acc"]
        except Exception:
            pass
        return deriv
    except Exception:
        return None


def snapshot():
    d = klines("1d", 400)
    h4 = klines("4h", 1000)  # du dai de EMA200 on dinh
    closes = [b["c"] for b in d]
    price = h4[-1]["c"]
    t24 = get("https://api.binance.com/api/v3/ticker/24hr?symbol=BTCUSDT")

    ema12, ema26 = ema_series(closes, 12), ema_series(closes, 26)
    macd = [a - b for a, b in zip(ema12, ema26)]
    sig = ema_series(macd, 9)
    s20 = sma(closes, 20)
    sd20 = (sum((c - s20) ** 2 for c in closes[-20:]) / 20) ** 0.5

    y = d[-2]  # nen ngay hom qua (da dong)
    P = (y["h"] + y["l"] + y["c"]) / 3
    pivots = {"P": P, "R1": 2 * P - y["l"], "S1": 2 * P - y["h"],
              "R2": P + (y["h"] - y["l"]), "S2": P - (y["h"] - y["l"])}

    hi, lo = swings(d[-120:])
    hi4, lo4 = swings(h4[-120:])
    levels = hi + lo + hi4 + lo4

    try:
        fng = get("https://api.alternative.me/fng/?limit=8")["data"]
        fear = {"value": int(fng[0]["value"]), "label": fng[0]["value_classification"],
                "week_ago": int(fng[-1]["value"])}
    except Exception:
        fear = None
    deriv = fetch_deriv(price)
    try:
        vnd = get("https://api.coingecko.com/api/v3/simple/price?ids=bitcoin&vs_currencies=vnd")["bitcoin"]["vnd"]
    except Exception:
        vnd = None

    h4info = h4_block(h4, price, d)
    h4info["vol"] = volume_block(h4, d, float(t24["quoteVolume"]))
    s50, s200 = sma(closes, 50), sma(closes, 200)
    s50p, s200p = sma(closes[:-1], 50), sma(closes[:-1], 200)
    return {
        "time": datetime.datetime.now(VN).isoformat(timespec="minutes"),
        "price": round(price, 2),
        "price_vnd": vnd,
        "change": {
            "h24": float(t24["priceChangePercent"]),
            "d7": (price / closes[-8] - 1) * 100,
            "d30": (price / closes[-31] - 1) * 100,
        },
        "range24": {"high": float(t24["highPrice"]), "low": float(t24["lowPrice"]),
                    "volume_usd": float(t24["quoteVolume"])},
        "ind": {
            "rsi_d": rsi(closes), "rsi_4h": rsi([b["c"] for b in h4]),
            "sma20": s20, "sma50": s50, "sma200": s200,
            "cross": ("golden" if s50 > s200 and s50p <= s200p else
                      "death" if s50 < s200 and s50p >= s200p else None),
            "macd": macd[-1], "macd_signal": sig[-1], "macd_hist": macd[-1] - sig[-1],
            "macd_hist_prev": macd[-2] - sig[-2],
            "bb_upper": s20 + 2 * sd20, "bb_lower": s20 - 2 * sd20,
            "atr": atr(d[-60:]), "atr_pct": atr(d[-60:]) / price * 100,
        },
        "pivots": {k: round(v) for k, v in pivots.items()},
        "resistance": cluster(levels, price, "up"),
        "support": cluster(levels, price, "down"),
        "fear": fear,
        "deriv": deriv,
        "h4": h4info,
        "closes": [[b["t"], round(b["c"])] for b in d[-120:]],
        "sma50_series": [round(sma(closes[:i], 50)) for i in range(len(closes) - 119, len(closes) + 1)],
        "sma200_series": [round(sma(closes[:i], 200)) for i in range(len(closes) - 119, len(closes) + 1)],
    }


def merge(entry_path):
    with open(entry_path, encoding="utf-8") as f:
        entry = json.load(f)
    if "snapshot" not in entry:
        entry["snapshot"] = snapshot()
    try:
        with open(DATA, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        data = {"bulletins": []}
    data["bulletins"] = [b for b in data["bulletins"] if b.get("date") != entry["date"]]
    data["bulletins"].insert(0, entry)
    # chi giu chuoi gia cho ban moi nhat, ban cu bo bot cho nhe
    for b in data["bulletins"][1:]:
        for key in ("closes", "sma50_series", "sma200_series"):
            b["snapshot"].pop(key, None)
        (b["snapshot"].get("h4") or {}).get("vol", {}).pop("bars", None)
        for key in ("closes", "ema20_series", "ema50_series"):
            (b["snapshot"].get("h4") or {}).pop(key, None)
    data["bulletins"] = data["bulletins"][:90]
    # nhip 4 gio: moi lan cap nhat ghi 1 dong, giu 7 ngay (42 lan)
    sn, h = entry["snapshot"], entry["snapshot"].get("h4") or {}
    v = h.get("vol") or {}
    row = {"time": sn["time"], "price": round(sn["price"]),
           "trend": (h.get("trend") or ["", ""])[0], "kind": (h.get("trend") or ["", ""])[1],
           "rsi": round(h.get("rsi", 0)), "vol_ratio": round(v.get("ratio", 0), 2),
           "vol_label": v.get("label", ""), "dir": v.get("dir", ""),
           "signals": len(h.get("signals") or [])}
    pulse = [r for r in data.get("pulse", []) if r["time"][:13] != row["time"][:13]]
    data["pulse"] = (pulse + [row])[-42:]
    data.pop("stats", None)  # phan thong ke qua khu da bo
    data["updated"] = entry["snapshot"]["time"]
    os.makedirs(os.path.dirname(DATA), exist_ok=True)
    with open(DATA, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    print(f"OK: {len(data['bulletins'])} ban tin, moi nhat {entry['date']}")


if __name__ == "__main__":
    if sys.argv[1:2] == ["snapshot"]:
        sys.stdout.reconfigure(encoding="utf-8")
        print(json.dumps(snapshot(), ensure_ascii=False, indent=1))
    elif sys.argv[1:2] == ["merge"]:
        merge(sys.argv[2])
    else:
        print(__doc__)
