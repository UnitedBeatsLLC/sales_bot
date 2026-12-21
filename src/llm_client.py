"""
Project Sirens - Frontier VLM Streaming Client
Constructs sales psychology system prompts from store configs, parses customer visual context
(including compressed base64 JPEG crops and attribute metadata), invokes frontier VLM endpoints
with streaming SSE-like token delivery, and chunks completed sentences (. ! ?) directly to Piper TTS.
"""

import asyncio
import base64
import json
import math
import os
import re
from typing import Any, Dict, List, Optional, Tuple

import httpx
import redis.asyncio as redis

try:
    from openai import AsyncOpenAI
except ImportError:
    AsyncOpenAI = None


def _packet_attributes(customer_packet: Any) -> List[str]:
    """Visual attributes as strings; a lone string is one attribute, junk is dropped."""
    if not isinstance(customer_packet, dict):
        return []
    raw = customer_packet.get("attributes", [])
    if isinstance(raw, str):
        return [raw] if raw.strip() else []
    if isinstance(raw, (list, tuple)):
        return [str(a) for a in raw if a is not None and str(a).strip()]
    return []


def _prompt_list(value: Any) -> List[str]:
    """Prompt entries as strings; a lone string is one entry, junk is dropped.

    A hand-edited ``config/prompt_modifiers.json`` can hold a string or a
    number where ``construct_system_prompt`` expects a list. Iterating a
    string silently split it into single-character tactics, and a number
    raised out of prompt building and lost the whole pitch.
    """
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value if v is not None and str(v).strip()]
    return []


def _safe_float(value: Any, default: float = 0.0) -> float:
    """Finite float for a packet value; bool/None/non-finite/junk uses default.

    Vision and Redis payloads can carry ``inf``/``nan``/``true`` where a
    dwell, distance, or win rate is expected. A bare ``float()`` passed
    those through, so an infinite dwell forced the deep-evaluator and
    critical-scarcity branches and a NaN win rate rendered ``nan%``
    into the system prompt. Mirrors ``hub/ab_engine._safe_float``.
    """
    if isinstance(value, bool) or value is None:
        return default
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return result if math.isfinite(result) else default


def _promo_discount_percent(promo: Any) -> float:
    """Promo discount as a percent in [0, 100]; malformed uses 0.0.

    Promotions come from the hand-editable ``config/inventory.json``
    (Python's ``json`` accepts bare ``NaN``/``Infinity`` there), and the
    hub writer's validation does not cover hand edits. Rendering the
    raw value put ``nan%``/``inf%`` into the LLM prompt and into the
    spoken fallback pitch. Mirrors the finite checks in
    ``_safe_float``/``hub._validated_price`` (discounts capped at 100%).
    """
    if not isinstance(promo, dict):
        return 0.0
    return min(100.0, max(0.0, _safe_float(promo.get("discount_percent"), default=0.0)))


def _promo_threshold(value: Any) -> str:
    """Promo threshold as lowercase text; only a string may set the gate.

    Promotions come from the hand-editable ``config/inventory.json``, so
    a dwell-time threshold can be a list or dict where ``match_promotions``
    expects text like ``"30s"``. The old ``str(value).lower()`` searched
    the container's repr for digits, so ``["0s"]`` gated on 0 seconds and
    ``{"seconds": 999}`` gated on 999 instead of the missing-threshold
    default (2.0s). Non-strings mean no usable threshold, mirroring the
    string-only coercion in ``_packet_proximity``.
    """
    return value.strip().lower() if isinstance(value, str) else ""


def _prompt_json_safe(value: Any) -> Any:
    """JSON-safe copy for prompt dumps; non-finite floats become 0.0.

    ``construct_system_prompt`` dumped the inventory items and
    promotions verbatim, so a hand-edited ``config/inventory.json``
    holding bare ``NaN``/``Infinity`` (which Python's ``json`` accepts
    on load) rendered ``NaN`` prices and discounts into the system
    prompt even though the multimodal and spoken paths already degrade
    those values. The stored inventory is not mutated.
    """
    if isinstance(value, float):
        return value if math.isfinite(value) else 0.0
    if isinstance(value, dict):
        return {key: _prompt_json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_prompt_json_safe(item) for item in value]
    return value


