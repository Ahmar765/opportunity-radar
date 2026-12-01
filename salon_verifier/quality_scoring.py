"""Explainable data-quality indices; proposed corrections remain separate."""
from __future__ import annotations

VERSION = "quality-v1"
WEIGHTS = {"completeness": 50, "validity": 30, "evidence": 20}
FORMAT_ROLES = {"date", "companyemail", "owneremail", "companyphone", "ownerphone", "companywebsite",
                "linkedincompany", "linkedinowner", "companyemaildomain", "zipcode"}
EVIDENCE_ROLES = {"companyname", "companywebsite", "companyemail", "companyphone", "companyaddress",
                  "companycountry", "city", "state", "zipcode", "ownername", "owneremail", "ownerphone",
                  "linkedincompany", "linkedinowner", "industry"}
SUPPORTED = {"reference_match", "public_mention", "structured_match", "reachable", "website_filled"}
REVIEW = {"missing", "invalid", "conflict", "reference_conflict", "needs_review", "fetch_failed", "website_corrected"}


def _percent(good, total):
    return round(good / total * 100, 1) if total else None


def snapshot(rows, fields, roles, missing, format_result, supported=()):
    scored = [field for field in fields if roles.get(field, "internal") != "internal"]
    total = len(rows) * len(scored)
    complete = valid = format_total = evidence = evidence_total = 0
    supported = set(supported)
    for row_id, row in enumerate(rows, 1):
        for field in scored:
            value = row.get(field, "")
            present = not missing(value)
            complete += present
            role = roles[field]
            if role in FORMAT_ROLES and present:
                status = format_result(field, value, row)[0]
                if status in ("format_valid", "consistent", "invalid", "conflict"):
                    format_total += 1
                    valid += status in ("format_valid", "consistent")
            if role in EVIDENCE_ROLES:
                evidence_total += 1
                evidence += present and (row_id, field) in supported
    metrics = {"completeness": {"passed": complete, "total": total, "percent": _percent(complete, total)},
               "validity": {"passed": valid, "total": format_total, "percent": _percent(valid, format_total)},
               "evidence": {"passed": evidence, "total": evidence_total, "percent": _percent(evidence, evidence_total)}}
    available = {name: WEIGHTS[name] for name, metric in metrics.items() if metric["percent"] is not None}
    weight = sum(available.values())
    score = round(sum(metrics[name]["percent"] * value for name, value in available.items()) / weight, 1) if weight else None
    return {"score": score, "metrics": metrics, "scored_columns": len(scored),
            "unscored_columns": len(fields) - len(scored), "scored_cells": total,
            "missing_cells": total - complete, "invalid_cells": format_total - valid}


def comparison(rows, fields, roles, missing, format_result, checks, before=None):
    """Score the exported values and, separately, a preview with suggestions applied."""
    before = before or snapshot(rows, fields, roles, missing, format_result)
    actual = [dict(row) for row in rows]
    proposed = [dict(row) for row in rows]
    actual_support, proposed_support = set(), set()
    filled = suggestions = review = confirmed = 0
    changed_rows, filled_rows, suggested_rows = set(), set(), set()
    scored = {field for field in fields if roles.get(field, "internal") != "internal"}
    for check in checks:
        row_id, field, status = check["row_id"], check["field"], check["status"]
        if field not in scored or not 1 <= row_id <= len(rows):
            continue
        key = row_id, field
        if status == "website_filled" and missing(rows[row_id - 1].get(field, "")) and not missing(check["value"]):
            actual[row_id - 1][field] = proposed[row_id - 1][field] = check["value"]
            filled += 1
            filled_rows.add(row_id)
            changed_rows.add(row_id)
        if status == "website_corrected" and check.get("corrected_value"):
            proposed[row_id - 1][field] = check["corrected_value"]
            proposed_support.add(key)
            suggestions += 1
            suggested_rows.add(row_id)
            changed_rows.add(row_id)
        if status in SUPPORTED and check.get("evidence"):
            actual_support.add(key)
            proposed_support.add(key)
            confirmed += 1
        review += status in REVIEW
    after = snapshot(actual, fields, roles, missing, format_result, actual_support)
    preview = snapshot(proposed, fields, roles, missing, format_result, proposed_support)
    gain = round(after["score"] - before["score"], 1) if before["score"] is not None and after["score"] is not None else None
    return {"after": after, "with_suggestions": preview, "gain": gain,
            "changes": {"filled_fields": filled, "suggested_corrections": suggestions,
                        "source_supported_fields": confirmed, "fields_to_review": review,
                        "rows_updated": len(filled_rows), "rows_with_suggestions": len(suggested_rows),
                        "rows_with_fills_or_suggestions": len(changed_rows),
                        "affected_rows_percent": _percent(len(changed_rows), len(rows))}}
