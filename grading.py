"""
grading.py — Two-pass session grading Blueprint.
Change 3: Agent Approach added as 10th scored category with INSTANT CAPS.
"""
from __future__ import annotations

import json
import os
import tempfile

from flask import Blueprint, jsonify, request

from config import SCORING_WEIGHTS, openai_client
from personalities import PERSONALITIES
from session_store import load_session, save_session, sessions

grading_bp = Blueprint("grading", __name__)

# ---------------------------------------------------------------------------
# Stone classification constants (used by grading logic)
# ---------------------------------------------------------------------------

_SAFE_STONES: frozenset[str] = frozenset(
    ["Ruby", "Emerald", "Yellow Sapphire", "Red Coral", "Basra Pearl", "White Sapphire"]
)
_RISKY_STONES: frozenset[str] = frozenset(
    ["Blue Sapphire", "Hessonite", "Cat's Eye"]
)
_UNKNOWN_STONES: frozenset[str] = frozenset(
    [
        "Career Growth",
        "Marriage Help",
        "Health Issues",
        "Business Success",
        "Education/Studies",
        "General Progress",
    ]
)


def _validate_score(score, default: float = 0.0) -> float:
    """Clamp score to [0, 100]."""
    try:
        return max(0.0, min(100.0, float(score)))
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------
# Route
# ---------------------------------------------------------------------------


