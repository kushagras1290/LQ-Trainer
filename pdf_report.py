"""
pdf_report.py — PDF generation Blueprint.
Exports: generate_pdf_report(), download_fonts(), pdf_report_bp.
"""
from __future__ import annotations

import urllib.request
from pathlib import Path

from fpdf import FPDF
from flask import Blueprint, jsonify, request, send_file

from config import ADMIN_HASH, REPORTS_DIR
from personalities import PERSONALITIES
from session_store import load_session, sessions

pdf_report_bp = Blueprint("pdf_report", __name__)

_FONTS_DIR = Path("/var/data/fonts")

# ---------------------------------------------------------------------------
# Font bootstrap
# ---------------------------------------------------------------------------


def download_fonts() -> bool:
    """Download Noto Sans font for Unicode support — runs once on startup."""
    _FONTS_DIR.mkdir(exist_ok=True, parents=True)
    font_file = _FONTS_DIR / "NotoSans-Regular.ttf"
    if font_file.exists():
        return True

    urls = [
        (
            "https://cdn.jsdelivr.net/gh/notofonts/notofonts.github.io/fonts/NotoSans/hinted/ttf/NotoSans-Regular.ttf",
            "https://cdn.jsdelivr.net/gh/notofonts/notofonts.github.io/fonts/NotoSans/hinted/ttf/NotoSans-Bold.ttf",
        ),
        (
            "https://raw.githubusercontent.com/googlefonts/noto-fonts/main/hinted/ttf/NotoSans/NotoSans-Regular.ttf",
            "https://raw.githubusercontent.com/googlefonts/noto-fonts/main/hinted/ttf/NotoSans/NotoSans-Bold.ttf",
        ),
    ]
    for url_regular, url_bold in urls:
        try:
            urllib.request.urlretrieve(url_regular, str(font_file))
            urllib.request.urlretrieve(url_bold, str(_FONTS_DIR / "NotoSans-Bold.ttf"))
            print("[INFO] Downloaded Unicode fonts successfully")
            return True
        except Exception:
            continue

    print("[WARN] Could not download fonts. PDF will use ASCII only.")
    return False


# ---------------------------------------------------------------------------
# PDF helpers
# ---------------------------------------------------------------------------


def sanitize_text(text: str | None, ascii_only: bool = False) -> str:
    """Clean text for PDF rendering — keep unicode unless ascii_only=True."""
    if not text:
        return ""
    replacements = {
        "\u2014": "-", "\u2013": "-",
        "\u201c": '"', "\u201d": '"',
        "\u2018": "'", "\u2019": "'",
        "\u2026": "...",
        "\x00": "",
    }
    for old, new in replacements.items():
        text = text.replace(old, new)
    if ascii_only:
        text = text.encode("ascii", "replace").decode("ascii")
    return text


def setup_pdf_with_unicode() -> tuple[FPDF, str]:
    """Create FPDF instance with best available Unicode font."""
    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.set_margins(left=15, top=15, right=15)

    local_regular = _FONTS_DIR / "NotoSans-Regular.ttf"
    local_bold = _FONTS_DIR / "NotoSans-Bold.ttf"

    if local_regular.exists():
        try:
            pdf.add_font("UniFont", "", str(local_regular), uni=True)
            pdf.add_font(
                "UniFont", "B",
                str(local_bold) if local_bold.exists() else str(local_regular),
                uni=True,
            )
            return pdf, "UniFont"
        except Exception:
            pass

    system_font_pairs = [
        (
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        ),
        (
            "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
        ),
    ]
    for font_regular, font_bold in system_font_pairs:
        if Path(font_regular).exists():
            try:
                pdf.add_font("UniFont", "", font_regular, uni=True)
                if Path(font_bold).exists():
                    pdf.add_font("UniFont", "B", font_bold, uni=True)
                else:
                    pdf.add_font("UniFont", "B", font_regular, uni=True)
                return pdf, "UniFont"
            except Exception:
                continue

    return pdf, "Helvetica"


# ---------------------------------------------------------------------------
# PDF generation
# ---------------------------------------------------------------------------


