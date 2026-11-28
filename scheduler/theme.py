"""Look and feel for the demo app: CSS, the banner, and the step indicator.

The style is meant to work in both Streamlit's light and dark mode, so it
never sets the page's background colour or its text colour. Instead:

    * the page keeps its own base colour, with a soft translucent colour wash
      laid over it (a background *image*, which sits on top of the base)
    * cards and metric boxes use translucent grey, which reads as a slightly
      lighter panel on dark and a slightly darker one on light
    * the only fixed colours are on elements that carry their own background:
      the banner and the primary buttons (white text on a colour gradient)

Selectors that depend on Streamlit's internals are listed alongside simpler
ones, so if a Streamlit update renames one, the page just loses that
decoration and stays usable.
"""

from __future__ import annotations

from html import escape

ACCENT = "#6366f1"   # indigo
TEAL = "#14b8a6"

STEPS = ["Describe your day", "Your schedule", "Handle changes"]

CSS = f"""
<style>
.stApp {{
  background-image:
    radial-gradient(circle at 8% 0%, rgba(99,102,241,0.20), transparent 38%),
    radial-gradient(circle at 92% 8%, rgba(20,184,166,0.16), transparent 36%);
  background-attachment: fixed;
}}
.block-container {{ padding-top: 2rem; max-width: 1200px; }}

/* buttons */
.stButton > button, .stDownloadButton > button {{
  border-radius: 12px;
  border: 1px solid rgba(99,102,241,0.55);
  font-weight: 600;
  transition: transform .12s ease, box-shadow .12s ease, border-color .12s ease;
}}
.stButton > button:hover, .stDownloadButton > button:hover {{
  transform: translateY(-1px);
  border-color: rgba(99,102,241,0.95);
  box-shadow: 0 6px 16px rgba(99,102,241,0.28);
}}
.stButton > button[kind="primary"],
button[data-testid="stBaseButton-primary"] {{
  background: linear-gradient(135deg, {ACCENT}, {TEAL});
  color: white;
  border: none;
}}

/* cards and metric boxes */
div[data-testid="stVerticalBlockBorderWrapper"] {{
  border-radius: 16px;
  background: rgba(127,127,127,0.06);
}}
div[data-testid="stMetric"] {{
  background: rgba(127,127,127,0.08);
  border: 1px solid rgba(127,127,127,0.18);
  border-radius: 14px;
  padding: 12px 16px;
}}

/* banner */
.sra-banner {{
  border-radius: 18px;
  padding: 1.4rem 1.6rem;
  margin-bottom: 1rem;
  background: linear-gradient(135deg, {ACCENT} 0%, {TEAL} 100%);
}}
.sra-banner h1 {{ margin: 0; font-size: 2rem; color: white !important; }}
.sra-banner p {{ margin: .3rem 0 0; opacity: .92; color: white !important; }}

/* step indicator */
.sra-steps {{ display: flex; gap: .6rem; flex-wrap: wrap; margin: .2rem 0 1rem; }}
.sra-step {{
  padding: .35rem .9rem;
  border-radius: 999px;
  border: 1px solid rgba(127,127,127,0.35);
  background: rgba(127,127,127,0.08);
  font-size: .9rem;
}}
.sra-step.active {{
  border-color: {ACCENT};
  background: rgba(99,102,241,0.18);
  font-weight: 600;
}}
.sra-step.done {{
  border-color: {TEAL};
  background: rgba(20,184,166,0.16);
}}
</style>
"""


def banner_html(title: str, subtitle: str) -> str:
    return (
        '<div class="sra-banner">'
        f"<h1>{escape(title)}</h1>"
        f"<p>{escape(subtitle)}</p>"
        "</div>"
    )


def steps_html(current: int) -> str:
    """The three-step indicator. `current` is 1, 2 or 3; earlier steps are
    shown as done."""
    pills = []
    for number, name in enumerate(STEPS, start=1):
        state = "done" if number < current else "active" if number == current else ""
        mark = "✓" if state == "done" else str(number)
        classes = f"sra-step {state}".strip()
        pills.append(f'<span class="{classes}">{mark} · {escape(name)}</span>')
    return '<div class="sra-steps">' + "".join(pills) + "</div>"
