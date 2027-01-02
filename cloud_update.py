"""Cap nhat Ban tin Bitcoin 4H 100% tren dam may (GitHub Actions).

Luong chay:
1. Lay snapshot gia spot + chi bao 4H + phai sinh (Binance -> OKX -> Bybit) qua collect.snapshot().
2. Quet tin nhan 12h (hoac 24h neu it tin) tu 18 kenh Telegram trong channels.json bang Telethon StringSession.
3. Goi Gemini API (gemini-2.5-flash, co Google Search grounding) de phan tich ngu canh, tong hop Dong thuan Long/Short (>= 3 nguon -> alert) va tao entry.json.
4. Gop vao data.json bang collect.merge(). Neu Gemini loi, van giu ban tin gan nhat va cap nhat so lieu gia/4H/phai sinh moi nhat de app khong bi cu.
"""
import asyncio
import datetime
import json
import os
import re
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

import collect

sys.stdout.reconfigure(encoding="utf-8")

HERE = Path(__file__).resolve().parent
DATA_PATH = HERE / "data.json"
CHANNELS_PATH = HERE / "channels.json"
VN = datetime.timezone(datetime.timedelta(hours=7))


async def fetch_telegram_digest() -> str:
    api_id = os.environ.get("TELEGRAM_API_ID", "").strip()
    api_hash = os.environ.get("TELEGRAM_API_HASH", "").strip()
    session_str = os.environ.get("TELEGRAM_STRING_SESSION", "").strip()
    if not (api_id and api_hash and session_str):
        print("TELEGRAM: Thieu TELEGRAM_API_ID / API_HASH / STRING_SESSION -> bo qua Telegram.")
        return ""
    if not CHANNELS_PATH.exists():
        return ""

    from telethon import TelegramClient
    from telethon.sessions import StringSession

    channels = json.loads(CHANNELS_PATH.read_text(encoding="utf-8"))
    client = TelegramClient(StringSession(session_str), int(api_id), api_hash)
    await client.connect()
    if not await client.is_user_authorized():
        print("TELEGRAM: Phien StringSession het han hoac khong hop le.")
        await client.disconnect()
        return ""

    try:
        for hours in (12, 24):
            since = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=hours)
            blocks = []
            total = 0
            for ch in channels:
                handle = ch["chat"]
                label = ch.get("label", handle)
                tier = ch.get("tier", "vn").upper()
                try:
                    entity = await client.get_entity(handle)
                    msgs = []
                    async for m in client.iter_messages(entity, limit=6):
                        if m.date and m.date < since:
                            break
                        txt = (m.message or "").strip()
                        if not txt:
                            continue
                        dt_vn = m.date.astimezone(VN).strftime("%d/%m %H:%M")
                        msgs.append(f"[{dt_vn}] {txt[:420]}")
                    if msgs:
                        msgs.reverse()
                        total += len(msgs)
                        blocks.append(f"--- [{tier}] {label} ({handle}) ---\n" + "\n".join(msgs))
                except Exception as e:
                    print(f"TELEGRAM WARN {handle}: {type(e).__name__}")
            if total >= 3 or hours == 24:
                print(f"TELEGRAM OK: {total} tin moi trong {hours}h qua tu {len(blocks)} kenh.")
                return f"CUA SO QUET TELEGRAM: {hours} gio qua ({total} tin)\n\n" + "\n\n".join(blocks)[:14000]
        return ""
    finally:
        await client.disconnect()