def generate_pdf_report(session_id: str) -> str:
    """Generate comprehensive PDF report with all evaluation details."""
    session = sessions[session_id]
    grading = session.get("grading", {})
    personality = PERSONALITIES.get(
        session.get("personality"),
        {"name": "Unknown", "stone_english": "Unknown", "stone_hindi": "Unknown"},
    )
    duration = max(session.get("duration", 0), 0)
    trainee_name: str = session.get("trainee_name", "Unknown")

    def safe_get(obj: dict, path: str, default: str = "N/A") -> object:
        if not isinstance(obj, dict):
            return default
        current = obj
        for key in path.split("."):
            if isinstance(current, dict):
                current = current.get(key)
                if current is None:
                    return default
            else:
                return default
        return current if current is not None else default

    def safe_score(score: object, default: float = 0.0) -> float:
        try:
            return max(0.0, min(100.0, float(score)))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return default

    pdf, font_name = setup_pdf_with_unicode()
    ascii_only = font_name == "Helvetica"
    pdf.add_page()

    def clean(text: object) -> str:
        if text is None:
            return "N/A"
        return sanitize_text(str(text), ascii_only=ascii_only)

    ew = pdf.w - pdf.l_margin - pdf.r_margin  # effective width

    # ---- PAGE 1: SUMMARY ----

    pdf.set_font(font_name, "B", 22)
    pdf.set_text_color(51, 51, 51)
    pdf.cell(0, 12, "Lead Qualification Report", ln=True, align="C")

    pdf.set_font(font_name, "B", 14)
    pdf.set_text_color(102, 126, 234)
    pdf.cell(0, 8, clean(f"Trainee: {trainee_name}"), ln=True, align="C")

    mode = session.get("mode", "Amateur")
    pdf.set_font(font_name, "", 10)
    pdf.set_text_color(120, 120, 120)
    created_at = session.get("created_at", "")
    date_str = created_at[:10] if created_at else "Unknown"
    pdf.cell(
        0, 6,
        f"Mode: {mode} | Duration: {duration // 60}m {duration % 60}s | Date: {date_str}",
        ln=True, align="C",
    )
    pdf.ln(8)

    # Overall score
    overall_score = safe_score(grading.get("overall_score", 0))
    grade = grading.get("grade", "F")

    pdf.set_font(font_name, "B", 48)
    if overall_score >= 75:
        pdf.set_text_color(39, 174, 96)
    elif overall_score >= 50:
        pdf.set_text_color(241, 196, 15)
    else:
        pdf.set_text_color(231, 76, 60)
    pdf.cell(0, 20, f"{int(overall_score)}", ln=True, align="C")

    lead_status = grading.get("lead_status", "UNQUALIFIED")
    is_astro_session = grading.get("is_astro_session", False)

    status_colors = {
        "HOT": (231, 76, 60),
        "WARM": (241, 196, 15),
        "COLD": (52, 152, 219),
        "ASTRO_HANDOFF": (138, 43, 226),
    }
    status_color = status_colors.get(lead_status, (149, 165, 166))

    pdf.set_font(font_name, "B", 12)
    grade_text = f"Overall Score - Grade: {grade}  |  "
    status_text = f"Lead Status: {lead_status}"
    grade_width = pdf.get_string_width(grade_text)
    status_width = pdf.get_string_width(status_text)
    x_start = (pdf.w - grade_width - status_width) / 2
    pdf.set_x(x_start)
    pdf.set_text_color(120, 120, 120)
    pdf.cell(grade_width, 6, grade_text, ln=False)
    pdf.set_text_color(*status_color)
    pdf.cell(status_width, 6, status_text, ln=True)
    pdf.ln(5)

    if is_astro_session:
        pdf.set_font(font_name, "", 10)
        pdf.set_text_color(138, 43, 226)
        pdf.cell(
            0, 6,
            "Astrology Consultation Session - Budget/Buying Readiness not applicable",
            ln=True, align="C",
        )
        pdf.ln(3)

    # Why lead is not HOT
    if lead_status not in ("HOT", "ASTRO_HANDOFF"):
        pdf.set_font(font_name, "B", 12)
        pdf.set_text_color(231, 76, 60)
        pdf.cell(0, 8, f"Why Lead is {lead_status} (Not Qualified as HOT)", ln=True)
        pdf.set_font(font_name, "", 10)
        pdf.set_text_color(80, 80, 80)

        discovered = grading.get("discovered", {})
        scores_data = grading.get("scores", {})
        reasons: list[str] = []

        if not is_astro_session:
            budget = str(discovered.get("budget", "")).strip()
            if not budget or budget.upper() in ("NOT REVEALED", "N/A", "UNKNOWN", ""):
                reasons.append("Budget NOT discovered - Agent failed to get customer's budget range")
            if safe_score(scores_data.get("budget", 0)) < 50:
                reasons.append(
                    f"Low budget qualification score ({int(safe_score(scores_data.get('budget', 0)))}/100)"
                )

        timeline = str(discovered.get("timeline", "")).strip()
        if not timeline or timeline.upper() in ("NOT MENTIONED", "N/A", "UNKNOWN", ""):
            reasons.append("Timeline NOT established - Agent didn't ask when customer needs the product")

        if safe_score(scores_data.get("gemstone", 0)) < 60:
            reasons.append(
                f"Weak gemstone identification (Score: {int(safe_score(scores_data.get('gemstone', 0)))}/100)"
            )
        if safe_score(scores_data.get("closing", 0)) < 50:
            reasons.append(
                f"Poor call closing (Score: {int(safe_score(scores_data.get('closing', 0)))}/100)"
            )

        if not reasons:
            reasons.append(
                "Lead showed interest but didn't meet HOT criteria "
                "(explicit budget 20K+, needs within 2 weeks, ready to buy today)"
            )

        for reason in reasons:
            pdf.set_x(pdf.l_margin + 5)
            pdf.multi_cell(ew - 10, 5, f"  {reason}")
        pdf.ln(3)

    pdf.ln(5)

    # Summary
    pdf.set_font(font_name, "B", 12)
    pdf.set_text_color(51, 51, 51)
    pdf.cell(0, 8, "Executive Summary", ln=True)
    pdf.set_font(font_name, "", 10)
    pdf.set_text_color(80, 80, 80)
    pdf.set_x(pdf.l_margin)
    pdf.multi_cell(ew, 5, clean(grading.get("summary", "N/A")))
    pdf.ln(5)

    # Performance breakdown
    pdf.set_font(font_name, "B", 12)
    pdf.set_text_color(51, 51, 51)
    pdf.cell(0, 8, "Performance Breakdown", ln=True)

    scores = grading.get("scores", {})
    if is_astro_session:
        labels = {
            "opening": "Opening",
            "gemstone": "Gemstone Identification",
            "whatsapp_number": "WhatsApp Collection",
            "objection_handling": "Objection Handling",
            "professionalism": "Professionalism",
            "closing": "Call Closing (Handoff)",
            "astro_detailing": "Astrology Detailing",
            "accuracy": "Accuracy & Knowledge",
            "agent_approach": "Agent Approach",
        }
    else:
        labels = {
            "opening": "Opening",
            "gemstone": "Gemstone Identification",
            "carat_weight": "Carat Weight Discussion",
            "budget": "Budget Qualification",
            "whatsapp_number": "WhatsApp Collection",
            "objection_handling": "Objection Handling",
            "professionalism": "Professionalism",
            "closing": "Call Closing",
            "accuracy": "Accuracy & Knowledge",
            "agent_approach": "Agent Approach",
        }

    pdf.set_font(font_name, "", 10)
    for key, label in labels.items():
        score = safe_score(scores.get(key, 0))
        if score >= 75:
            pdf.set_text_color(39, 174, 96)
        elif score >= 50:
            pdf.set_text_color(241, 196, 15)
        else:
            pdf.set_text_color(231, 76, 60)
        pdf.cell(100, 6, f"  {label}")
        pdf.cell(0, 6, f"{int(score)}/100", ln=True)
    pdf.ln(5)

    # Scoring Breakdown
    pdf.set_font(font_name, "B", 12)
    pdf.set_text_color(51, 51, 51)
    pdf.cell(0, 8, "Scoring Breakdown - Why These Scores?", ln=True)
    pdf.ln(2)

    pdf.set_font(font_name, "", 9)
    pdf.set_text_color(120, 120, 120)
    note = (
        "Note: Astrology consultation scoring applied. Budget and Buying Readiness not evaluated for handoff sessions."
        if is_astro_session
        else "Note: Standard sales qualification criteria applied."
    )
    pdf.multi_cell(ew, 4, note)
    pdf.ln(3)

    scoring_reasons = grading.get("scoring_reasons", {})

    def _reason_block(label: str, key: str) -> None:
        score_val = safe_score(scores.get(key, 0))
        pdf.set_font(font_name, "B", 10)
        pdf.set_text_color(52, 152, 219)
        pdf.cell(0, 6, f"{label} ({int(score_val)}/100):", ln=True)
        pdf.set_font(font_name, "", 9)
        pdf.set_text_color(80, 80, 80)
        reason = clean(scoring_reasons.get(key, "No explanation provided"))
        pdf.multi_cell(ew, 4, f"  {reason}")
        pdf.ln(2)

    _reason_block("Opening", "opening")
    _reason_block("Gemstone Identification", "gemstone")
    if not is_astro_session:
        _reason_block("Carat Weight Discussion", "carat_weight")
        _reason_block("Budget Qualification", "budget")
    _reason_block("WhatsApp Collection", "whatsapp_number")
    _reason_block("Objection Handling", "objection_handling")
    _reason_block("Professionalism", "professionalism")
    closing_label = "Call Closing / Astrologer Handoff" if is_astro_session else "Call Closing"
    _reason_block(closing_label, "closing")
    if is_astro_session:
        _reason_block("Astrology Detailing", "astro_detailing")
    _reason_block("Accuracy & Knowledge", "accuracy")
    _reason_block("Agent Approach", "agent_approach")

    # AI behavior error block
    ai_error = scoring_reasons.get("ai_behavior_error", "")
    if ai_error and "AI customer broke character" in ai_error:
        pdf.set_font(font_name, "B", 10)
        pdf.set_text_color(231, 76, 60)
        pdf.cell(0, 6, "AI Behavior Error Detected:", ln=True)
        pdf.set_font(font_name, "", 9)
        pdf.set_text_color(80, 80, 80)
        pdf.multi_cell(ew, 4, f"  {clean(ai_error)}")

    pdf.ln(5)

    # ---- CUSTOMER ANALYSIS ----
    pdf.set_font(font_name, "B", 14)
    pdf.set_text_color(51, 51, 51)
    pdf.cell(0, 8, "CUSTOMER ANALYSIS", ln=True, align="C")
    pdf.ln(3)

    customer_profile = session.get("customer_profile", {})
    if customer_profile and any(
        v for v in customer_profile.values()
        if v and str(v).strip() not in ("N/A", "Unknown", "")
    ):
        pdf.set_font(font_name, "B", 12)
        pdf.set_text_color(128, 0, 128)
        pdf.cell(0, 6, "Customer Profile (Hidden Metadata)", ln=True)
        pdf.set_font(font_name, "", 10)
        pdf.set_text_color(80, 80, 80)
        for field in ("intent", "language", "personality", "background", "hidden_budget"):
            val = customer_profile.get(field, "N/A")
            label = field.replace("_", " ").title()
            pdf.cell(0, 5, f"{label}: {clean(val)}", ln=True)
        pdf.ln(3)

    customer_persona = grading.get("customer_persona", {})
    if customer_persona and any(
        v for v in customer_persona.values()
        if v and str(v).strip() not in ("N/A", "Unknown", "")
    ):
        pdf.set_font(font_name, "B", 12)
        pdf.set_text_color(51, 51, 51)
        pdf.cell(0, 6, "Customer Persona (Behavioral Analysis)", ln=True)
        pdf.set_font(font_name, "", 10)
        pdf.set_text_color(80, 80, 80)
        pdf.cell(0, 5, f"Funnel Stage: {clean(customer_persona.get('funnel', 'N/A'))}", ln=True)
        pdf.cell(0, 5, f"Language: {clean(customer_persona.get('language', 'N/A'))}", ln=True)
        pdf.cell(0, 5, f"Emotional State: {clean(customer_persona.get('emotion', 'N/A'))}", ln=True)
        asked_discount = customer_persona.get("asked_discount", False)
        pdf.cell(0, 5, f"Asked for Discount: {'Yes' if asked_discount else 'No'}", ln=True)
        pdf.ln(3)

    # Information Discovered
    pdf.set_font(font_name, "B", 12)
    pdf.set_text_color(51, 51, 51)
    pdf.cell(0, 6, "Information Discovered by Agent", ln=True)
    pdf.set_font(font_name, "", 10)
    pdf.set_text_color(80, 80, 80)

    discovered = grading.get("discovered", {})

    def _labeled(label: str, value: object) -> None:
        pdf.set_x(pdf.l_margin)
        pdf.multi_cell(ew, 5, f"{label}: {clean(value)}")

    _labeled("Gemstone", discovered.get("gemstone", "Unknown"))
    _labeled("Purpose", discovered.get("purpose", "Unknown"))
    _labeled("Budget", discovered.get("budget", "Unknown"))
    _labeled("Timeline", discovered.get("timeline", "Unknown"))

    prefs = discovered.get("preferences", {})
    if isinstance(prefs, dict):
        redundant = {"purpose", "budget", "timeline", "budget_statement"}
        for k, v in prefs.items():
            if k not in redundant and v:
                _labeled(k.replace("_", " ").title(), v)
    elif prefs and str(prefs).strip() not in ("Unknown", ""):
        _labeled("Preferences", str(prefs))

    pdf.ln(3)

    # Customer Requirements vs Agent Response
    customer_reqs = grading.get("customer_requirements", {})
    agent_resp = grading.get("agent_response", {})

    def _has_data(d: dict) -> bool:
        return bool(d) and any(
            (isinstance(v, list) and v) or (isinstance(v, str) and v.strip() not in ("Not specified", "N/A", ""))
            for v in d.values()
        )

    if _has_data(customer_reqs) or _has_data(agent_resp):
        pdf.set_font(font_name, "B", 12)
        pdf.set_text_color(153, 51, 153)
        pdf.cell(0, 6, "CUSTOMER REQUIREMENTS VS AGENT RESPONSE", ln=True, align="C")
        pdf.ln(2)

        pdf.set_font(font_name, "B", 11)
        pdf.set_fill_color(230, 230, 230)
        pdf.set_text_color(51, 51, 51)
        pdf.cell(0, 7, "What Customer Asked For:", ln=True, fill=True)
        pdf.set_font(font_name, "", 10)
        pdf.set_text_color(80, 80, 80)
        pdf.cell(0, 5, f"  Stone/Origin: {clean(customer_reqs.get('requested_stone', 'Not specified'))}", ln=True)
        for spec in customer_reqs.get("requested_specs", [])[:8]:
            pdf.set_x(pdf.l_margin + 8)
            pdf.multi_cell(ew - 8, 5, clean(f"- {spec}"))
        for q in customer_reqs.get("key_questions", [])[:5]:
            pdf.set_x(pdf.l_margin + 8)
            pdf.multi_cell(ew - 8, 5, clean(f"- {q}"))
        pdf.ln(3)

        pdf.set_font(font_name, "B", 11)
        pdf.set_fill_color(230, 230, 230)
        pdf.set_text_color(51, 51, 51)
        pdf.cell(0, 7, "What Agent Actually Provided:", ln=True, fill=True)
        pdf.set_font(font_name, "", 10)
        pdf.set_text_color(80, 80, 80)
        pdf.cell(0, 5, f"  Stone/Origin: {clean(agent_resp.get('recommended_stone', 'Not specified'))}", ln=True)
        for spec in agent_resp.get("provided_specs", [])[:8]:
            pdf.set_x(pdf.l_margin + 8)
            pdf.multi_cell(ew - 8, 5, clean(f"- {spec}"))
        for ans in agent_resp.get("answers_given", [])[:5]:
            pdf.set_x(pdf.l_margin + 8)
            pdf.multi_cell(ew - 8, 5, clean(f"- {ans}"))
        pdf.ln(3)

    # Critical Issues
    requirement_gaps = grading.get("requirement_gaps", [])
    critical_errors = grading.get("critical_errors", [])

    if requirement_gaps or critical_errors:
        pdf.set_font(font_name, "B", 12)
        pdf.set_text_color(231, 76, 60)
        pdf.cell(0, 6, "CRITICAL ISSUES & ERRORS", ln=True, align="C")
        pdf.ln(2)

        if requirement_gaps:
            pdf.set_font(font_name, "B", 13)
            pdf.set_text_color(231, 76, 60)
            pdf.cell(0, 8, f"Critical Issues Found: {len(requirement_gaps)}", ln=True)
            pdf.ln(2)
            for idx, gap in enumerate(requirement_gaps[:15], 1):
                severity = gap.get("severity", "MEDIUM")
                fill_colors = {"HIGH": (255, 230, 230), "MEDIUM": (255, 250, 230)}
                text_colors = {"HIGH": (231, 76, 60), "MEDIUM": (241, 196, 15)}
                pdf.set_fill_color(*fill_colors.get(severity, (230, 240, 255)))
                pdf.set_text_color(*text_colors.get(severity, (52, 152, 219)))
                pdf.set_font(font_name, "B", 10)
                pdf.cell(
                    0, 6,
                    f"Issue #{idx}: [{gap.get('type', 'ISSUE')}] - Severity: {severity}",
                    ln=True, fill=True,
                )
                pdf.set_font(font_name, "", 9)
                pdf.set_text_color(60, 60, 60)
                for fld, lbl in [("customer_asked", "Customer Asked"), ("agent_provided", "Agent Provided"), ("impact", "Impact")]:
                    pdf.set_x(pdf.l_margin + 5)
                    pdf.multi_cell(ew - 5, 4, f"{lbl}: {clean(gap.get(fld, 'N/A'))}")
                pdf.ln(3)
            pdf.ln(3)

        if critical_errors:
            pdf.set_font(font_name, "B", 13)
            pdf.set_text_color(231, 76, 60)
            pdf.cell(0, 8, f"Critical Errors: {len(critical_errors)}", ln=True)
            pdf.ln(2)
            pdf.set_font(font_name, "", 10)
            for idx, error in enumerate(critical_errors[:12], 1):
                pdf.set_x(pdf.l_margin)
                pdf.multi_cell(ew, 5, clean(f"{idx}. {error}"))
            pdf.ln(3)

    # Budget analysis (sales sessions only)
    if not is_astro_session:
        budget_analysis = grading.get("budget_analysis", {})
        discovered_budget = str(grading.get("discovered", {}).get("budget", "")).strip()
        has_budget_numbers = any(ch.isdigit() for ch in discovered_budget) or "\u20b9" in discovered_budget
        was_stated = budget_analysis.get("was_budget_explicitly_stated", False) or (
            has_budget_numbers
            and discovered_budget.upper() not in ("NOT REVEALED", "NOT MENTIONED", "UNKNOWN", "N/A", "")
        )

        pdf.set_font(font_name, "B", 12)
        pdf.set_text_color(52, 152, 219)
        pdf.cell(0, 6, "BUDGET QUALIFICATION ANALYSIS", ln=True)
        pdf.set_font(font_name, "B", 10)
        if was_stated:
            pdf.set_text_color(39, 174, 96)
            pdf.cell(0, 6, "Budget WAS explicitly stated by customer", ln=True)
        else:
            pdf.set_text_color(231, 76, 60)
            pdf.cell(0, 6, "Budget was NOT explicitly stated by customer", ln=True)
        pdf.set_font(font_name, "", 10)
        pdf.set_text_color(80, 80, 80)
        pdf.ln(2)

        actual_stmt = budget_analysis.get("actual_budget_statement", "")
        if not actual_stmt or actual_stmt.lower() in ("not stated", "n/a", ""):
            actual_stmt = discovered_budget if has_budget_numbers else "Not stated"
        pdf.set_font(font_name, "B", 9)
        pdf.cell(0, 5, "Actual Budget Statement:", ln=True)
        pdf.set_font(font_name, "", 9)
        pdf.set_x(pdf.l_margin + 5)
        pdf.multi_cell(ew - 5, 4, clean(actual_stmt))
        pdf.ln(2)

        for inq in budget_analysis.get("price_inquiries_mistaken_as_budget", [])[:5]:
            pdf.set_x(pdf.l_margin + 5)
            pdf.multi_cell(ew - 5, 4, clean(f'- "{inq}"'))

        comments = clean(budget_analysis.get("comments", ""))
        if comments:
            pdf.ln(2)
            pdf.set_font(font_name, "B", 9)
            pdf.cell(0, 5, "Analysis:", ln=True)
            pdf.set_font(font_name, "", 9)
            pdf.set_x(pdf.l_margin + 5)
            pdf.multi_cell(ew - 5, 4, comments)
        pdf.ln(5)

    # Strengths & Improvements
    pdf.set_font(font_name, "B", 14)
    pdf.set_text_color(51, 51, 51)
    pdf.cell(0, 8, "STRENGTHS & IMPROVEMENTS", ln=True, align="C")
    pdf.ln(3)

    pdf.set_font(font_name, "B", 12)
    pdf.set_text_color(39, 174, 96)
    pdf.cell(0, 6, "Strengths", ln=True)
    pdf.set_font(font_name, "", 10)
    pdf.set_text_color(80, 80, 80)
    strengths = grading.get("strengths", [])
    if strengths:
        for idx, s in enumerate(strengths[:10], 1):
            pdf.set_x(pdf.l_margin)
            pdf.multi_cell(ew, 5, clean(f"{idx}. {s}"))
    else:
        pdf.set_text_color(150, 150, 150)
        pdf.cell(0, 5, "No specific strengths identified", ln=True)
    pdf.ln(3)

    pdf.set_font(font_name, "B", 12)
    pdf.set_text_color(231, 76, 60)
    pdf.cell(0, 6, "Detailed Areas to Improve", ln=True)
    pdf.set_font(font_name, "", 10)
    pdf.set_text_color(80, 80, 80)
    improvements = grading.get("improvements", [])
    if improvements:
        for idx, i in enumerate(improvements[:15], 1):
            pdf.set_x(pdf.l_margin)
            pdf.multi_cell(ew, 5, clean(f"{idx}. {i}"))
    else:
        pdf.set_text_color(39, 174, 96)
        pdf.cell(0, 5, "No major improvements needed", ln=True)
    pdf.ln(3)

    pdf.set_font(font_name, "B", 12)
    pdf.set_text_color(52, 152, 219)
    pdf.cell(0, 6, "Recommended Next Steps", ln=True)
    pdf.set_font(font_name, "", 10)
    pdf.set_text_color(80, 80, 80)
    pdf.set_x(pdf.l_margin)
    pdf.multi_cell(ew, 5, clean(grading.get("recommended_action", "N/A")))

    # ---- TRANSCRIPT PAGE ----
    pdf.add_page()
    pdf.set_font(font_name, "B", 14)
    pdf.set_text_color(51, 51, 51)
    pdf.cell(0, 8, "COMPLETE CONVERSATION TRANSCRIPT", ln=True, align="C")
    pdf.ln(3)

    raw_transcript = clean(session.get("transcript", "No transcript available"))
    lines = raw_transcript.split("\n")
    current_speaker: str | None = None
    current_text: list[str] = []

    def _print_turn(speaker: str, text_parts: list[str]) -> None:
        full = " ".join(text_parts).strip()
        if not full:
            return
        if speaker == "CUSTOMER":
            pdf.set_font(font_name, "B", 9)
            pdf.set_text_color(102, 126, 234)
            pdf.set_x(pdf.l_margin)
            pdf.multi_cell(ew, 4, f"CUSTOMER: {full}")
        elif speaker == "SALES REP":
            pdf.set_font(font_name, "B", 9)
            pdf.set_text_color(39, 174, 96)
            pdf.set_x(pdf.l_margin)
            pdf.multi_cell(ew, 4, f"SALES REP: {full}")

    for line in lines:
        line = line.strip()
        if not line:
            continue
        if line.upper().startswith("CUSTOMER:"):
            new_speaker = "CUSTOMER"
            content = line[9:].strip() if line.upper().startswith("CUSTOMER:") else line.split(":", 1)[-1].strip()
        elif line.upper().startswith("SALES REP:"):
            new_speaker = "SALES REP"
            content = line[10:].strip() if line.upper().startswith("SALES REP:") else line.split(":", 1)[-1].strip()
        else:
            if current_speaker and line:
                current_text.append(line)
            continue

        if current_speaker and current_speaker != new_speaker:
            _print_turn(current_speaker, current_text)
            current_text = []
        current_speaker = new_speaker
        if content:
            current_text.append(content)

    if current_speaker:
        _print_turn(current_speaker, current_text)

    pdf_path = REPORTS_DIR / f"{session_id}.pdf"
    pdf.output(str(pdf_path))
    session["report_path"] = str(pdf_path)
    return str(pdf_path)