def _promotions_for_prompt(promotions: Any) -> Any:
    """Promotions for the prompt dump, with discounts on the percent scale.

    Mirrors ``_promo_discount_percent``: a malformed or over-range
    discount in the raw dump would otherwise tell the LLM to announce
    ``nan%`` or ``250.0%`` off, while every rendered path clamps it.
    """
    safe = _prompt_json_safe(promotions)
    if not isinstance(safe, list):
        return safe
    for promo in safe:
        if isinstance(promo, dict) and "discount_percent" in promo:
            promo["discount_percent"] = _promo_discount_percent(promo)
    return safe


def _packet_temperature(value: Any) -> float:
    """Sampling temperature in [0.0, 2.0]; malformed values use 0.8.

    A junk temperature (text, dict, bool, non-finite, out of range) was
    handed straight to the OpenAI call, which raised and silently lost
    the API path to the deterministic fallback for that pitch.
    """
    return min(2.0, max(0.0, _safe_float(value, default=0.8)))


def _prompt_override(value: Any) -> str:
    """System-prompt override as text; only a string may replace the prompt.

    Detection packets arrive as decoded JSON, so a producer can send a
    dict, list, number, or bool where the hub form sends text. The old
    ``str(value or "")`` stringified those containers, so a malformed
    packet silently replaced the whole system prompt with its repr
    (e.g. ``"{'role': 'x'}"``) instead of keeping the constructed
    prompt. Mirrors the string-only coercion for ``proximity`` in
    ``format_multimodal_user_content``: non-strings mean no override.
    """
    return value.strip() if isinstance(value, str) else ""


def _prompt_text(value: Any, default: str = "") -> str:
    """Prompt text as a string; only a non-empty string counts.

    Config files and detection packets arrive as decoded JSON, so a
    producer can send a dict, list, number, or bool where the prompt
    builder expects framework/store/guidance text. The old f-string
    interpolation stringified those containers, so a malformed value
    silently rendered its repr (e.g. ``"{'role': 'x'}"``) as the sales
    framework or store name in the system prompt. Mirrors the
    string-only coercion in ``_prompt_override``/``_packet_proximity``:
    non-strings and blanks mean no usable text, so the caller's
    fallback applies. Valid strings keep their text (stripped).
    """
    return value.strip() if isinstance(value, str) and value.strip() else default


def _parse_tts_latency_ms(raw: Any) -> int:
    """Latency metric as non-negative int ms; malformed values degrade to 0.

    A bad TTS_LATENCY_METRIC payload (non-numeric text, invalid UTF-8, a
    float string, or a non-bytes payload) must not raise out of the hub
    logging task and silently drop the whole interaction log. A direct
    non-finite float raises OverflowError (not ValueError) on int(), so
    that must be caught too; bools count as junk, not 1 ms.
    """
    if isinstance(raw, bytes):
        try:
            raw = raw.decode("utf-8")
        except (UnicodeDecodeError, ValueError):
            return 0
    if raw is None or isinstance(raw, bool):
        return 0
    try:
        return max(0, int(raw))
    except (TypeError, ValueError, OverflowError):
        pass
    try:
        return max(0, int(float(raw)))
    except (TypeError, ValueError, OverflowError):
        return 0


async def _release_pubsub(pubsub) -> None:
    """Unsubscribe and close a pub/sub, ignoring release failures.

    ``log_to_hub`` creates one pub/sub per interaction to wait for the
    TTS latency metric. It only unsubscribed, which does not return
    the pub/sub's pooled connection, so a long-running kiosk leaked
    one Redis connection per pitch until the pool or Redis client
    limit was reached. Release must never raise: a Redis hiccup while
    closing must not drop the hub log that follows (the old bare
    ``unsubscribe()`` in a ``finally`` did exactly that), and test
    fakes or older clients without ``aclose`` must still be usable.
    Cancellation is not swallowed (it is not an ``Exception``).
    """
    for method_name in ("unsubscribe", "aclose"):
        method = getattr(pubsub, method_name, None)
        if method is None:
            continue
        try:
            result = method()
            if hasattr(result, "__await__"):
                await result
        except Exception:
            pass