def compact_snapshot(snap: dict) -> dict:
    h4 = snap.get("h4") or {}
    vol = h4.get("vol") or {}
    t0 = datetime.datetime.fromtimestamp(vol["t"] / 1000, VN).strftime("%H:%M") if vol.get("t") else "?"
    t1 = datetime.datetime.fromtimestamp((vol["t"] + 14400000) / 1000, VN).strftime("%H:%M") if vol.get("t") else "?"
    return {
        "time": snap["time"],
        "price": snap["price"],
        "change": {k: round(v, 2) for k, v in (snap.get("change") or {}).items()},
        "range24": {k: round(v, 2) for k, v in (snap.get("range24") or {}).items()},
        "ind": {k: (round(v, 2) if isinstance(v, float) else v) for k, v in (snap.get("ind") or {}).items()},
        "pivots": snap.get("pivots"),
        "resistance": snap.get("resistance"),
        "support": snap.get("support"),
        "fear": snap.get("fear"),
        "deriv": snap.get("deriv"),
        "h4": {
            "trend": h4.get("trend"),
            "rsi": round(h4.get("rsi", 0), 1),
            "rsi_prev": round(h4.get("rsi_prev", 0), 1),
            "ema20": round(h4.get("ema20", 0)),
            "ema50": round(h4.get("ema50", 0)),
            "ema200": round(h4.get("ema200", 0)),
            "atr": round(h4.get("atr", 0)),
            "high7d": h4.get("high7d"),
            "low7d": h4.get("low7d"),
            "resistance": h4.get("resistance"),
            "support": h4.get("support"),
            "signals": h4.get("signals"),
            "highlight": h4.get("highlight"),
            "candle_window": f"{t0}-{t1}",
            "vol": {
                "label": vol.get("label"),
                "ratio": round(vol.get("ratio", 0), 2),
                "dir": vol.get("dir"),
                "move_pct": round(vol.get("move_pct", 0), 2),
                "o": round(vol.get("o", 0)),
                "c": round(vol.get("c", 0)),
            },
        },
    }


def extract_json(text: str) -> dict:
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if m:
        text = m.group(1)
    else:
        i, j = text.find("{"), text.rfind("}")
        if i != -1 and j > i:
            text = text[i : j + 1]
    return json.loads(text)


def discover_gemini_models(api_key: str) -> list[str]:
    defaults = ["gemini-2.5-flash", "gemini-flash-latest", "gemini-2.5-flash-lite", "gemini-2.0-flash"]
    try:
        req = urllib.request.Request(
            "https://generativelanguage.googleapis.com/v1beta/models?pageSize=100",
            headers={"x-goog-api-key": api_key},
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.loads(r.read().decode("utf-8"))
        cands = []
        for m in data.get("models", []):
            name = (m.get("name") or "").replace("models/", "")
            methods = m.get("supportedGenerationMethods") or []
            if "generateContent" in methods and "flash" in name.lower() and "tts" not in name.lower() and "image" not in name.lower() and "audio" not in name.lower():
                cands.append(name)
        if cands:
            cands.sort(key=lambda s: ("latest" not in s, "lite" in s, "preview" in s, s), reverse=False)
            # Uu tien ban flash moi nhat (3.x -> 2.5 -> 2.0)
            preferred = [m for m in cands if any(v in m for v in ("gemini-3", "gemini-2.5-flash", "gemini-flash-latest"))]
            rest = [m for m in cands if m not in preferred]
            out = (preferred + rest)[:6]
            print("GEMINI MODELS DISCOVERED:", ", ".join(out))
            return out
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", "replace")[:220]
        print(f"GEMINI LIST MODELS ERR ({e.code}): {err_body}")
    except Exception as e:
        print(f"GEMINI LIST MODELS ERR: {type(e).__name__}: {str(e)[:120]}")
    return defaults


def call_gemini(prompt: str, api_key: str) -> dict:
    models = discover_gemini_models(api_key)
    last_err = None
    for model in models:
        for use_search in (True, False):
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            body = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.3},
            }
            if use_search:
                body["tools"] = [{"google_search": {}}]
            else:
                body["generationConfig"]["responseMimeType"] = "application/json"
            req = urllib.request.Request(
                url,
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=90) as r:
                    resp = json.loads(r.read().decode("utf-8"))
                parts = resp["candidates"][0]["content"]["parts"]
                raw_text = "\n".join(p.get("text", "") for p in parts if "text" in p)
                obj = extract_json(raw_text)
                print(f"GEMINI OK: model={model}, google_search={use_search}")
                return obj
            except urllib.error.HTTPError as e:
                err_body = e.read().decode("utf-8", "replace")[:220]
                last_err = f"HTTP {e.code}: {err_body}"
                print(f"GEMINI WARN ({model}, search={use_search}): {last_err}")
                if e.code in (400, 401, 403) and ("API key" in err_body or "API_KEY" in err_body):
                    raise RuntimeError(last_err)
            except Exception as e:
                last_err = e
                print(f"GEMINI WARN ({model}, search={use_search}): {type(e).__name__}: {str(e)[:120]}")
    raise RuntimeError(f"Gemini that bai: {last_err}")


