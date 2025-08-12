# app.py
import streamlit as st
import pandas as pd
from scanner_core import scan_nonprofits

st.set_page_config(page_title="Nonprofit Distress Scanner", page_icon="📉", layout="wide")
st.title("📉 Nonprofit Distress Scanner")
st.caption("Point-and-click tool to flag nonprofits that may be financially struggling using Form 990 data.")

with st.sidebar:
    st.header("Filters")
    state = st.text_input("US State (2-letter)", value="NY", max_chars=2).upper()
    ntee_letters = st.multiselect(
        "NTEE Major Letters",
        options=list("ABCDEFGHIJKLMNOPQRSTUVWXYZ"),
        default=["A","B","E","P","S","T"],
        help="A=Arts, B=Education, E=Health, P=Human Services, S=Community, T=Philanthropy, etc."
    )
    limit = st.slider("Max orgs to evaluate", min_value=50, max_value=1000, value=300, step=50)
    charitynav_key = st.text_input("Charity Navigator API Key (optional)", type="password")
    run = st.button("Run Scan", type="primary")

if run:
    with st.spinner("Scanning nonprofits…"):
        df = scan_nonprofits(state=state, ntee_letters=ntee_letters, limit=limit, charitynav_key=charitynav_key, sleep=0.25)
    if df.empty:
        st.warning("No organizations found with those filters. Try widening your search.")
    else:
        st.success(f"Evaluated {len(df)} organizations.")
        st.metric("Flagged (score ≥ 3)", int((df['total_distress_score'] >= 3).sum()))
        st.metric("Median Program Ratio", round(df['program_ratio'].median(skipna=True), 2) if 'program_ratio' in df else None)

        show_cols = [
            "name","city","state","ntee_code","recent_year",
            "revenue_recent","expenses_recent","net_assets_recent",
            "program_ratio","working_capital_ratio","yoy_rev_change","cn_stars",
            "total_distress_score","flags","ein","cn_url"
        ]
        existing = [c for c in show_cols if c in df.columns]
        st.dataframe(df[existing], use_container_width=True, hide_index=True)

        full_csv = df.to_csv(index=False).encode("utf-8")
        flagged = df[df["total_distress_score"] >= 3]
        flagged_csv = flagged.to_csv(index=False).encode("utf-8")
        st.download_button("Download Full CSV", data=full_csv, file_name="nonprofit_distress_results.csv", mime="text/csv")
        st.download_button("Download Flagged CSV (Score ≥ 3)", data=flagged_csv, file_name="nonprofit_distress_summary.csv", mime="text/csv")
else:
    st.info("Choose your filters in the sidebar and click Run Scan.")

st.caption("Form 990 data is typically 12–24 months lagged. Use this as a lead-gen heuristic and verify with the org.")