@grading_bp.route("/api/session/grade", methods=["POST"])
def grade_session():
    """Grade the training session and generate PDF report — ROBUST VERSION."""
    session_id: str | None = None
    try:
        # ----------------------------------------------------------------
        # 1. Parse request (multipart/form-data or JSON)
        # ----------------------------------------------------------------
        if request.content_type and "multipart/form-data" in request.content_type:
            session_id = request.form.get("session_id")
            personality_key = request.form.get("personality")
            duration = int(request.form.get("duration", 0))
            fallback_transcript = request.form.get("fallback_transcript", "")
            ai_responses_json = request.form.get("ai_responses", "[]")
            audio_file = request.files.get("audio")

            # Weights sent by client (may be admin-customised)
            try:
                sales_weights_json = request.form.get("sales_weights")
                astro_weights_json = request.form.get("astro_weights")

                sales_weights = (
                    json.loads(sales_weights_json)
                    if sales_weights_json
                    else _default_sales_weights()
                )
                astro_weights = (
                    json.loads(astro_weights_json)
                    if astro_weights_json
                    else _default_astro_weights()
                )
            except json.JSONDecodeError:
                print("[WARN] Failed to parse admin weights, using defaults")
                sales_weights = _default_sales_weights()
                astro_weights = _default_astro_weights()
        else:
            data = request.json
            session_id = data.get("session_id")
            personality_key = data.get("personality")
            duration = data.get("duration", 0)
            fallback_transcript = data.get("transcript", "")
            ai_responses_json = "[]"
            audio_file = None
            sales_weights = _default_sales_weights()
            astro_weights = _default_astro_weights()

        # ----------------------------------------------------------------
        # 2. Validate inputs
        # ----------------------------------------------------------------
        if not session_id:
            return jsonify({"success": False, "error": "Missing session_id"}), 400

        if not personality_key or personality_key not in PERSONALITIES:
            return jsonify({"success": False, "error": "Invalid personality"}), 400

        duration = max(int(duration), 1)

        # Load session from disk if not in memory (worker restart recovery)
        if session_id not in sessions:
            loaded = load_session(session_id)
            if not loaded:
                return jsonify({"success": False, "error": "Session not found. Please try again."}), 404

        session = sessions[session_id]
        session["duration"] = duration

        try:
            ai_responses = json.loads(ai_responses_json) if ai_responses_json else []
        except json.JSONDecodeError:
            print("[WARN] Failed to parse AI responses JSON, using empty list")
            ai_responses = []

        # ----------------------------------------------------------------
        # 3. Transcribe user audio via Whisper
        # ----------------------------------------------------------------
        user_segments: list[dict] = []
        if audio_file and audio_file.filename:
            try:
                print(f"[DEBUG] Transcribing user audio: {audio_file.filename}")
                with tempfile.NamedTemporaryFile(suffix=".webm", delete=False) as tmp:
                    audio_file.save(tmp.name)
                    tmp_path = tmp.name

                with open(tmp_path, "rb") as audio:
                    whisper_response = openai_client.audio.transcriptions.create(
                        model="whisper-1",
                        file=audio,
                        language="en",
                        response_format="verbose_json",
                        timestamp_granularities=["segment"],
                    )

                if hasattr(whisper_response, "segments") and whisper_response.segments:
                    for segment in whisper_response.segments:
                        if isinstance(segment, dict):
                            text = segment.get("text", "").strip()
                            start = segment.get("start", 0)
                        else:
                            text = segment.text.strip()
                            start = segment.start
                        if text:
                            user_segments.append(
                                {"speaker": "SALES REP", "text": text, "timestamp": start}
                            )
                    print(f"[DEBUG] Extracted {len(user_segments)} user segments")
                elif hasattr(whisper_response, "text") and whisper_response.text:
                    user_segments.append(
                        {"speaker": "SALES REP", "text": whisper_response.text, "timestamp": 0}
                    )

                os.unlink(tmp_path)

            except Exception as exc:
                import traceback

                print(f"[ERROR] Transcription failed: {exc}")
                traceback.print_exc()

        # ----------------------------------------------------------------
        # 4. Build merged, speaker-grouped transcript
        # ----------------------------------------------------------------
        transcript = ""
        if user_segments or ai_responses:
            ai_segments = [
                {"speaker": "CUSTOMER", "text": r.get("text", ""), "timestamp": r.get("timestamp", 0)}
                for r in ai_responses
                if r.get("text", "").strip()
            ]

            all_segments = user_segments + ai_segments
            all_segments.sort(key=lambda x: x.get("timestamp", 0))

            # Group consecutive same-speaker segments to avoid mid-sentence splits.
            grouped: list[dict] = []
            current_speaker: str | None = None
            current_texts: list[str] = []
            current_timestamp: float = 0.0

            for seg in all_segments:
                if not seg.get("text", "").strip():
                    continue
                speaker = seg["speaker"]
                text = seg["text"].strip()
                timestamp = seg.get("timestamp", 0)

                if speaker == current_speaker:
                    current_texts.append(text)
                else:
                    if current_speaker and current_texts:
                        grouped.append(
                            {
                                "speaker": current_speaker,
                                "text": " ".join(current_texts),
                                "timestamp": current_timestamp,
                            }
                        )
                    current_speaker = speaker
                    current_texts = [text]
                    current_timestamp = timestamp

            if current_speaker and current_texts:
                grouped.append(
                    {
                        "speaker": current_speaker,
                        "text": " ".join(current_texts),
                        "timestamp": current_timestamp,
                    }
                )

            transcript = "\n\n".join(f"{seg['speaker']}: {seg['text']}" for seg in grouped)

        if not transcript or len(transcript.strip()) < 10:
            transcript = fallback_transcript
            print(f"[DEBUG] Using fallback transcript: {len(fallback_transcript)} chars")

        if not transcript or len(transcript.strip()) < 10:
            return jsonify(
                {
                    "success": False,
                    "error": "No valid transcript available. Please ensure audio was recorded properly.",
                }
            ), 400

        if "CUSTOMER:" not in transcript and "SALES REP:" not in transcript:
            return jsonify(
                {
                    "success": False,
                    "error": "Transcript appears incomplete. Please ensure both customer and agent audio was captured.",
                }
            ), 400

        session["transcript"] = transcript

        # ----------------------------------------------------------------
        # 5. Determine stone / session context
        # ----------------------------------------------------------------
        personality = PERSONALITIES[personality_key]
        stone_name: str = personality["stone_english"]
        stone_hindi: str = personality["stone_hindi"]
        planet: str = personality["planet"]

        already_consulted_astrologer: bool = stone_name in _SAFE_STONES
        needs_consultation: bool = stone_name in _RISKY_STONES
        stone_unknown: bool = stone_name in _UNKNOWN_STONES
        requires_astro_session: bool = stone_unknown or needs_consultation

        # ----------------------------------------------------------------
        # 6. PASS 1 — Extract facts with exact quotes
        # ----------------------------------------------------------------
        print("[INFO] Starting TWO-PASS grading with gpt-4o for accuracy...")

        extract_prompt = f"""Read this sales transcript CAREFULLY and extract ONLY factual information with EXACT QUOTES.

TRANSCRIPT:
{transcript[:15000]}

For each point, provide the EXACT QUOTE from the transcript. If something wasn't said, mark it as "NOT MENTIONED".

Return JSON:
{{
    "opening": {{
        "greeting": "<exact first words agent said, or 'NOT MENTIONED'>",
        "introduced_self": <true/false>,
        "how": "<exact quote of how agent introduced self, or 'NOT MENTIONED'>"
    }},
    "questions_agent_asked": [
        "<exact question 1 from agent>",
        "<exact question 2 from agent>"
    ],
    "customer_requirements": {{
        "stone_requested": "<exact quote where customer specified stone/origin. Look for: 'I need [stone]', 'I want [stone]', '[stone] for astrological purpose', 'can I get [stone]', 'looking for [stone]', 'astrologer suggested [stone]', 'astrologer recommended [stone]'. IMPORTANT: Recognize Hindi names: Pukhraj=Yellow Sapphire, Neelam=Blue Sapphire, Manik=Ruby, Panna=Emerald, Moonga=Red Coral, Gomed=Hessonite, Lehsunia=Cat's Eye, Safed Pukhraj=White Sapphire, Moti=Pearl. If customer says ANY of these names, they have specified a stone. Mark as 'NOT MENTIONED' only if customer never specified any stone>",
        "astrologer_consultation_status": "<exact quote if customer mentioned consulting astrologer. Look for: 'astrologer suggested', 'astrologer recommended', 'astrologer told me', 'after talking to astrologer', 'spoke to astrologer', 'consulted astrologer', 'my astrologer said', 'astrologer confirmed'. Mark as 'NOT MENTIONED' if customer never mentioned consulting astrologer>",
        "size_requested": "<exact quote about size/ratti. Look for: 'X ratti', 'X carat', 'around X-Y ratti', 'X to Y carats'. Mark as 'NOT MENTIONED' only if never discussed>",
        "budget_statement": "<exact quote ONLY if customer stated THEIR OWN budget with numbers. Look for: 'my budget is', 'I can spend', 'I can pay', 'I have around', 'my range is', 'I\\'m looking at', 'I can afford', 'somewhere in the range of' + ANY numbers (including formats like 30-50K, 30K-50K, 30,000-50,000, 30 to 50 thousand, etc). Examples: 'my budget is \u20b920,000-\u20b980,000', 'I can spend around 50k', 'I can pay somewhere in the range of \u20b930-50K', 'around 30 to 50 thousand'. Mark as 'NOT REVEALED' ONLY if customer never gave any numbers for their budget.>",
        "price_inquiries": ["<exact quotes of price QUESTIONS like 'why is this \u20b9X', 'what\\'s the price', 'how much does it cost', 'what should I expect to pay' - these are NOT budget statements>"],
        "timeline": "<exact quote about when needed. Look for: 'need it by', 'in X days/weeks', 'for upcoming event', 'urgently needed', 'as soon as possible'. Mark as 'NOT MENTIONED' if never discussed>",
        "purpose": "<exact quote about why buying. Look for: 'for astrological purpose', 'for astrology', 'for Mercury', 'for Sun planet', 'my astrologer said', 'for career issues', 'for marriage delays', 'for health problems'. Mark as 'NOT MENTIONED' ONLY if customer never stated why they need the stone>"
    }},
    "customer_questions": [
        {{
            "question": "<exact customer question>",
            "agent_answer": "<exact agent answer, or 'NOT ANSWERED'>"
        }}
    ],
    "agent_recommendations": {{
        "stone_suggested": "<exact quote of what agent recommended>",
        "specs_mentioned": "<exact quote of specs agent provided>"
    }},
    "agent_buying_readiness_actions": {{
        "asked_timeline": <true if agent asked about when customer needs it, deadline, timeline, urgency, occasion>,
        "timeline_question": "<exact quote of agent asking about timeline, or 'NOT ASKED'>",
        "built_urgency": <true if agent mentioned: limited stock, time-bound offer, discount expiring, special deal, urgency phrases>,
        "urgency_phrases": ["<exact quotes where agent built urgency>"],
        "created_value": <true if agent explained: quality benefits, certification value, authenticity proof, why worth the price>,
        "value_building": ["<exact quotes where agent created value>"]
    }},
    "agent_approach_signals": {{
        "empathy_shown": <true/false>,
        "empathy_quotes": ["<exact quotes where agent acknowledged customer's emotional situation or life problem>"],
        "need_explored": <true/false>,
        "need_exploration_quotes": ["<exact quotes where agent asked about the customer's underlying reason for needing the stone>"],
        "solution_framing": "<exact quote where agent connected the stone to customer's specific life situation, or 'NOT DONE'>",
        "trust_building_actions": ["<exact quotes where agent built trust: mentioned certifications, lab reports, return policy, etc.>"]
    }},
    "call_closing": {{
        "last_agent_message": "<exact last message from agent>",
        "last_customer_message": "<exact last message from customer>",
        "agent_summarized": <true if agent summarized what was discussed>,
        "agent_set_next_steps": <true if agent said things like 'I\\'ll send options', 'Let me share certificates', 'I\\'ll WhatsApp you'>,
        "agent_next_steps_quote": "<exact quote of next steps if any>",
        "agent_ended_professionally": <true if agent thanked customer or said goodbye professionally>,
        "professional_closing_quote": "<exact quote of professional closing if any>"
    }},
    "red_flags": {{
        "rude_language": ["<exact quotes of any rude/dismissive/annoyed language. LOOK FOR: 'Why are you asking me?', 'I already told you', 'I don\\'t care', any impatient/annoyed phrases>"],
        "unanswered_questions": ["<customer questions that went unanswered>"],
        "customer_broke_character": ["<CRITICAL: exact quotes where CUSTOMER said agent phrases like 'We offer', 'Our products', 'How can I help you', 'What are you looking for' - these mean customer is acting like agent, NOT customer>"]
    }}
}}

CRITICAL BUDGET DETECTION EXAMPLES:

THESE ARE BUDGET STATEMENTS (set budget_statement with exact quote):
- "My budget is \u20b920,000-\u20b980,000"
- "I can spend around 50,000"
- "I have 7 to 8 lakh for this"
- "My range is \u20b91-2 lakh"
- "I\\'m looking at around 50k"
- "I can afford up to 1 lakh"
- "I can pay somewhere in the range of \u20b930-50K" - THIS IS A BUDGET (customer said "I can pay" + gave range)
- "around \u20b930K to \u20b950K" - BUDGET (numeric range with K notation)

THESE ARE NOT BUDGET STATEMENTS (put in price_inquiries, mark budget as 'NOT REVEALED'):
- "Why is it priced at 2 lakh per carat?" - Price QUESTION
- "What's the price?" - Price QUESTION
- "Is this \u20b950,000 per carat?" - Price QUESTION
- "That's expensive" - Objection, not budget

CRITICAL: Only mark budget_statement if customer explicitly states THEIR OWN budget with numbers. Questions about price go in price_inquiries.

CRITICAL: Every field must be a direct quote from the transcript or marked as NOT MENTIONED/NOT REVEALED."""

        facts: dict = {}
        try:
            print("[DEBUG] PASS 1: Extracting facts with exact quotes...")
            extract_response = openai_client.chat.completions.create(
                model="gpt-4o",
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "You are a transcript analyzer. Extract ONLY what was actually said. "
                            "Use exact quotes. Never make assumptions or add information not in the transcript."
                        ),
                    },
                    {"role": "user", "content": extract_prompt},
                ],
                response_format={"type": "json_object"},
                temperature=0.0,
                timeout=90,
            )
            facts = json.loads(extract_response.choices[0].message.content)
            print(f"[DEBUG] PASS 1 complete. Extracted {len(str(facts))} chars of facts")
        except Exception as exc:
            print(f"[ERROR] PASS 1 extraction failed: {exc}")

        # ----------------------------------------------------------------
        # 7. PASS 2 — Score based on extracted facts (up to 3 retries)
        # ----------------------------------------------------------------
        grading: dict | None = None
        max_retries = 3

        for attempt in range(max_retries):
            try:
                print(f"[DEBUG] PASS 2: Scoring based on facts (attempt {attempt + 1}/{max_retries})")

                # Use server-side SCORING_WEIGHTS as source of truth.
                active_sales_weights = SCORING_WEIGHTS["sales"]
                active_astro_weights = SCORING_WEIGHTS["astro"]

                customer_mode: str = session.get("mode", "Amateur")

                customer_reqs = facts.get("customer_requirements", {})
                budget_statement = customer_reqs.get("budget_statement", "NOT REVEALED")
                stone_requested = customer_reqs.get("stone_requested", "NOT MENTIONED")
                size_requested = customer_reqs.get("size_requested", "NOT MENTIONED")

                has_budget = (
                    budget_statement not in ("NOT REVEALED", "NOT MENTIONED", "", None)
                    and any(ch.isdigit() for ch in str(budget_statement))
                )
                has_stone = stone_requested not in ("NOT MENTIONED", "", None)
                has_carat = size_requested not in ("NOT MENTIONED", "", None)
                customer_fully_qualified = has_budget and has_stone and has_carat  # noqa: F841

                transcript_lower = transcript.lower()

                pre_astro_indicators = [
                    "astrologer will call",
                    "astrologer will contact",
                    "connect you to our astrologer",
                    "connect with astrologer",
                    "our astrologer will",
                    "speak with astrologer",
                    "astro consultation",
                    "astrology consultation",
                    "birth chart",
                    "birth details",
                    "date of birth",
                    "time of birth",
                    "place of birth",
                    "kundali",
                    "horoscope",
                    "astrologer will reach",
                    "astrologer will get back",
                    "schedule a call with astrologer",
                ]
                post_astro_indicators = [
                    "astrologer suggested",
                    "astrologer recommended",
                    "astrologer told me",
                    "after talking to astrologer",
                    "after consultation",
                    "astrologer said",
                    "my astrologer advised",
                    "spoke to astrologer",
                    "talked to astrologer",
                    "consulted astrologer",
                    "astrologer confirmed",
                ]

                customer_consulted_astrologer = any(
                    ind in transcript_lower for ind in post_astro_indicators
                )
                birth_detail_keywords = [
                    "date of birth", "time of birth", "place of birth",
                    "dob", "tob", "pob", "birth details",
                ]
                agent_collected_birth_details = any(
                    kw in transcript_lower for kw in birth_detail_keywords
                )
                agent_setting_up_astro = any(
                    ind in transcript_lower for ind in pre_astro_indicators
                )

                # Determine session type
                if (
                    agent_collected_birth_details
                    and customer_consulted_astrologer
                    and requires_astro_session
                ):
                    is_astro_session = False
                    is_post_astro = True
                    is_full_flow = True
                    active_weights = {
                        "opening": 8, "gemstone": 10, "caratWeight": 10,
                        "budget": 12, "whatsappNumber": 10, "objectionHandling": 10,
                        "professionalism": 10, "closing": 8, "astroDetailing": 12,
                        "accuracy": 10,
                    }
                    weight_type = "FULL FLOW (PRE+POST ASTRO)"
                    scoring_note = (
                        "\n\u26a0\ufe0f FULL FLOW DETECTED: Agent handled BOTH pre-astrologer consultation "
                        "AND post-consultation sales IN THE SAME CALL!\n"
                        "The agent collected birth details (DOB/TOB/POB), then customer said astrologer "
                        "made recommendation, then agent discussed specs.\n"
                        "This is the IDEAL training scenario - agent practices complete customer journey "
                        "from consultation to sale.\n"
                        "Score ALL categories including Agent Approach."
                    )
                elif (
                    customer_consulted_astrologer
                    and requires_astro_session
                    and not agent_collected_birth_details
                ):
                    is_astro_session = False
                    is_post_astro = True
                    is_full_flow = False
                    active_weights = active_sales_weights
                    weight_type = "POST-ASTRO SALES"
                    scoring_note = (
                        "\n\u26a0\ufe0f POST-ASTROLOGER CONSULTATION DETECTED: Customer already consulted "
                        "astrologer and received stone recommendation.\n"
                        "This is now a SALES session. Score: Gemstone identification, Carat Weight, Budget, "
                        "WhatsApp, Objection Handling, Professionalism, Closing, Accuracy, Agent Approach.\n"
                        "Astro Detailing is NOT applicable (customer already consulted)."
                    )
                elif (
                    agent_setting_up_astro
                    and requires_astro_session
                    and not customer_consulted_astrologer
                ):
                    is_astro_session = True
                    is_post_astro = False
                    is_full_flow = False
                    active_weights = active_astro_weights
                    weight_type = "PRE-ASTRO CONSULTATION"
                    scoring_note = (
                        "\n\u26a0\ufe0f PRE-ASTROLOGER CONSULTATION DETECTED: Agent is collecting birth "
                        "details and connecting customer to astrologer.\n"
                        "Score ALL categories including Agent Approach."
                    )
                else:
                    is_astro_session = False
                    is_post_astro = False
                    is_full_flow = False
                    active_weights = active_sales_weights
                    weight_type = "SALES"
                    scoring_note = ""

                # ---- Build scoring prompt ----
                approach_signals = facts.get("agent_approach_signals", {})
                empathy_quotes = approach_signals.get("empathy_quotes", [])
                need_quotes = approach_signals.get("need_exploration_quotes", [])
                trust_quotes = approach_signals.get("trust_building_actions", [])

                scoring_prompt = _build_scoring_prompt(
                    facts=facts,
                    scoring_note=scoring_note,
                    transcript=transcript,
                    weight_type=weight_type,
                    active_weights=active_weights,
                    is_astro_session=is_astro_session,
                    is_full_flow=is_full_flow,
                    customer_mode=customer_mode,
                    stone_name=stone_name,
                    session=session,
                    personality_key=personality_key,
                    empathy_quotes=empathy_quotes,
                    need_quotes=need_quotes,
                    trust_quotes=trust_quotes,
                    approach_signals=approach_signals,
                    requires_astro_session=requires_astro_session,
                )

                response = openai_client.chat.completions.create(
                    model="gpt-4o",
                    messages=[
                        {
                            "role": "system",
                            "content": (
                                "You are a STRICT BUT FAIR sales trainer. Most agents score 50-70. "
                                "Score 75+ is GOOD. Score 85+ is EXCEPTIONAL. Look for RED FLAGS first - "
                                "rude phrases, poor closing, no summary - these TANK scores to MAX CAPS. "
                                "NEVER give 100. NEVER give 95+ unless truly flawless. "
                                "For improvements, cite EXACT QUOTES. Be strict but fair. "
                                "Provide DETAILED scoring_reasons that explain exactly WHY marks were cut "
                                "and WHAT could have been improved with specific examples."
                            ),
                        },
                        {"role": "user", "content": scoring_prompt},
                    ],
                    response_format={"type": "json_object"},
                    temperature=0.1,
                    timeout=90,
                )

                grading_raw = response.choices[0].message.content
                grading = json.loads(grading_raw)

                # Force-populate discovered field from facts (AI sometimes misses it)
                _force_discovered(grading, facts)

                if "total_score" in grading and "overall_score" not in grading:
                    grading["overall_score"] = grading["total_score"]

                required_fields = ["scores", "overall_score", "lead_status"]
                missing = [f for f in required_fields if f not in grading]
                if missing:
                    print(f"[WARN] Grading response missing fields: {missing}")
                    if attempt < max_retries - 1:
                        continue
                    raise ValueError(f"Missing required fields: {missing}")

                print(f"[DEBUG] PASS 2 scoring successful on attempt {attempt + 1}")
                break

            except json.JSONDecodeError as exc:
                print(f"[ERROR] JSON decode error on attempt {attempt + 1}: {exc}")
                if attempt < max_retries - 1:
                    continue
                return jsonify(
                    {"success": False, "error": "Failed to parse grading response. Please try again."}
                ), 500

            except Exception as exc:
                import time

                print(f"[ERROR] Grading API error on attempt {attempt + 1}: {exc}")
                if attempt < max_retries - 1:
                    time.sleep(1)
                    continue
                return jsonify(
                    {"success": False, "error": f"Grading failed after {max_retries} attempts. Please try again."}
                ), 500

        if not grading:
            return jsonify({"success": False, "error": "Grading failed. Please try again."}), 500

        # ----------------------------------------------------------------
        # 8. Validate and normalise scores
        # ----------------------------------------------------------------
        overall_score = _validate_score(grading.get("overall_score", 0))
        grading["overall_score"] = overall_score

        grading["is_astro_session"] = is_astro_session
        grading["session_type"] = "ASTRO" if is_astro_session else "SALES"

        if is_astro_session:
            aw = SCORING_WEIGHTS["astro"]
            scores = grading.get("scores", {})
            recalc = (
                _validate_score(scores.get("gemstone", 70)) * aw.get("gemstone", 9) / 100
                + _validate_score(scores.get("objection_handling", 70)) * aw.get("objectionHandling", 13) / 100
                + _validate_score(scores.get("whatsapp_number", 70)) * aw.get("whatsappNumber", 7) / 100
                + _validate_score(scores.get("professionalism", 80)) * aw.get("professionalism", 9) / 100
                + _validate_score(scores.get("opening", 60)) * aw.get("opening", 7) / 100
                + _validate_score(scores.get("closing", 70)) * aw.get("closing", 7) / 100
                + _validate_score(scores.get("astro_detailing", 70)) * aw.get("astroDetailing", 10) / 100
                + _validate_score(scores.get("accuracy", 70)) * aw.get("accuracy", 10) / 100
                + _validate_score(scores.get("agent_approach", 70)) * aw.get("agentApproach", 10) / 100
            )
            grading["overall_score"] = round(recalc)
            overall_score = grading["overall_score"]

            if grading.get("lead_status") in ("UNQUALIFIED", "COLD"):
                grading["lead_status"] = "ASTRO_HANDOFF"

            print(f"[INFO] Astro session detected - recalculated score: {overall_score}")

        if "scores" in grading and isinstance(grading["scores"], dict):
            for key, value in grading["scores"].items():
                grading["scores"][key] = _validate_score(value)
        else:
            grading["scores"] = {
                "opening": 0, "gemstone": 0, "carat_weight": 0, "budget": 0,
                "whatsapp_number": 0, "objection_handling": 0, "professionalism": 0,
                "closing": 0, "accuracy": 0, "agent_approach": 0,
            }

        # Grade letter
        grading["grade"] = _assign_grade(overall_score)

        for field in ("strengths", "improvements", "critical_errors"):
            if not isinstance(grading.get(field), list):
                grading[field] = []

        valid_statuses = {"ASTRO_TRANSFER", "HOT", "WARM", "COLD", "UNQUALIFIED"}
        if grading.get("lead_status") not in valid_statuses:
            grading["lead_status"] = "UNQUALIFIED"

        session["grading"] = grading
        if "customer_profile" in grading:
            session["customer_profile"] = grading["customer_profile"]
            print(f"[DEBUG] Inferred customer profile: {grading['customer_profile']}")

        session["status"] = "completed"

        # ----------------------------------------------------------------
        # 9. Generate PDF report
        # ----------------------------------------------------------------
        from pdf_report import generate_pdf_report  # local import to avoid circular dep

        try:
            pdf_path = generate_pdf_report(session_id)
        except Exception as exc:
            import traceback

            print(f"[ERROR] PDF generation failed: {exc}")
            traceback.print_exc()
            save_session(session_id)
            return jsonify(
                {
                    "success": False,
                    "error": f"Grading completed but PDF generation failed: {str(exc)}",
                }
            ), 500

        save_session(session_id)
        print(f"[SUCCESS] Session {session_id} graded: {overall_score}/100 ({grading['grade']})")

        return jsonify(
            {
                "success": True,
                "score": int(overall_score),
                "grade": grading["grade"],
                "session_id": session_id,
                "pdf_path": pdf_path,
            }
        )

    except ValueError as exc:
        print(f"[ERROR] Validation error: {exc}")
        return jsonify({"success": False, "error": str(exc)}), 400

    except Exception as exc:
        import traceback

        print(f"[ERROR] Unexpected error in grading: {exc}")
        traceback.print_exc()
        if session_id and session_id in sessions:
            try:
                save_session(session_id)
                print(f"[DEBUG] Saved partial session data for {session_id}")
            except Exception:
                pass
        return jsonify(
            {"success": False, "error": f"An unexpected error occurred during grading: {str(exc)}"}
        ), 500


