"""Conservative, repeatable website findings and customer-facing reasoning."""
from __future__ import annotations

try:
    from .radar_core import observation
except ImportError:
    from radar_core import observation

VERSION = "strict-audit-2026-11-20"
WIDTHS = (320, 390, 768, 1024, 1440)
RULES = [
    {"title": "One combined app score", "rule": "Any Android or iOS app label on the checked website means zero app points. If neither is listed, award the combined app weight once. Report Android only, iOS only, both or neither separately.",
     "basis": "This is the salon opportunity rule for website advertising, not proof of app-store absence. Unavailable or blocked websites remain unknown and unscored.", "url": ""},
    {"title": "Automatic third-party booking score", "rule": "A confirmed third-party appointment link or embedded booking widget earns the configured booking points automatically. An on-site alternative does not remove those points.",
     "basis": "This is the agency's opportunity rule. Vendor marketing, privacy and support links alone do not establish booking usage.", "url": ""},
    {"title": "Responsiveness", "rule": "Check all five widths. Score horizontal overflow only when it exceeds 8 pixels in two readings and affects ordinary page content. Contained tables, maps and carousels are excluded.",
     "basis": "8 pixels is our measurement tolerance, not a WCAG allowance. WCAG reflow uses 320 CSS pixels and permits content that needs a two-dimensional layout.", "url": "https://www.w3.org/WAI/WCAG22/Understanding/reflow.html"},
    {"title": "Text contrast", "rule": "Use 4.5:1 for ordinary text and 3:1 for large text. Require the same failure twice on a known, opaque background. Exclude inactive controls and identified logos. A lone non-critical text concern stays under review.",
     "basis": "WCAG contrast thresholds; our scoring additionally requires two affected text blocks or a primary action/heading.", "url": "https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html"},
    {"title": "Images and controls", "rule": "Confirm broken visible images with a repeated HTTP error. Check actual label text, referenced labels and icon descriptions before calling an enabled field or control unnamed.",
     "basis": "Network blocks, slow images, placeholder-only labels and uncertain names need review; they are not confirmed failures.", "url": "https://www.w3.org/WAI/WCAG22/Understanding/labels-or-instructions.html"},
    {"title": "Booking and overall UX", "rule": "Recheck a failed booking link. Login requirements, anti-bot pages and rate limits remain uncertain. Sampled checks do not establish that the full booking journey or overall design is good or bad.",
     "basis": "No bookings, payments or forms are submitted. Small text, small touch targets and aesthetic opinions alone earn no issue points.", "url": "https://www.w3.org/WAI/WCAG22/Understanding/target-size-minimum.html"},
]
MANUAL_RULES = {
    "mobile": {"horizontal_overflow": "Horizontal scrolling", "content_clipping": "Content cut off", "navigation_overlap": "Navigation overlaps content"},
    "ui": {"text_contrast": "Text contrast", "broken_images": "Broken visible images", "content_clipping": "Text or controls cut off"},
    "ux": {"field_labels": "Unclear form fields", "control_names": "Unnamed controls", "booking_broken": "Broken booking link", "keyboard_access": "Keyboard access", "task_blocked": "Customer task blocked"},
}


def validate_review(dimension, payload):
    if dimension not in MANUAL_RULES or payload.get("state") not in ("issue", "clear"):
        return {}
    rule = payload.get("review_rule")
    impact = payload.get("impact", "")
    width = payload.get("viewport")
    try:
        width = int(width)
    except (ValueError, TypeError):
        raise ValueError("Record the screen width used for this website review")
    if rule not in MANUAL_RULES[dimension]:
        raise ValueError("Choose a specific rule for this website review")
    if not 320 <= width <= 2560:
        raise ValueError("Review screen width must be between 320 and 2560 pixels")
    if not isinstance(impact, str) or not 15 <= len(impact.strip()) <= 1000:
        raise ValueError("Explain the customer impact in at least 15 characters")
    if payload.get("repeat_checked") is not True:
        raise ValueError("Repeat the observation before confirming a website finding")
    return {"review_rule": rule, "impact": impact.strip(), "viewport": width, "repeat_checked": True}


def _finding(rule, observed, impact, width=None, confirmed=True, **details):
    return {"rule": rule, "observed": observed, "impact": impact, "width": width,
            "confidence": "Reproduced in two readings" if confirmed else "Needs human review",
            "confirmed": confirmed, **details}


