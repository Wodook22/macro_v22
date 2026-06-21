# data/news.py — 지정학/뉴스 리스크 자동 점수 (§4)
# 429 대응: TTL 증가 + 재시도 지연 + 카테고리 간 순차 지연
import time
import urllib.parse
import requests
import pandas as pd
import streamlit as st

from core.config import NEWS_CATEGORIES
from core.utils import record

_GDELT_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; MacroQuant/1.0)"}


@st.cache_data(ttl=21600, show_spinner=False)  # 1시간→6시간 (GDELT 429 근본 해결)
def gdelt_category_score(category: str) -> dict | None:
    """최근 7일 기사비율 / 직전 90일 평균 → 0~100 점수"""
    kws = NEWS_CATEGORIES[category]
    q = " OR ".join(f'"{k}"' if " " in k else k for k in kws)
    url = ("https://api.gdeltproject.org/api/v2/doc/doc?"
           + urllib.parse.urlencode({"query": f"({q}) sourcelang:eng",
                                     "mode": "timelinevol",
                                     "timespan": "4months",
                                     "format": "json"}))
    last_err = None
    for attempt in range(3):
        try:
            r = requests.get(url, timeout=25, headers=_GDELT_HEADERS)
            r.raise_for_status()
            tl = r.json().get("timeline", [])
            if not tl:
                raise RuntimeError("timeline 없음")
            data = pd.DataFrame(tl[0]["data"])
            data["date"] = pd.to_datetime(data["date"].str[:8])
            s = data.set_index("date")["value"].astype(float).sort_index()
            recent = s.tail(7).mean()
            base = s.iloc[:-7].mean()
            ratio = recent / base if base else 1.0
            score = float(min(100, max(0, 50 * ratio)))
            record(f"GDELT:{category}", True)
            return {"score": round(score), "ratio": round(ratio, 2), "series": s}
        except Exception as e:                   # noqa: BLE001
            last_err = e
            if "429" in str(e) and attempt < 2:
                time.sleep(4 * (attempt + 1))
                continue
            break
    record(f"GDELT:{category}", False, str(last_err)[:80])
    return None


@st.cache_data(ttl=3600, show_spinner=False)   # 30분→1시간
def rss_headlines(category: str, n: int = 6) -> list[dict]:
    import feedparser
    kws = NEWS_CATEGORIES[category]
    q = urllib.parse.quote(" OR ".join(f'"{k}"' for k in kws))
    feed = feedparser.parse(
        f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en")
    out = []
    for e in feed.entries[:n]:
        out.append({"title": e.get("title", ""), "link": e.get("link", ""),
                    "published": e.get("published", "")})
    record(f"RSS:{category}", bool(out), f"{len(out)}건")
    return out


def total_geo_score(cat_scores: dict[str, int | None]) -> tuple[int, str]:
    """카테고리 평균 → (0~100, Low/Medium/High). 전쟁/분쟁 가중 1.5배
    일부 카테고리 실패(429)시 가용 데이터로 계산, 전체 실패 시 Medium(50) 반환"""
    vals, wts = [], []
    for cat, sc in cat_scores.items():
        if sc is None:
            continue
        w = 1.5 if cat == "전쟁/분쟁" else 1.0
        vals.append(sc * w)
        wts.append(w)
    if not wts:
        return 50, "Medium"
    score = int(sum(vals) / sum(wts))
    label = "Low" if score < 45 else ("Medium" if score < 65 else "High")
    return score, label
