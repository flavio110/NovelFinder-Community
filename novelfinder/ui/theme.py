"""Applies NovelFinder's CSS theme to the current Streamlit page."""
from __future__ import annotations

_CSS = """
<style>
.block-container { padding-top: 2rem; }
[data-testid="stMetricValue"] { font-size: 1.4rem; }
</style>
"""


def apply_novelfinder_theme(st) -> None:
    st.markdown(_CSS, unsafe_allow_html=True)