def build_prompt(snap_small: dict, prev_bulletin: dict, last_pulse: list, tg_text: str) -> str:
    today = snap_small["time"][:10]
    prev_news = (prev_bulletin or {}).get("news") or []
    prev_events = (prev_bulletin or {}).get("events") or []
    prev_views = (prev_bulletin or {}).get("views") or []
    return f"""Bạn là biên tập viên Bản tin Bitcoin 4H tiếng Việt. Hãy tổng hợp dữ liệu thật dưới đây và trả về DUY NHẤT 1 đối tượng JSON hợp lệ (không giải thích ngoài JSON).

NGUYÊN TẮC BẮT BUỘC:
- Tiếng Việt tự nhiên, ngắn gọn, dễ đọc trên điện thoại. Số viết kiểu VN (47.266 USD, -3,4%, 1,91 lần), ngày dạng DD/MM.
- Mọi con số giá/chỉ báo/khối lượng/phái sinh PHẢI lấy đúng từ SNAPSHOT. Không bịa số liệu, không bịa URL.
- Không khẳng định "khối lượng lớn = đáng tin hơn". Tuyệt đối không đưa SĐT, thông tin cá nhân vào JSON.
- Đọc hiểu ngữ cảnh các tin Telegram + dữ liệu phái sinh (deriv) + tin web tìm được để lập mục `consensus`:
  + Mỗi nguồn đánh giá `side`: "Long" | "Short" | "Trung lập" và `kind`: "Kèo ngắn hạn" | "Xu hướng" | "On-chain" | "Phái sinh".
  + Ghi rõ `source`, `tier` ("Nhóm VN"|"Tổ chức"|"Chuyên gia"|"Dữ liệu"), `zone` (vùng giá nếu có), `time` ("DD/MM HH:MM"), `note` (1 câu ngắn đúng ý nguồn).
  + Luôn đưa 1 mục từ dữ liệu phái sinh sàn (`deriv.source` Futures) vào `consensus.items`.
  + Nếu có >= 3 nguồn cùng chiều "Long" hoặc >= 3 nguồn cùng chiều "Short", đặt `"alert": true`, `"direction": "Long"|"Short"`, `"count": <số nguồn>`. Ngược lại `"alert": false`.
- `scenarios` gồm đúng 3 mục `up`, `side`, `down` bám sát mốc resistance/support/pivots/EMA thật từ SNAPSHOT.
- `news` (3-4 tin mới nhất, có thể giữ lại tin cũ còn mới trong 2-3 ngày + thêm tin mới từ Telegram/Google Search, URL dùng https://t.me/... cho tin Telegram hoặc URL thật), `views` (3-4 nhận định tổ chức/chuyên gia), `events` (2-4 sự kiện vĩ mô sắp tới).

CẤU TRÚC JSON BẮT BUỘC:
{{
  "date": "{today}",
  "headline": "1 câu súc tích nêu giá, biến động và điểm quan trọng nhất lúc này",
  "summary": "2 câu tóm tắt ngắn gọn bối cảnh",
  "update": "1-2 câu điều MỚI trong 4 giờ qua (nến 4H vừa đóng, khối lượng mấy lần TB, xu hướng 4H có đổi so với pulse trước không, tín hiệu mới)",
  "consensus": {{
    "window": "12 giờ qua",
    "alert": false,
    "direction": "Long|Short|Trung lập",
    "count": 0,
    "summary": "1-2 câu tóm tắt đồng thuận Long/Short và đối chiếu phái sinh",
    "items": [
      {{"source": "...", "tier": "...", "kind": "...", "side": "Long|Short|Trung lập", "zone": "...", "time": "DD/MM HH:MM", "note": "..."}}
    ]
  }},
  "scenarios": [
    {{"kind": "up", "title": "...", "cond": "...", "then": "..."}},
    {{"kind": "side", "title": "...", "cond": "...", "then": "..."}},
    {{"kind": "down", "title": "...", "cond": "...", "then": "..."}}
  ],
  "watch": ["2-3 ý ngắn cần theo dõi"],
  "events": [{{"date": "DD/MM", "text": "..."}}],
  "news": [{{"title": "...", "note": "...", "source": "...", "url": "https://..."}}],
  "views": [{{"source": "...", "stance": "Tăng|Giảm|Trung lập", "text": "...", "url": "https://..."}}]
}}

=== SNAPSHOT HIỆN TẠI ===
{json.dumps(snap_small, ensure_ascii=False)}

=== PULSE 3 LẦN GẦN NHẤT ===
{json.dumps(last_pulse, ensure_ascii=False)}

=== TIN & SỰ KIỆN TỪ BẢN TRƯỚC (giữ lại nếu còn mới) ===
{json.dumps({"news": prev_news[:4], "events": prev_events[:4], "views": prev_views[:4]}, ensure_ascii=False)}

=== TIN NHẮN TELEGRAM GẦN NHẤT ===
{tg_text or "(Không có tin Telegram mới)"}
"""


