# scanner_core.py
import time
from typing import List, Dict, Any, Optional
import requests
import pandas as pd
import numpy as np

PROPUBLICA_BASE = "https://projects.propublica.org/nonprofits/api/v2"
CHARITYNAV_BASE = "https://api.data.charitynavigator.org/v2"

def pp_search(state: Optional[str]=None, page:int=0) -> Dict[str,Any]:
    params = {}
    if state: params['state[id]'] = state.upper()
    params['page'] = page
    r = requests.get(f"{PROPUBLICA_BASE}/search.json", params=params, timeout=30)
    r.raise_for_status()
    return r.json()

def pp_org(ein: str) -> Dict[str,Any]:
    r = requests.get(f"{PROPUBLICA_BASE}/organizations/{int(ein)}.json", timeout=30)
    r.raise_for_status()
    return r.json()

def cn_rating(ein: str, api_key: Optional[str]) -> Optional[Dict[str,Any]]:
    if not api_key:
        return None
    params = {"search": ein, "pageSize": 1}
    headers = {"accept": "application/json", "x-api-key": api_key}
    try:
        r = requests.get(f"{CHARITYNAV_BASE}/Organizations", params=params, headers=headers, timeout=30)
        if r.status_code != 200:
            return None
        data = r.json()
        if isinstance(data, list) and len(data):
            org = data[0]
            return {
                "cn_rating": (org.get("currentRating") or {}).get("rating"),
                "cn_rating_max": (org.get("currentRating") or {}).get("ratingMax"),
                "cn_stars": (org.get("currentRating") or {}).get("starRating"),
                "cn_url": org.get("charityNavigatorURL"),
                "cn_orgid": org.get("organizationID"),
                "cn_orgname": org.get("charityName")
            }
        return None
    except Exception:
        return None

def safe_float(x):
    try:
        return float(x)
    except Exception:
        return np.nan

def compute_signals_from_filings(filings: List[Dict[str,Any]]) -> Dict[str,Any]:
    rows = []
    for f in filings:
        yr = f.get("tax_prd_yr")
        if yr is None: 
            continue
        yr = int(yr)
        rev = safe_float(f.get("totrevenue") or f.get("totrevnue") or f.get("totrcptperbks"))
        exp = safe_float(f.get("totfuncexpns"))
        net_assets = safe_float(f.get("netassetsend") or f.get("netassetseoy"))
        if np.isnan(net_assets):
            na = safe_float(f.get("totassetsend"))
            liab = safe_float(f.get("totliabend"))
            if not np.isnan(na) and not np.isnan(liab):
                net_assets = na - liab
        prog = safe_float(f.get("progexpenses") or f.get("programserviceexpnspb"))
        rows.append({"year": yr, "revenue": rev, "expenses": exp, "net_assets": net_assets, "program_expenses": prog})
    if not rows:
        return {}
    df = pd.DataFrame(rows).sort_values("year")
    recent = df.iloc[-1]
    prior = df.iloc[-2] if len(df) >= 2 else None

    yoy_rev_decline = np.nan
    if prior is not None and prior["revenue"] and recent["revenue"]:
        yoy_rev_decline = (recent["revenue"] - prior["revenue"]) / prior["revenue"]

    slope = np.nan
    if df["revenue"].notna().sum() >= 3:
        x = df["year"].to_numpy()
        y = df["revenue"].to_numpy()
        slope = np.polyfit(x, y, 1)[0]

    program_ratio = np.nan
    if recent["program_expenses"] and recent["expenses"]:
        program_ratio = recent["program_expenses"] / recent["expenses"]

    working_capital_ratio = np.nan
    if recent["net_assets"] and recent["expenses"]:
        working_capital_ratio = recent["net_assets"] / recent["expenses"]

    net_assets_negative = (recent["net_assets"] < 0) if pd.notna(recent["net_assets"]) else False

    score = 0
    notes = []
    if pd.notna(yoy_rev_decline) and yoy_rev_decline <= -0.10:
        score += 2; notes.append(f"YoY revenue decline {yoy_rev_decline:.0%}")
    if pd.notna(slope) and slope < 0:
        score += 2; notes.append("3-yr revenue trend negative")
    if pd.notna(program_ratio) and program_ratio < 0.60:
        score += 2; notes.append(f"Program expense ratio {program_ratio:.0%}")
    if pd.notna(working_capital_ratio) and working_capital_ratio < 0.25:
        score += 1; notes.append(f"Working capital ratio {working_capital_ratio:.2f}")
    if net_assets_negative:
        score += 1; notes.append("Net assets negative")

    return {
        "recent_year": int(recent["year"]),
        "revenue_recent": recent["revenue"],
        "expenses_recent": recent["expenses"],
        "net_assets_recent": recent["net_assets"],
        "program_expenses_recent": recent["program_expenses"],
        "yoy_rev_change": yoy_rev_decline,
        "rev_slope": slope,
        "program_ratio": program_ratio,
        "working_capital_ratio": working_capital_ratio,
        "net_assets_negative": net_assets_negative,
        "score_partial": score,
        "notes": "; ".join(notes)
    }