async def load_configs() -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Loads inventory and sales psychology prompt modifiers from disk in real time."""
    inventory = {"store_name": "Unknown", "items": []}
    prompt_modifiers = {"sales_framework": "Generic", "tactics_enforced": [], "constraints": []}

    for prefix in ["", "../"]:
        inv_path = os.path.join(prefix, "config/inventory.json")
        prompt_path = os.path.join(prefix, "config/prompt_modifiers.json")

        if os.path.exists(inv_path):
            try:
                with open(inv_path, "r") as f:
                    loaded_inventory = json.load(f)
                if isinstance(loaded_inventory, dict):
                    inventory = loaded_inventory
                else:
                    print(f"Error loading {inv_path}: top level is not an object; using defaults.")
            except Exception as e:
                print(f"Error loading {inv_path}: {e}")

        if os.path.exists(prompt_path):
            try:
                with open(prompt_path, "r") as f:
                    loaded_modifiers = json.load(f)
                if isinstance(loaded_modifiers, dict):
                    prompt_modifiers = loaded_modifiers
                else:
                    print(f"Error loading {prompt_path}: top level is not an object; using defaults.")
            except Exception as e:
                print(f"Error loading {prompt_path}: {e}")

    return inventory, prompt_modifiers


def match_promotions(promotions: List[Dict[str, Any]], customer_packet: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Evaluates customer sensory context (dwell time, proximity, visual traits) against
    active promotional incentive rules to determine which discounts apply dynamically.
    """
    matched = []
    if not isinstance(customer_packet, dict) or not isinstance(promotions, list):
        return matched
    dwell_time = _safe_float(customer_packet.get("dwell_time_s", 0.0))
    attributes = [a.lower() for a in _packet_attributes(customer_packet)]
    attributes_str = " ".join(attributes)

    for promo in promotions:
        if not isinstance(promo, dict):
            continue
        trigger_type = promo.get("trigger_type", "all_items")
        threshold = _promo_threshold(promo.get("threshold", ""))

        if trigger_type == "all_items":
            matched.append(promo)
        elif trigger_type == "weather_or_apparel":
            if any(term in attributes_str for term in ["outerwear", "jacket", "coat", "windbreaker", "rain"]):
                matched.append(promo)
        elif trigger_type == "dwell_time":
            # Extract numeric seconds if possible (e.g. '30s' -> 30.0 or '1.5s' -> 1.5)
            match = re.search(r"(\d+(\.\d+)?)", threshold)
            target_dwell = float(match.group(1)) if match else 2.0
            if dwell_time >= target_dwell:
                matched.append(promo)
        else:
            matched.append(promo)

    return matched


def construct_system_prompt(
    inventory: Dict[str, Any],
    prompt_modifiers: Dict[str, Any],
    bandit_insights: Optional[Dict[str, Any]] = None
) -> str:
    """
    Constructs comprehensive retail behavioral prompt incorporating store inventory,
    psychological rules, and multi-armed bandit empirical framework performance insights.
    """
    if not isinstance(inventory, dict):
        inventory = {}
    if not isinstance(prompt_modifiers, dict):
        prompt_modifiers = {}
    if not isinstance(bandit_insights, dict):
        bandit_insights = None
    framework = _prompt_text(
        prompt_modifiers.get("sales_framework"), "Pattern Interrupt Cold-Open"
    )
    if bandit_insights:
        recommended = _prompt_text(bandit_insights.get("recommended_framework"), "")
        if recommended:
            framework = recommended

    store_name = _prompt_text(inventory.get("store_name"), "Store")
    system_prompt = (
        f"You are an elite, highly charismatic retail sales professional operating in {store_name}.\n"
        f"Primary Framework: {framework}\n"
    )

    if bandit_insights:
        system_prompt += "Multi-Armed Bandit Empirical Optimization Insights:\n"
        if "win_rate" in bandit_insights:
            win_rate = _safe_float(bandit_insights["win_rate"], default=0.0)
            system_prompt += f"- Top Performing Strategy Win Rate: {win_rate:.1f}%\n"
        guidance = _prompt_text(bandit_insights.get("guidance"), "")
        if guidance:
            system_prompt += f"- Execution Directive: {guidance}\n"
        confidence_interval = _prompt_text(
            bandit_insights.get("confidence_interval"), ""
        )
        if confidence_interval:
            system_prompt += f"- Conversion 95% Confidence: {confidence_interval}\n"

    system_prompt += f"Inventory Available:\n{json.dumps(_prompt_json_safe(inventory.get('items', [])), indent=2)}\n"

    promotions = inventory.get("promotions", [])
    if promotions:
        system_prompt += f"Active Promotional Rules & Dynamic Discounts:\n{json.dumps(_promotions_for_prompt(promotions), indent=2)}\n"

    system_prompt += "Tactics to enforce:\n"
    for tactic in _prompt_list(prompt_modifiers.get("tactics_enforced", [])):
        system_prompt += f"- {tactic}\n"

    system_prompt += "Constraints:\n"
    for constraint in _prompt_list(prompt_modifiers.get("constraints", [])):
        system_prompt += f"- {constraint}\n"

    return system_prompt