def _shared(first, second, key):
    repeat_keys = {x.get("key") for x in second.get(key, []) if isinstance(x, dict) and x.get("key")}
    return [x for x in first.get(key, []) if isinstance(x, dict) and x.get("key") in repeat_keys]


def _result(findings, reviewed, summary, url, scope, checks, limitations):
    confirmed = [item for item in findings if item["confirmed"]]
    state = "issue" if confirmed else "review" if findings else "clear" if reviewed else "unknown"
    reason = " ".join(item["observed"] for item in confirmed[:2]) if confirmed else summary
    return observation(state, reason, [url] if url else [], findings=findings,
                       scope=scope, checks=checks, limitations=limitations, rules_version=VERSION)


def observations(result, url):
    if result.get("status") != "complete":
        return {key: observation(reason=result.get("reason", "The page could not be assessed")) for key in ("mobile", "ui", "ux")}
    metrics = {m["width"]: m for m in result.get("metrics", [])}
    verified = {width: metric for width, metric in metrics.items() if isinstance(metric.get("repeat"), dict)}
    responsive, visual, usability = [], [], []
    for width, metric in verified.items():
        repeated = metric["repeat"]
        excess = min(metric.get("scroll_width", width) - width, repeated.get("scroll_width", width) - width)
        if max(metric.get("scroll_width", width) - width, repeated.get("scroll_width", width) - width) > 8 and excess <= 8:
            responsive.append(_finding("Layout settling", f"The page width changed between readings at {width}px.",
                "Loading or animation may explain the change. The layout needs review before a failure or pass is claimed.", width, False))
        if excess > 8:
            affects_content = _shared(metric, repeated, "overflow_elements")
            if affects_content:
                responsive.append(_finding("Horizontal scrolling", f"At {width}px, the page extends at least {excess}px beyond the screen in both readings.",
                    "Visitors must scroll sideways to view ordinary page content; this can make navigation and reading harder.", width))
            else:
                responsive.append(_finding("Horizontal scrolling", f"Extra page width was measured at {width}px, but ordinary content loss was not confirmed.",
                    "A table, carousel, decoration or animation may explain this. Inspect the screenshot before treating it as a problem.", width, False))
    # Visual and control findings refer to the phone/desktop screenshots, not arbitrary hidden DOM content.
    ui_coverage = []
    ux_coverage = []
    for width in (390, 1440):
        metric = verified.get(width)
        if not metric:
            continue
        repeated = metric["repeat"]
        low = _shared(metric, repeated, "low_contrast")
        actionable = len({x["key"] for x in low}) >= 2 or any(x.get("primary") for x in low)
        if low:
            sample = next((x for x in low if x.get("primary")), low[0])
            visual.append(_finding("Text contrast", f'At {width}px, text such as “{sample.get("text", "visible text")[:65]}” has contrast {sample["ratio"]}:1 against a required {sample["minimum"]}:1.',
                "The affected text may be hard to read, especially for people with low vision.", width, actionable,
                measured=sample["ratio"], required=sample["minimum"]))
        elif metric.get("low_contrast") or repeated.get("low_contrast"):
            visual.append(_finding("Contrast settling", f"The contrast concern at {width}px was not reproduced in both readings.",
                "Fonts, colours or content may still be changing. This does not earn issue points.", width, False))
        broken = _shared(metric, repeated, "broken_images")
        if broken:
            visual.append(_finding("Broken visible images", f"At {width}px, {len(broken)} visible image(s) repeatedly returned a missing-image or server error.",
                "Visitors may miss service or business information and see an incomplete page.", width))
        if metric.get("unconfirmed_images") or repeated.get("unconfirmed_images"):
            visual.append(_finding("Image loading", f"Some images did not load at {width}px; a repeated website error was not confirmed.",
                "A slow connection or blocked request may be responsible. This does not earn issue points.", width, False))
        if max(metric.get("small_text_count", 0), repeated.get("small_text_count", 0)) >= 5:
            visual.append(_finding("Small text", f"At least five text elements below 12px were observed at {width}px.",
                "They may be difficult to read. Font size alone is a review signal, not an automatic design failure.", width, False))
        candidates = max(metric.get("text_candidates", 0), repeated.get("text_candidates", 0))
        checked = min(metric.get("text_elements_checked", 0), repeated.get("text_elements_checked", 0))
        ui_coverage.append(checked >= 3 and candidates > 0 and checked / candidates >= .6)
        fields = _shared(metric, repeated, "unlabelled_fields")
        controls = _shared(metric, repeated, "unnamed_control_items")
        if fields or controls:
            usability.append(_finding("Field and control names", f"At {width}px, {len(fields)} enabled field(s) and {len(controls)} control(s) have no usable name in both readings.",
                "Visitors may not know what to enter or what an action does; assistive technology users can be especially affected.", width))
        elif any(sample.get(key) for sample in (metric, repeated) for key in ("unlabelled_fields", "unnamed_control_items")):
            usability.append(_finding("Control names settling", f"A naming concern at {width}px changed between readings.",
                "The completed page needs review; an initial loading state is not a confirmed usability defect.", width, False))
        if metric.get("placeholder_only_fields"):
            usability.append(_finding("Field instructions", f"At {width}px, {metric['placeholder_only_fields']} field(s) rely on placeholder text without a confirmed label.",
                "Instructions may disappear when typing. Check visible instructions before claiming a usability failure.", width, False))
        if metric.get("small_targets"):
            usability.append(_finding("Touch target size", f"At {width}px, {metric['small_targets']} action target(s) are smaller than 24 pixels in at least one direction.",
                "They may be difficult to tap. Spacing, inline-link and alternative-control exceptions must be checked before scoring a failure.", width, False))
        ux_coverage.append(min(metric.get("control_count", 0), repeated.get("control_count", 0)) > 0)
    landing = result.get("landing") or {}
    statuses = landing.get("http_statuses", [])
    if len(statuses) >= 2 and all(s in (404, 410) or 500 <= s < 600 for s in statuses[:2]) and not landing.get("blocked"):
        usability.append(_finding("Booking link", f"The booking landing page failed on two checks (HTTP {statuses[0]} and {statuses[1]}).",
            "Visitors following the checked booking link may be unable to reach the appointment page."))
    elif landing.get("status") == "unavailable" or landing.get("blocked") or any(code >= 400 for code in statuses):
        usability.append(_finding("Booking path unconfirmed", "The booking landing could not be assessed reliably.",
            "Login, site protection or a temporary connection problem may be involved. This earns no issue points.", confirmed=False))
    limits = "This is a read-only page sample. It does not certify the whole website or prove a complete customer journey."
    results = {
        "mobile": _result(responsive, set(verified) == set(WIDTHS), "No repeated ordinary-page overflow found across all five tested widths." if set(verified) == set(WIDTHS) else "Not all five screen widths have repeat measurements; responsiveness remains unconfirmed.", url,
                          "The sampled page at 320, 390, 768, 1024 and 1440 pixels.", ["Two readings at each width; meaningful page overflow above 8 pixels."], limits),
        "ui": _result(visual, len(ui_coverage) == 2 and all(ui_coverage), "The sampled visual checks passed." if len(ui_coverage) == 2 and all(ui_coverage) else "There is not enough reliably measurable text to pass the visual checks.", url,
                      "Visible content in the 390px phone and 1440px desktop screenshots.", ["Contrast: 4.5:1 ordinary text; 3:1 large text.", "Repeated errors for visible images; at least three measurable text elements and 60% contrast sample coverage for a sampled pass."], limits + " Aesthetic style and whether a design looks dated need human review."),
        "ux": _result(usability, len(ux_coverage) == 2 and all(ux_coverage), "The sampled control-name and checked booking-link tests passed." if len(ux_coverage) == 2 and all(ux_coverage) else "Not enough visible controls were assessed to pass the sampled UX checks.", url,
                      "Visible enabled controls on the sampled page and one booking landing, when available.", ["Check label text, referenced accessible labels and icon descriptions before reporting missing names.", "Repeat booking errors; do not score login, rate-limit or bot-protection blocks."], limits + " Keyboard interaction, form validation, booking completion and overall ease of use still need human review."),
    }
    if landing.get("url"):
        results["ux"]["evidence"] = list(dict.fromkeys([url, landing["url"]]))
    return results