# ---------------------------------------------------------------------------
# Route
# ---------------------------------------------------------------------------


@pdf_report_bp.route("/api/report/<session_id>")
def get_report(session_id: str):
    """Download PDF report — with device-based privacy check."""
    if session_id not in sessions:
        loaded = load_session(session_id)
        if not loaded:
            return jsonify({"error": "Session not found"}), 404

    session = sessions[session_id]
    trainee_name: str = session.get("trainee_name", "Unknown")
    session_device_id: str = session.get("device_id", "unknown_device")

    admin_hash_param = request.args.get("admin_hash", "").strip()
    is_admin = bool(admin_hash_param) and admin_hash_param == ADMIN_HASH
    if not is_admin:
        verify_device_id = request.args.get("device_id", "").strip()
        if verify_device_id and verify_device_id != session_device_id:
            return jsonify(
                {
                    "error": (
                        "Access denied. You can only download reports from sessions "
                        "completed on this device."
                    )
                }
            ), 403

    trainee_name_safe = trainee_name.replace(" ", "_")
    report_path = REPORTS_DIR / f"{session_id}.pdf"

    if not report_path.exists():
        if not session.get("grading"):
            return jsonify(
                {"error": "Session not yet graded. Please complete the session first."}
            ), 400
        try:
            generate_pdf_report(session_id)
        except Exception as exc:
            return jsonify({"error": f"Failed to generate report: {str(exc)}"}), 500

    return send_file(
        report_path,
        as_attachment=True,
        download_name=f"report_{trainee_name_safe}_{session_id}.pdf",
    )