def _config_api_key(value: Any, fallback: Optional[str]) -> Optional[str]:
    """API key from config as text; non-string values keep the fallback.

    A hand-edited ``config/system_config.json`` can hold a number, bool,
    or object where the key is expected. Returning that raw made
    ``generate_sales_response`` call ``.strip()`` on it before its API
    try block, so the pitch died instead of using the fallback. String
    values pass through, including empty (which disables the API path).
    """
    return value if isinstance(value, str) else fallback


def get_system_config() -> Tuple[Optional[str], str]:
    """Retrieves runtime API credentials and vision mode configuration."""
    api_key = os.getenv("OPENAI_API_KEY")
    use_mock_vision = os.getenv("USE_MOCK_VISION", "True")

    for path in ["config/system_config.json", "../config/system_config.json"]:
        if os.path.exists(path):
            try:
                with open(path, "r") as f:
                    conf = json.load(f)
                if not isinstance(conf, dict):
                    continue
                api_key = _config_api_key(conf.get("OPENAI_API_KEY", api_key), api_key)
                use_mock_vision = conf.get("USE_MOCK_VISION", use_mock_vision)
                break
            except Exception:
                pass

    return api_key, use_mock_vision


def derive_customer_persona(customer_packet: Dict[str, Any]) -> Dict[str, str]:
    """
    Derives real-time customer persona and product affinity mapping from visual sensory attributes
    and engagement signals (e.g. dwell time, proximity, apparel traits).
    Returns a dictionary with 'persona', 'recommended_category', and 'behavioral_tone'.
    """
    attributes = [a.lower() for a in _packet_attributes(customer_packet)]
    attr_text = " ".join(attributes)
    dwell_time = _safe_float(customer_packet.get("dwell_time_s", 0.0)) if isinstance(customer_packet, dict) else 0.0

    if any(k in attr_text for k in ["runner", "sneakers", "athletic", "gym", "sport", "shorts"]):
        return {
            "persona": "Athletic / Commuter",
            "recommended_category": "Footwear & Activewear",
            "behavioral_tone": "High-energy, performance-focused, metrics and agility driven"
        }
    elif any(k in attr_text for k in ["jacket", "coat", "outerwear", "windbreaker", "hoodie", "rain"]):
        return {
            "persona": "Weather-Conscious / Urban Traveler",
            "recommended_category": "Outerwear & Weather-Protection",
            "behavioral_tone": "Comfort-oriented, technical fabric durability, outdoor readiness"
        }
    elif any(k in attr_text for k in ["coffee", "cup", "drink", "backpack", "tote", "bag"]):
        return {
            "persona": "Lifestyle / Urban Browser",
            "recommended_category": "Daily Carry & Lifestyle Accessories",
            "behavioral_tone": "Approachable, conversational, casual aesthetic appreciation"
        }
    elif dwell_time >= 5.0:
        return {
            "persona": "Deep Evaluator / Quality Seeker",
            "recommended_category": "Flagship Essentials",
            "behavioral_tone": "Consultative, value-driven, attention to fine craftsmanship and warranty"
        }
    else:
        return {
            "persona": "Spontaneous Shopper",
            "recommended_category": "Trending Showcase",
            "behavioral_tone": "Intriguing, charismatic, direct pattern-interrupt opening"
        }


def _packet_proximity(value: Any) -> str:
    """Proximity as lowercase text; only a string may classify proximity.

    Detection packets arrive as decoded JSON, so a producer can send a
    list, dict, number, bool, or None where vision sends text. The old
    ``str(value).lower()`` stringified those containers, so a repr
    containing "close"/"mid" (e.g. ``["close"]``) triggered the close
    branches and false scarcity claims, and the repr leaked into the
    directive text. Mirrors the string-only coercion for ``proximity``
    in ``format_multimodal_user_content``: non-strings mean no proximity
    signal, so classification falls back to the numeric distance. A
    missing key keeps the caller's "mid-range" default.
    """
    return value.strip().lower() if isinstance(value, str) else ""