# ---------------------------------------------------------------------------
# Weight defaults (Change 3 — includes agentApproach)
# ---------------------------------------------------------------------------


def _default_sales_weights() -> dict:
    return {
        "gemstone": 9, "caratWeight": 9, "budget": 13, "objectionHandling": 10,
        "whatsappNumber": 9, "professionalism": 9, "opening": 9, "closing": 9,
        "accuracy": 13, "agentApproach": 10,
    }


def _default_astro_weights() -> dict:
    return {
        "gemstone": 9, "caratWeight": 5, "budget": 13, "objectionHandling": 13,
        "whatsappNumber": 7, "professionalism": 9, "opening": 7, "closing": 7,
        "astroDetailing": 10, "accuracy": 10, "agentApproach": 10,
    }


# ---------------------------------------------------------------------------
# Scoring-prompt builder
# ---------------------------------------------------------------------------


def _build_scoring_prompt(
    *,
    facts: dict,
    scoring_note: str,
    transcript: str,
    weight_type: str,
    active_weights: dict,
    is_astro_session: bool,
    is_full_flow: bool,
    customer_mode: str,
    stone_name: str,
    session: dict,
    personality_key: str,
    empathy_quotes: list,
    need_quotes: list,
    trust_quotes: list,
    approach_signals: dict,
    requires_astro_session: bool,
) -> str:
    """Compose the PASS 2 scoring prompt (Change 3: includes Agent Approach section)."""
    prompt = f"""You are grading a LEAD QUALIFICATION conversation. Use ONLY the facts below.
{scoring_note}

EXTRACTED FACTS FROM TRANSCRIPT:
{json.dumps(facts, indent=2)}

ORIGINAL TRANSCRIPT (for context only):
{transcript[:8000]}

SCORING WEIGHTS TO USE ({weight_type} - from admin settings):"""

    # Weight listing
    if is_astro_session:
        prompt += f"""
- Gemstone: {active_weights.get('gemstone', 9)}%
- Carat Weight: {active_weights.get('caratWeight', 5)}%
- Budget: {active_weights.get('budget', 13)}%
- WhatsApp Number: {active_weights.get('whatsappNumber', 7)}%
- Professionalism: {active_weights.get('professionalism', 9)}%
- Objection Handling: {active_weights.get('objectionHandling', 13)}%
- Opening: {active_weights.get('opening', 7)}%
- Closing: {active_weights.get('closing', 7)}%
- Astro Detailing: {active_weights.get('astroDetailing', 10)}%
- Accuracy & Knowledge: {active_weights.get('accuracy', 10)}%
- Agent Approach: {active_weights.get('agentApproach', 10)}%"""
    else:
        prompt += f"""
- Gemstone: {active_weights.get('gemstone', 9)}%
- Carat Weight: {active_weights.get('caratWeight', 9)}%
- Budget: {active_weights.get('budget', 13)}%
- Objection Handling: {active_weights.get('objectionHandling', 10)}%
- WhatsApp Number: {active_weights.get('whatsappNumber', 9)}%
- Professionalism: {active_weights.get('professionalism', 9)}%
- Opening: {active_weights.get('opening', 9)}%
- Closing: {active_weights.get('closing', 9)}%
- Accuracy & Knowledge: {active_weights.get('accuracy', 13)}%
- Agent Approach: {active_weights.get('agentApproach', 10)}%"""

    # Core criteria
    prompt += f"""

Score each category 0-100 based STRICTLY on the facts:

1. **Opening (0-100)**:
   - Greeting: {facts.get('opening', {}).get('greeting', 'NOT MENTIONED')}
   - Score: 75-85 if professional greeting with name + company intro + set expectations
   - Score: 60-70 if decent intro but didn't set expectations
   - Score: 45-55 if casual/incomplete intro
   - Score: below 40 if poor/no greeting
   - MAX 85 for opening

2. **Gemstone Identification (0-100)**:
   - Customer needed: {facts.get('customer_requirements', {}).get('stone_requested', 'NOT MENTIONED')}
   - Astrologer status: {facts.get('customer_requirements', {}).get('astrologer_consultation_status', 'NOT MENTIONED')}
   - Agent suggested: {facts.get('agent_recommendations', {}).get('stone_suggested', 'NOT MENTIONED')}
   - Score 70-85 if correctly identified and moved to specs
   - Score 40-50 if confused or wrong stone
   - MAX 85"""

    if not is_astro_session:
        prompt += f"""

3. **Carat Weight Qualification (0-100)**:
   - Score: 70-85 if properly discussed with body weight explanation
   - Score: 55-65 if mentioned briefly
   - Score: 40-50 if touched without explanation
   - Score: below 35 if not discussed at all
   - MAX 85

4. **Budget Qualification (0-100)**:
   - Budget: {facts.get('customer_requirements', {}).get('budget_statement', 'NOT REVEALED')}
   - Price inquiries: {facts.get('customer_requirements', {}).get('price_inquiries', [])}
   - If budget stated with numeric range: Score 75-85
   - If customer avoided giving numbers: Score 45-55
   - If never asked: Score 0-30
   - MAX 85

5. **WhatsApp Number (0-100)**:
   - Score: 70-85 if asked + explained clearly
   - Score: 55-65 if asked with brief reason
   - Score: 40-50 if asked without reason
   - Score: below 35 if never asked
   - MAX 85

6. **Objection Handling (0-100)**:
   - Score: 70-85 if all objections handled with specific answers
   - Score: 55-65 if some answers were generic
   - Score: 40-50 if some objections ignored
   - Score: below 35 if most objections ignored
   - MAX 85

7. **Professionalism (0-100)**:
   - Red flags: {facts.get('red_flags', {}).get('rude_language', [])}
   INSTANT MAX CAPS:
   - "Why are you asking me?" or similar rude = MAX 15
   - "I don't care" or dismissive = MAX 10
   - Sounds annoyed/impatient = MAX 25
   - Normal: 60-90 based on tone and patience
   - MAX 90

8. **Closing (0-100)**:
   INSTANT MAX CAPS:
   - Just stopped without goodbye = MAX 15
   - No summary AND no next steps = MAX 25
   - No summary but has next steps = MAX 50
   - Normal: 60-80 for proper closing
   - MAX 80

9. **Accuracy & Knowledge (0-100)**:
   INSTANT MAX CAPS:
   - Wrong stone recommendation = MAX 20
   - Major factual error = MAX 25
   - Misleading information = MAX 20
   - Normal: 65-85 for accurate information
   - MAX 85"""

    else:
        prompt += f"""

3. **WhatsApp Number (0-100)**:
   - Score: 70-85 if asked + explained clearly
   - Score: 55-65 if asked with brief reason
   - Score: 40-50 if just asked without reason
   - Score: below 35 if never asked
   - MAX 85

4. **Objection Handling (0-100)**:
   - Score: 70-85 if all objections handled with specific answers
   - Score: 55-65 if some generic
   - Score: below 35 if most ignored
   - MAX 85

5. **Professionalism (0-100)**:
   - Red flags: {facts.get('red_flags', {}).get('rude_language', [])}
   INSTANT MAX CAPS:
   - "Why are you asking me?" = MAX 15
   - "I don't care" = MAX 10
   - Sounds annoyed = MAX 25
   - MAX 90

6. **Closing (0-100)**:
   INSTANT MAX CAPS:
   - Just stopped = MAX 15
   - No summary AND no next steps = MAX 25
   - MAX 80

7. **Astro Detailing (0-100)**:
   - Score: 70-85 if DOB + TOB + POB all collected
   - Score: 55-65 if DOB + TOB only
   - Score: 40-50 if just DOB
   - Score: below 35 if none collected
   - MAX 85

8. **Accuracy & Knowledge (0-100)**:
   INSTANT MAX CAPS:
   - Wrong stone = MAX 20
   - Major factual error = MAX 25
   - MAX 85"""

    # ---- Change 3: Agent Approach (10th category) ----
    prompt += f"""

{"10" if not is_astro_session else "9"}. **Agent Approach (0-100)** — NEW CATEGORY:
   Evaluates HOW the agent connected with the customer as a person, not just as a lead.

   EMPATHY SIGNALS FOUND: {empathy_quotes}
   NEED EXPLORATION QUOTES: {need_quotes}
   TRUST-BUILDING ACTIONS: {trust_quotes}
   SOLUTION FRAMING: {approach_signals.get('solution_framing', 'NOT DONE')}

   SCORING RUBRIC (be strict):
   - 85-100 EXCEPTIONAL: Agent deeply understood the customer's life situation (career stagnation, marriage delay, health worry, business loss), acknowledged it with genuine empathy, explicitly connected the gemstone to solving that specific problem, and proactively built trust (mentioned certifications, lab reports, return policy, GIA/IGI grading). Customer felt genuinely heard.
   - 65-84 GOOD: Agent showed empathy at least once, explored the reason behind the purchase, and framed the stone as a solution. Minor missed opportunities for deeper connection.
   - 50-64 AVERAGE: Agent was polite and professional but treated the interaction as a transaction. Explored requirements but not the emotional or life context. Minimal trust-building beyond basic courtesy.
   - 35-49 BELOW AVERAGE: Agent barely acknowledged the customer's situation. Focused entirely on product specs, price, and logistics. No emotional connection attempt.
   - 0-34 POOR: Agent was dismissive, rushed, or showed zero interest in why the customer needed the stone. No empathy, no trust-building, no emotional engagement.

   INSTANT CAPS FOR AGENT APPROACH:
   - Agent never asked WHY customer needs the stone at all = MAX 40
   - Agent interrupted or dismissed customer's personal situation = MAX 25
   - Agent made customer feel judged for their beliefs = MAX 20
   - Agent only talked about price without acknowledging need = MAX 35

   EXAMPLES OF EXCEPTIONAL (85+):
   "I understand you've been waiting 3 years for this career to take off - that's genuinely difficult. Many of our clients in similar situations have found Yellow Sapphire (Pukhraj) very powerful for Jupiter's blessings on career growth. Our GIA-certified stones come with a 30-day return policy so you can be completely sure."

   EXAMPLES OF POOR (0-34):
   Jumping directly to: "We have 3 ratti, 5 ratti, 7 ratti available. What's your budget?"
   Without any acknowledgment of why the customer is seeking the stone.

"""

    # JSON output structure
    if is_full_flow or is_astro_session:
        scores_block = """{
    "scores": {
        "opening": <0-100>,
        "gemstone": <0-100>,
        "carat_weight": <0-100>,
        "budget": <0-100>,
        "whatsapp_number": <0-100>,
        "objection_handling": <0-100>,
        "professionalism": <0-100>,
        "closing": <0-100>,
        "astro_detailing": <0-100 or null if not applicable>,
        "accuracy": <0-100>,
        "agent_approach": <0-100>
    },"""
    else:
        scores_block = """{
    "scores": {
        "opening": <0-100>,
        "gemstone": <0-100>,
        "carat_weight": <0-100>,
        "budget": <0-100>,
        "whatsapp_number": <0-100>,
        "objection_handling": <0-100>,
        "professionalism": <0-100>,
        "closing": <0-100>,
        "accuracy": <0-100>,
        "agent_approach": <0-100>
    },"""

    prompt += (
        "Return JSON with scores. SCORING SCALE (BE STRICT BUT FAIR!):\n"
        "- 85+ = Exceptional (achievable with great execution), 70-84 = Good, 55-69 = Average\n"
        "- 45-54 = Below Average, 35-44 = Poor, Below 35 = Fail\n"
        "- Most trainees score 50-70. Score 75+ is GOOD. Score 85+ is EXCEPTIONAL.\n"
        "- CHECK RED FLAGS FIRST! Apply MAX CAPS before anything else!\n"
        "- NEVER give 100. NEVER give 95+ unless truly flawless.\n\n"
        "CRITICAL: The scoring_reasons field is mandatory. Provide DETAILED, SPECIFIC explanations.\n"
        "Each scoring_reason MUST include:\n"
        "1. The actual score given\n"
        "2. What the agent did well (with exact quotes)\n"
        "3. Specific mistakes that caused marks to be deducted (with exact quotes)\n"
        "4. Concrete suggestions for improvement\n\n"
        "For agent_approach specifically: cite exact moments where empathy was shown or missed.\n\n"
        f"CRITICAL: discovered field - Extract from facts.customer_requirements:\n"
        f"- gemstone: '{facts.get('customer_requirements', {}).get('stone_requested', 'Unknown')}'\n"
        f"- purpose: '{facts.get('customer_requirements', {}).get('purpose', 'Unknown')}'\n"
        f"- budget: '{facts.get('customer_requirements', {}).get('budget_statement', 'Unknown')}'\n"
        f"- timeline: '{facts.get('customer_requirements', {}).get('timeline', 'Unknown')}'\n"
        "If fact says 'NOT MENTIONED' or 'NOT REVEALED', set to 'Unknown'.\n\n"
        + scores_block
        + """
    "scoring_reasons": {
        "opening": "<DETAILED explanation>",
        "gemstone": "<DETAILED explanation>",
        "carat_weight": "<DETAILED explanation>",
        "budget": "<DETAILED explanation>",
        "whatsapp_number": "<DETAILED explanation>",
        "objection_handling": "<DETAILED explanation>",
        "professionalism": "<DETAILED explanation>",
        "closing": "<DETAILED explanation>",
        "accuracy": "<DETAILED explanation>",
        "agent_approach": "<DETAILED explanation: cite empathy moments, need exploration, trust-building. Minimum 3-4 sentences.>"
    },
    "overall_score": <0-100>,
    "lead_status": "<HOT/WARM/COLD>",
    "summary": "<2-3 sentences based on facts>",
    "strengths": ["<strength with EXACT QUOTE from transcript>"],
    "improvements": ["<SPECIFIC improvement with EXACT QUOTE. Format: 'Agent said [quote] but should have [correct action]'>"],
    "discovered": {
        "gemstone": "<Extract from facts.stone_requested - exact text or 'Unknown'>",
        "purpose": "<Extract from facts - exact text or 'Unknown'>",
        "budget": "<Extract from facts - exact text or 'Unknown'>",
        "timeline": "<Extract from facts - exact text or 'Unknown'>"
    }
}"""
    )
    return prompt