def scan_nonprofits(state: str, ntee_letters: List[str], limit: int=200, charitynav_key: Optional[str]="", sleep: float=0.3) -> pd.DataFrame:
    found = []
    page = 0
    pulled = 0
    while pulled < limit:
        res = pp_search(state=state, page=page)
        orgs = res.get("organizations", [])
        if not orgs:
            break
        for o in orgs:
            if ntee_letters:
                allowed = set([x.strip().upper() for x in ntee_letters if x.strip()])
                oc = (o.get("ntee_code") or "")
                if not oc or oc[0:1].upper() not in allowed:
                    continue
            found.append(o)
            pulled += 1
            if pulled >= limit:
                break
        page += 1
        if page >= res.get("num_pages", page+1):
            break
        time.sleep(sleep)

    rows = []
    for o in found:
        ein = str(o.get("ein"))
        city = (o.get("city") or "").title()
        state = (o.get("state") or "").upper()
        ntee_code = o.get("ntee_code")
        time.sleep(sleep)
        try:
            detail = pp_org(ein)
        except Exception:
            continue
        filings = detail.get("filings_with_data", []) or []
        sig = compute_signals_from_filings(filings) if filings else {}

        cn = cn_rating(ein, charitynav_key) if charitynav_key else None
        cn_score = 0
        cn_note = ""
        if cn:
            stars = cn.get("cn_stars")
            if isinstance(stars, (int, float)):
                if stars <= 2:
                    cn_score += 2; cn_note = f"CN stars {stars}"
            else:
                cn_score += 1; cn_note = "CN not rated/under review"

        total_score = (sig.get("score_partial", 0) or 0) + cn_score
        notes = "; ".join([x for x in [sig.get("notes",""), cn_note] if x])

        rows.append({
            "ein": ein,
            "name": detail.get("organization", {}).get("name") or o.get("name"),
            "city": city,
            "state": state,
            "ntee_code": ntee_code,
            "recent_year": sig.get("recent_year"),
            "revenue_recent": sig.get("revenue_recent"),
            "expenses_recent": sig.get("expenses_recent"),
            "net_assets_recent": sig.get("net_assets_recent"),
            "program_expenses_recent": sig.get("program_expenses_recent"),
            "yoy_rev_change": sig.get("yoy_rev_change"),
            "rev_slope": sig.get("rev_slope"),
            "program_ratio": sig.get("program_ratio"),
            "working_capital_ratio": sig.get("working_capital_ratio"),
            "net_assets_negative": sig.get("net_assets_negative"),
            "cn_stars": cn.get("cn_stars") if cn else None,
            "cn_url": cn.get("cn_url") if cn else None,
            "total_distress_score": total_score,
            "flags": notes
        })

    if not rows:
        return pd.DataFrame()

    df = pd.DataFrame(rows)
    df.sort_values(["total_distress_score","yoy_rev_change"], ascending=[False, True], inplace=True)
    return df