def derive_scarcity_and_urgency(customer_packet: Dict[str, Any]) -> Tuple[str, str]:
    """
    Derives real-time scarcity and urgency modifiers from dwell time and spatial proximity data.
    - Dwell time: longer dwell (>5.0s) suggests deep hesitation or interest; moderate dwell (>=2.0s) suggests consideration.
    - Proximity: close (<=1.2m) demands direct exclusivity; mid-range (1.2-2.5m) creates hook urgency; far (>2.5m) creates directional draw.
    Returns (urgency_level, directive_instruction).
    """
    if not isinstance(customer_packet, dict):
        customer_packet = {}
    dwell_time = _safe_float(customer_packet.get("dwell_time_s", 0.0))
    proximity = _packet_proximity(customer_packet.get("proximity", "mid-range"))
    distance_m = _safe_float(customer_packet.get("distance_m", 1.8), default=1.8)

    # Proximity classification
    is_close = "close" in proximity or distance_m <= 1.2
    is_mid = "mid" in proximity or (1.2 < distance_m <= 2.5)

    if dwell_time >= 5.0 and is_close:
        urgency_level = "CRITICAL_SCARCITY"
        directive = (
            f"Customer has dwelled for {dwell_time:.1f}s at intimate proximity ({distance_m}m). "
            "They are heavily hesitating or considering a purchase. Deliver an intense scarcity hook: "
            "emphasize that this item has only 1 or 2 units remaining today or that a promotional discount expires in moments."
        )
    elif dwell_time >= 3.0:
        urgency_level = "HIGH_URGENCY"
        directive = (
            f"Customer has dwelled for {dwell_time:.1f}s ({proximity}, {distance_m}m). "
            "Leverage social proof and inventory scarcity: mention that popular sizes or stock in this category "
            "are selling out fast this afternoon."
        )
    elif is_close:
        urgency_level = "MODERATE_URGENCY"
        directive = (
            f"Customer is directly at the kiosk ({distance_m}m). "
            "Offer a brisk, urgent preview: 'Just unpacked our final batch of these today!'"
        )
    elif is_mid:
        urgency_level = "MILD_SCARCITY"
        directive = (
            f"Customer approaching at mid-range ({distance_m}m). "
            "Use an observational scarcity hook to stop them before they walk past."
        )
    else:
        urgency_level = "STANDARD"
        directive = "Customer at distance. Warm pattern interrupt to invite them closer."

    return urgency_level, directive


def format_multimodal_user_content(
    customer_packet: Dict[str, Any],
    matched_promos: Optional[List[Dict[str, Any]]] = None
) -> List[Dict[str, Any]]:
    """
    Constructs OpenAI/Gemini compatible multimodal message content containing
    descriptive customer attributes, dwell time, calibrated distance, dynamic scarcity directives,
    and personalized promotional triggers.
    """
    if not isinstance(customer_packet, dict):
        customer_packet = {}
    attributes_str = ", ".join(_packet_attributes(customer_packet))
    proximity = customer_packet.get("proximity", "near")
    if not isinstance(proximity, str):
        proximity = "near"
    # Render the same coerced numbers the persona/scarcity logic uses:
    # a raw non-finite dwell/distance rendered "nanm"/"infs" into the
    # prompt even though derive_* had already degraded it safely.
    distance_m = _safe_float(customer_packet.get("distance_m", 1.8), default=1.8)
    dwell_time_s = _safe_float(customer_packet.get("dwell_time_s", 0.0))

    urgency_level, scarcity_directive = derive_scarcity_and_urgency(customer_packet)
    persona_data = derive_customer_persona(customer_packet)

    prompt_text = (
        f"A customer is in the interaction zone (proximity: {proximity}, distance: {distance_m}m, dwell_time: {dwell_time_s}s).\n"
        f"Detected visual features: {attributes_str}.\n"
        f"Inferred Customer Persona: {persona_data['persona']}\n"
        f"Recommended Product Affinity: {persona_data['recommended_category']}\n"
        f"Behavioral Tone: {persona_data['behavioral_tone']}\n"
        f"Dynamic Urgency Level: {urgency_level}\n"
        f"Behavioral Scarcity Directive: {scarcity_directive}\n"
    )

    valid_promos = (
        [p for p in matched_promos if isinstance(p, dict)]
        if isinstance(matched_promos, (list, tuple))
        else []
    )
    if valid_promos:
        promo_descriptions = [f"{_prompt_text(p.get('rule_name'), '')}: {_promo_discount_percent(p)}% off ({_prompt_text(p.get('description'), '')})" for p in valid_promos]
        prompt_text += f"Matched Dynamic Promotional Triggers for Customer Context:\n- " + "\n- ".join(promo_descriptions) + "\n"
        prompt_text += "Autonomously weave the matched promotional discount and scarcity incentive into your opening pitch.\n"

    bandit_insights = customer_packet.get("bandit_insights")
    if bandit_insights and isinstance(bandit_insights, dict):
        active_framework = _prompt_text(
            bandit_insights.get("recommended_framework"), ""
        )
        if active_framework:
            prompt_text += f"Active Bandit Framework: {active_framework}\n"

    prompt_text += "Engage them immediately with a charismatic, observational pattern interrupt incorporating the scarcity directive."

    content_parts: List[Dict[str, Any]] = [{"type": "text", "text": prompt_text}]

    frame_data = customer_packet.get("frame_data")
    if frame_data and isinstance(frame_data, str) and len(frame_data) > 100:
        content_parts.append({
            "type": "image_url",
            "image_url": {
                "url": f"data:image/jpeg;base64,{frame_data}",
                "detail": "low"
            }
        })

    return content_parts