# ---------------------------------------------------------------------------
# Comparative report — 3 sessions side by side
# ---------------------------------------------------------------------------

_CATEGORY_LABELS: dict[str, str] = {
    "gemstone": "Gemstone ID",
    "caratWeight": "Carat Weight",
    "budget": "Budget",
    "objectionHandling": "Objection Handling",
    "whatsappNumber": "WhatsApp Number",
    "professionalism": "Professionalism",
    "opening": "Opening",
    "closing": "Closing",
    "accuracy": "Accuracy",
    "agentApproach": "Agent Approach",
    "astroDetailing": "Astro Detailing",
}


def _score_to_grade(score: float) -> str:
    if score >= 90:
        return "A+"
    if score >= 80:
        return "A"
    if score >= 70:
        return "B"
    if score >= 60:
        return "C"
    if score >= 50:
        return "D"
    return "F"


def generate_comparative_report(session_ids: list[str]) -> str:
    """Generate a side-by-side comparative PDF for up to 3 sessions.

    Returns the absolute path of the saved PDF.
    """
    call_data: list[dict] = []
    for idx, sid in enumerate(session_ids, start=1):
        if sid not in sessions:
            load_session(sid)
        sess = sessions.get(sid)
        if not sess:
            raise ValueError(f"Session {sid} not found")
        grading = sess.get("grading", {})
        breakdown = grading.get("breakdown", {})
        call_data.append(
            {
                "call_num": idx,
                "session_id": sid,
                "trainee_name": sess.get("trainee_name", "Unknown"),
                "personality": sess.get("personality", "Unknown"),
                "score": grading.get("score", 0),
                "grade": grading.get("grade", _score_to_grade(grading.get("score", 0))),
                "breakdown": breakdown,
                "duration": sess.get("duration", 0),
            }
        )

    trainee_name = call_data[0]["trainee_name"] if call_data else "Unknown"
    avg_score = round(sum(c["score"] for c in call_data) / len(call_data), 1)

    # Gather all category keys used across all sessions
    all_cats: list[str] = []
    seen: set[str] = set()
    for c in call_data:
        for k in c["breakdown"]:
            if k not in seen:
                all_cats.append(k)
                seen.add(k)

    pdf, font = setup_pdf_with_unicode()
    pdf.add_page()

    # ---- Header ----
    pdf.set_font(font, "B", 20)
    pdf.set_text_color(50, 50, 50)
    pdf.cell(0, 10, "3-Call Comparative Report", ln=True, align="C")
    pdf.ln(2)

    pdf.set_font(font, "", 11)
    pdf.set_text_color(100, 100, 100)
    pdf.cell(0, 7, f"Trainee: {trainee_name}   |   Session Average: {avg_score}/100 ({_score_to_grade(avg_score)})", ln=True, align="C")
    pdf.ln(6)

    # ---- Per-call score chips (3 boxes side by side) ----
    pdf.set_font(font, "B", 12)
    pdf.set_text_color(50, 50, 50)
    pdf.cell(0, 8, "Overall Scores", ln=True)
    pdf.ln(2)

    col_w = (pdf.w - 30) / max(len(call_data), 1)
    for c in call_data:
        pdf.set_fill_color(245, 230, 211)
        pdf.set_draw_color(220, 200, 185)
        x = pdf.get_x()
        y = pdf.get_y()
        pdf.rect(x, y, col_w - 4, 28, style="FD")
        pdf.set_font(font, "B", 9)
        pdf.set_text_color(120, 80, 60)
        pdf.set_xy(x, y + 2)
        pdf.cell(col_w - 4, 6, f"Call {c['call_num']}", align="C")
        pdf.set_font(font, "B", 18)
        pdf.set_text_color(50, 50, 50)
        pdf.set_xy(x, y + 9)
        pdf.cell(col_w - 4, 10, str(c["score"]), align="C")
        pdf.set_font(font, "", 9)
        pdf.set_text_color(100, 100, 100)
        pdf.set_xy(x, y + 20)
        pdf.cell(col_w - 4, 6, f"{c['grade']} | {c['personality'][:20]}", align="C")
        pdf.set_xy(x + col_w, y)
    pdf.ln(32)

    # ---- Category breakdown table ----
    pdf.set_font(font, "B", 12)
    pdf.set_text_color(50, 50, 50)
    pdf.cell(0, 8, "Category Breakdown", ln=True)
    pdf.ln(2)

    label_w = 46
    score_w = (pdf.w - 30 - label_w) / max(len(call_data), 1)

    # Table header
    pdf.set_fill_color(80, 80, 80)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font(font, "B", 9)
    pdf.cell(label_w, 8, "Category", border=1, fill=True)
    for c in call_data:
        pdf.cell(score_w, 8, f"Call {c['call_num']} ({c['score']}/100)", border=1, fill=True, align="C")
    pdf.cell(score_w, 8, "Avg", border=1, fill=True, align="C")
    pdf.ln()

    pdf.set_font(font, "", 9)
    for row_idx, cat in enumerate(all_cats):
        label = _CATEGORY_LABELS.get(cat, cat)
        fill = row_idx % 2 == 0
        pdf.set_fill_color(250, 245, 240) if fill else pdf.set_fill_color(255, 255, 255)
        pdf.set_text_color(50, 50, 50)
        pdf.cell(label_w, 7, label, border=1, fill=fill)
        cat_scores: list[float] = []
        for c in call_data:
            raw = c["breakdown"].get(cat)
            val: float | None = None
            if isinstance(raw, dict):
                val = raw.get("score")
            elif isinstance(raw, (int, float)):
                val = float(raw)
            cat_scores.append(val if val is not None else 0.0)
            cell_text = f"{val:.0f}" if val is not None else "—"
            pdf.cell(score_w, 7, cell_text, border=1, fill=fill, align="C")
        cat_avg = sum(cat_scores) / len(cat_scores) if cat_scores else 0
        pdf.cell(score_w, 7, f"{cat_avg:.1f}", border=1, fill=fill, align="C")
        pdf.ln()

    pdf.ln(6)

    # ---- Trend analysis ----
    if len(call_data) >= 2:
        pdf.set_font(font, "B", 12)
        pdf.set_text_color(50, 50, 50)
        pdf.cell(0, 8, "Trend Analysis", ln=True)
        pdf.set_font(font, "", 10)
        scores = [c["score"] for c in call_data]
        trend = scores[-1] - scores[0]
        if trend > 5:
            trend_txt = f"Improving (+{trend} points from Call 1 to Call {len(call_data)})"
            pdf.set_text_color(39, 174, 96)
        elif trend < -5:
            trend_txt = f"Declining ({trend} points from Call 1 to Call {len(call_data)})"
            pdf.set_text_color(231, 76, 60)
        else:
            trend_txt = "Consistent performance across all calls"
            pdf.set_text_color(52, 152, 219)
        pdf.cell(0, 7, trend_txt, ln=True)
        pdf.set_text_color(50, 50, 50)

        # Best/worst categories (by average across calls)
        if all_cats:
            cat_avgs: list[tuple[str, float]] = []
            for cat in all_cats:
                vals: list[float] = []
                for c in call_data:
                    raw = c["breakdown"].get(cat)
                    if isinstance(raw, dict):
                        v = raw.get("score")
                    elif isinstance(raw, (int, float)):
                        v = float(raw)
                    else:
                        v = None
                    if v is not None:
                        vals.append(v)
                if vals:
                    cat_avgs.append((_CATEGORY_LABELS.get(cat, cat), sum(vals) / len(vals)))
            if cat_avgs:
                best = max(cat_avgs, key=lambda x: x[1])
                worst = min(cat_avgs, key=lambda x: x[1])
                pdf.set_font(font, "", 10)
                pdf.set_text_color(39, 174, 96)
                pdf.cell(0, 7, f"Strongest category: {best[0]} (avg {best[1]:.1f}/100)", ln=True)
                pdf.set_text_color(231, 76, 60)
                pdf.cell(0, 7, f"Weakest category: {worst[0]} (avg {worst[1]:.1f}/100)", ln=True)
                pdf.set_text_color(50, 50, 50)

    # Save
    import datetime
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_name = trainee_name.replace(" ", "_")
    out_path = REPORTS_DIR / f"compare_{safe_name}_{ts}.pdf"
    pdf.output(str(out_path))
    return str(out_path)