def _force_discovered(grading: dict, facts: dict) -> None:
    """Overwrite discovered field with values extracted directly from facts."""
    customer_reqs = facts.get("customer_requirements", {})

    def _extract(raw: str | None, empty_tokens: set[str]) -> str:
        if not raw or raw in empty_tokens:
            return "Unknown"
        return raw

    empty = {"NOT MENTIONED", "NOT REVEALED", "Unknown", "N/A", ""}
    grading["discovered"] = {
        "gemstone": _extract(customer_reqs.get("stone_requested"), empty),
        "purpose": _extract(customer_reqs.get("purpose"), empty),
        "budget": _extract(customer_reqs.get("budget_statement"), empty),
        "timeline": _extract(customer_reqs.get("timeline"), empty),
    }
    print(
        f"[DEBUG] Forced discovered: "
        f"gemstone={grading['discovered']['gemstone']}, "
        f"purpose={grading['discovered']['purpose']}, "
        f"budget={grading['discovered']['budget']}, "
        f"timeline={grading['discovered']['timeline']}"
    )


def _assign_grade(score: float) -> str:
    """Convert numeric overall score to a letter grade."""
    if score >= 90:
        return "A"
    if score >= 85:
        return "A-"
    if score >= 80:
        return "B+"
    if score >= 75:
        return "B"
    if score >= 70:
        return "B-"
    if score >= 65:
        return "C+"
    if score >= 60:
        return "C"
    if score >= 55:
        return "C-"
    if score >= 50:
        return "D+"
    if score >= 45:
        return "D"
    if score >= 40:
        return "D-"
    return "F"