_RATE_LIMIT_MAX_ATTEMPTS = 3
_RATE_LIMIT_BASE_DELAY_S = 0.5


def _is_rate_limit_error(exc: BaseException) -> bool:
    """True for OpenAI HTTP 429s; every other API error fails fast.

    The SDK's ``RateLimitError`` carries ``status_code == 429`` (and
    test doubles often carry only the message), so accept the status
    attribute, the class name, or a ``429`` in the message. Auth and
    other 4xx/5xx errors are not retried: replaying them only delays
    the deterministic fallback.
    """
    status = getattr(exc, "status_code", None)
    if status is None:
        status = getattr(exc, "status", None)
    if status == 429:
        return True
    if "ratelimit" in type(exc).__name__.lower().replace("_", ""):
        return True
    return "429" in str(exc)


async def _create_chat_completion(client, **kwargs):
    """Create a chat completion, retrying only 429s with backoff.

    Bounded at ``_RATE_LIMIT_MAX_ATTEMPTS`` total attempts with
    exponential delays (0.5s, 1.0s). The last 429 (and any non-429
    error) propagates so the caller reaches its fallback exactly once.
    Cancellation is never swallowed.
    """
    for attempt in range(_RATE_LIMIT_MAX_ATTEMPTS):
        try:
            return await client.chat.completions.create(**kwargs)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if not _is_rate_limit_error(exc) or attempt == _RATE_LIMIT_MAX_ATTEMPTS - 1:
                raise
            await asyncio.sleep(_RATE_LIMIT_BASE_DELAY_S * (2 ** attempt))


async def generate_sales_response(sys_prompt: str, customer_packet: Dict[str, Any]) -> str:
    """
    Generates the sales pitch based on system prompt, customer context, and dynamic scarcity elements.
    If an OpenAI API key is configured and valid, uses the multimodal chat completion API.
    Otherwise, gracefully falls back to deterministic psychological responses with scaled urgency,
    promotional recommendations, and bandit-informed strategies.
    """
    if not isinstance(customer_packet, dict):
        customer_packet = {}
    api_key, _ = get_system_config()

    temperature = _packet_temperature(customer_packet.get("temperature", 0.8))
    override_prompt = _prompt_override(customer_packet.get("system_prompt_override"))
    if override_prompt:
        sys_prompt = override_prompt

    # Extract matched dynamic promotions if available in customer_packet
    _raw_promos = customer_packet.get("matched_promos", [])
    matched_promos = (
        [p for p in _raw_promos if isinstance(p, dict)]
        if isinstance(_raw_promos, list)
        else []
    )

    if api_key and api_key.strip() and AsyncOpenAI is not None:
        try:
            client = AsyncOpenAI(api_key=api_key)
            user_content = format_multimodal_user_content(customer_packet, matched_promos=matched_promos)

            response = await _create_chat_completion(
                client,
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": user_content}
                ],
                max_tokens=150,
                temperature=temperature
            )
            return response.choices[0].message.content.strip()
        except Exception as e:
            print(f"Frontier VLM API Error (falling back to local mock): {e}")

    # Fallback heuristic sales psychology logic with dynamic scarcity, persona tailoring, & promotions
    lower_attrs = " ".join(_packet_attributes(customer_packet)).lower()
    urgency_level, _ = derive_scarcity_and_urgency(customer_packet)
    persona_data = derive_customer_persona(customer_packet)

    scarcity_suffix = ""
    if urgency_level == "CRITICAL_SCARCITY":
        scarcity_suffix = " Just a heads up, we only have one or two units left of this before stock clears out today!"
    elif urgency_level == "HIGH_URGENCY":
        scarcity_suffix = " These have been flying off the rack this morning, so definitely grab a look before our current allocation sells out."
    elif urgency_level == "MODERATE_URGENCY":
        scarcity_suffix = " We just put out our last batch for the weekend."

    # Promotional hook injection into fallback pitch
    promo_hook = ""
    if matched_promos:
        top_promo = matched_promos[0]
        promo_hook = f" Plus, your visit qualifies for our {_prompt_text(top_promo.get('rule_name'), '')} offering {_promo_discount_percent(top_promo)}% off today!"

    if persona_data["persona"] == "Athletic / Commuter":
        pitch = "Hey there, love the athletic look—if you're out tracking steps today, you need to check out our newest ultralight SonicStride runners."
    elif persona_data["persona"] == "Weather-Conscious / Urban Traveler":
        pitch = "That's a serious winter coat. You look like you're actually ready for this wind outside! Come feel how incredibly lightweight this fleece option is right here."
    elif persona_data["persona"] == "Lifestyle / Urban Browser":
        pitch = "Hey, looks like you've got your coffee fuel for the day! While you're exploring, let me show you our featured accessories."
    elif persona_data["persona"] == "Deep Evaluator / Quality Seeker":
        pitch = "I see you appreciate the craftsmanship. Take a closer look at the hydrophobic nanopore weave—built to last a lifetime."
    else:
        pitch = "Hey there! If you have a minute, I'd love to show you something that just arrived in store."

    return (pitch + promo_hook + scarcity_suffix).strip()