@pdf_report_bp.route("/api/report/compare")
def get_comparative_report():
    """Generate and download a comparative PDF for 3 sessions.

    Query params: s1=<session_id>, s2=<session_id>, s3=<session_id>, device_id=<id>
    """
    s1 = request.args.get("s1", "").strip()
    s2 = request.args.get("s2", "").strip()
    s3 = request.args.get("s3", "").strip()
    device_id = request.args.get("device_id", "").strip()

    session_ids = [sid for sid in [s1, s2, s3] if sid]
    if len(session_ids) < 2:
        return jsonify({"error": "Provide at least s1 and s2 session IDs"}), 400

    # Device check — verify caller owns at least the first session
    if device_id:
        for sid in session_ids:
            if sid not in sessions:
                load_session(sid)
            sess = sessions.get(sid)
            if sess and sess.get("device_id") and sess["device_id"] != device_id:
                return jsonify({"error": "Access denied: sessions belong to a different device"}), 403

    try:
        pdf_path = generate_comparative_report(session_ids)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:
        return jsonify({"error": f"Failed to generate comparative report: {exc}"}), 500

    trainee_name = sessions.get(session_ids[0], {}).get("trainee_name", "trainee").replace(" ", "_")
    return send_file(
        pdf_path,
        as_attachment=True,
        download_name=f"comparative_report_{trainee_name}.pdf",
    )