def normalize_entry(entry: dict, snap_small: dict, prev_bulletin: dict) -> dict:
    entry["date"] = snap_small["time"][:10]
    entry.pop("snapshot", None)
    # Tinh lai so dem dong thuan chinh xac
    c = entry.get("consensus")
    if isinstance(c, dict) and isinstance(c.get("items"), list) and c["items"]:
        L = sum(1 for x in c["items"] if x.get("side") == "Long")
        S = sum(1 for x in c["items"] if x.get("side") == "Short")
        c["alert"] = max(L, S) >= 3
        if L > S:
            c["direction"], c["count"] = "Long", L
        elif S > L:
            c["direction"], c["count"] = "Short", S
        else:
            c["direction"], c["count"] = "Trung lập", max(L, S)
    for k in ("news", "views", "events", "watch", "scenarios"):
        if not entry.get(k) and prev_bulletin and prev_bulletin.get(k):
            entry[k] = prev_bulletin[k]
    return entry


def fallback_entry(snap_small: dict, prev_bulletin: dict) -> dict:
    """Neu thieu GEMINI_API_KEY hoac API loi: giu nguyen ban tin gan nhat nhung cap nhat gia/4H/phai sinh moi."""
    base = dict(prev_bulletin or {})
    base.pop("snapshot", None)
    base["date"] = snap_small["time"][:10]
    v = snap_small["h4"]["vol"]
    tr = (snap_small["h4"]["trend"] or ["", ""])[0]
    p_str = f"{round(snap_small['price']):,}".replace(",", ".")
    base["update"] = (
        f"Nến 4H {v['candle_window'] if 'candle_window' in v else snap_small['h4']['candle_window']} "
        f"{'tăng' if v['dir']=='up' else 'giảm'} {v['move_pct']:+.1f}% ".replace(".", ",")
        + f"với khối lượng {v['label'].lower()} ({v['ratio']:.2f}× TB 7 ngày). Xu hướng 4H: {tr}, giá hiện {p_str} USD."
    )
    if not base.get("headline"):
        base["headline"] = f"Bitcoin giao dịch quanh {p_str} USD, xu hướng 4H: {tr}."
    return base


def main() -> None:
    snap = collect.snapshot()
    snap_small = compact_snapshot(snap)
    print(f"SNAPSHOT OK: {snap_small['time']} | BTC ${snap_small['price']} | deriv={ (snap_small.get('deriv') or {}).get('source') }")

    prev_data = json.loads(DATA_PATH.read_text(encoding="utf-8")) if DATA_PATH.exists() else {"bulletins": [], "pulse": []}
    prev_bulletin = (prev_data.get("bulletins") or [{}])[0]
    last_pulse = (prev_data.get("pulse") or [])[-3:]

    tg_text = asyncio.run(fetch_telegram_digest())
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()

    if gemini_key:
        try:
            prompt = build_prompt(snap_small, prev_bulletin, last_pulse, tg_text)
            entry = call_gemini(prompt, gemini_key)
            entry = normalize_entry(entry, snap_small, prev_bulletin)
        except Exception as e:
            print(f"FALLBACK (Gemini error): {e}")
            entry = fallback_entry(snap_small, prev_bulletin)
    else:
        print("GEMINI: Thieu GEMINI_API_KEY -> dung che do cap nhat so lieu (fallback).")
        entry = fallback_entry(snap_small, prev_bulletin)

    entry["snapshot"] = snap
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tf:
        json.dump(entry, tf, ensure_ascii=False)
        tmp_path = tf.name
    try:
        collect.merge(tmp_path)
    finally:
        Path(tmp_path).unlink(missing_ok=True)


if __name__ == "__main__":
    main()