def chunk_text_stream(full_text: str) -> List[str]:
    """
    Splits text stream into sentence chunks punctuated by (. ! ?) to allow
    immediate text-to-speech audio piping while the remainder generates.
    A non-string response (None or a malformed payload) yields no chunks
    instead of raising out of the streaming path.
    """
    if not isinstance(full_text, str):
        return []
    chunks = []
    buffer = ""
    for token in full_text.split(" "):
        if not token:
            continue
        buffer += token + " "
        if re.search(r'[.!?]', buffer):
            chunks.append(buffer.strip())
            buffer = ""

    if buffer.strip():
        chunks.append(buffer.strip())

    return chunks


async def _publish_audio_chunk(redis_client, chunk) -> bool:
    """Publish one audio chunk; True only when Redis accepted it.

    The streaming loop published with a bare ``await
    redis_client.publish``, so a transient Redis failure raised out of
    ``process_vlm_stream``: the remaining chunks were lost, the pitch
    returned as empty, and the hub interaction log (created after the
    loop) never ran. A failed chunk is logged and reported as False so
    the caller skips that chunk, still returns the pitch, and still logs
    the interaction, mirroring ``src/vision.py`` ``_publish_detection``.
    Cancellation still propagates.
    """
    channel = "AUDIO_CHUNK_READY"
    try:
        await redis_client.publish(channel, chunk)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        print(f"VLM stream: audio chunk publish failed ({exc}); skipping chunk.")
        return False
    return True


async def process_vlm_stream(data: str, redis_client=None) -> str:
    """
    Asynchronous VLM stream processor: parses customer detection payload,
    generates response, chunks sentences into Redis AUDIO_CHUNK_READY, and
    posts telemetry asynchronously to Hub API.
    """
    try:
        if isinstance(data, (str, bytes)):
            try:
                packet = json.loads(data)
            except (ValueError, TypeError):
                print("VLM stream error: malformed detection payload; skipping.")
                return ""
        else:
            packet = data
        if not isinstance(packet, dict):
            print("VLM stream error: detection payload is not an object; skipping.")
            return ""
        inventory, prompt_modifiers = await load_configs()

        # Dynamic promotional matching based on customer context
        promotions = inventory.get("promotions", [])
        matched_promos = match_promotions(promotions, packet)
        packet["matched_promos"] = matched_promos

        bandit_insights = packet.get("bandit_insights")
        sys_prompt = construct_system_prompt(inventory, prompt_modifiers, bandit_insights=bandit_insights)

        simulated_response = await generate_sales_response(sys_prompt, packet)

        # Stream chunking to hide latency
        chunks = chunk_text_stream(simulated_response)
        for chunk in chunks:
            await asyncio.sleep(0.01) # Simulate token streaming cadence
            if redis_client:
                await _publish_audio_chunk(redis_client, chunk)

        # Background interaction logging to central Hub
        async def log_to_hub():
            try:
                latency_ms = 0
                if redis_client:
                    await asyncio.sleep(0.5)
                    pubsub = redis_client.pubsub()
                    await pubsub.subscribe("TTS_LATENCY_METRIC")

                    try:
                        async with asyncio.timeout(2.0):
                            async for msg in pubsub.listen():
                                if msg["type"] == "message":
                                    latency_ms = _parse_tts_latency_ms(msg["data"])
                                    break
                    except TimeoutError:
                        pass
                    finally:
                        await _release_pubsub(pubsub)

                attributes_str = ", ".join(_packet_attributes(packet))
                auth_str = f"{os.getenv('ADMIN_USER', 'admin')}:{os.getenv('ADMIN_PASS', 'password')}"
                b64_auth = base64.b64encode(auth_str.encode()).decode()

                async with httpx.AsyncClient(timeout=3.0) as http_client:
                    hub_url = os.getenv("HUB_URL", "http://localhost:8000")
                    await http_client.post(
                        f"{hub_url}/api/log_interaction",
                        headers={"Authorization": f"Basic {b64_auth}"},
                        json={
                            "attributes": attributes_str,
                            "response": simulated_response,
                            # Only text may name the framework in the hub
                            # log: a hand-edited config can hold a dict,
                            # list, number, or null here, and the hub's
                            # InteractionCreate (str field) rejects those
                            # with 422, silently dropping the whole log.
                            # Mirrors construct_system_prompt's coercion.
                            "sales_framework": _prompt_text(
                                prompt_modifiers.get("sales_framework"), "Unknown"
                            ),
                            "tts_latency_ms": latency_ms
                        }
                    )
            except Exception as e:
                print(f"Failed to log interaction to Hub: {e}")

        asyncio.create_task(log_to_hub())
        return simulated_response

    except Exception as e:
        print(f"VLM stream error: {e}")
        return ""


# Vision publishes plain "CUSTOMER_DETECTED" (src/vision.py) while the
# benchmark and hub tests publish "CUSTOMER_DETECTED:<NODE_ID>"; listen
# for both shapes, mirroring src/analytics.py and src/audio_output.py.
# Publishers are untouched, so the canonical convention stays open.
DETECTION_CHANNEL_PATTERNS = ("CUSTOMER_DETECTED", "CUSTOMER_DETECTED:*")


def _decode_detection_payload(raw):
    """Detection payload as text, or None when it is not valid UTF-8 text."""
    if isinstance(raw, str):
        return raw
    try:
        return raw.decode("utf-8")
    except (UnicodeDecodeError, AttributeError, TypeError):
        return None


def _default_redis_url():
    """Redis URL for the LLM listener: REDIS_URL, else REDIS_HOST.

    Every sibling service builds its client from ``REDIS_HOST``
    (``src/analytics.py``, ``src/audio_input.py``, ``src/audio_output.py``,
    ``src/pos_client.py``), and ``src/main.py`` builds the vision loop's
    URL the same way, but this listener used only ``REDIS_URL`` with a
    localhost default. In the Docker edge node ``REDIS_HOST=redis`` is
    set and ``REDIS_URL`` is not (``docker-compose.yml``), so the LLM
    agent alone tried localhost, never connected, and died while vision
    and audio kept running. ``REDIS_URL`` still wins when set.
    """
    return os.getenv("REDIS_URL") or f"redis://{os.getenv('REDIS_HOST', 'localhost')}:6379"


async def handle_events(redis_client=None):
    """Listen for customer detections and stream a pitch for each one.

    A malformed payload is logged and skipped; cancelling the task
    still ends the loop. A caller-supplied client stays caller-owned.
    """
    own_client = redis_client is None
    client = redis_client or redis.from_url(_default_redis_url())
    pubsub = None
    try:
        pubsub = client.pubsub()
        await pubsub.psubscribe(*DETECTION_CHANNEL_PATTERNS)
        print("LLM agent listening for customer detections...")
        async for message in pubsub.listen():
            if message["type"] != "pmessage":
                continue
            try:
                payload = _decode_detection_payload(message["data"])
                if payload is None:
                    print("LLM agent: skipping malformed detection payload.")
                    continue
                await process_vlm_stream(payload, client)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                print(f"LLM agent: skipping unprocessable detection ({exc}).")
    except asyncio.CancelledError:
        print("LLM agent: cancelled event listener.")
    finally:
        # Release the subscription even when the client is caller-owned:
        # only closing an owned client dropped it, so a reused client
        # kept receiving detections after this listener had stopped.
        # _release_pubsub never raises, so shutdown cannot fail here.
        if pubsub is not None:
            await _release_pubsub(pubsub)
        if own_client:
            await client.aclose()
