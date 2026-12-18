"""Evidence-led company research brief builder.

The first Research Agent version synthesizes existing, timestamped Sellbird
observations and website audits only. It does not browse, invent facts, or
call hosted/paid AI providers. Every verified fact retains its source URL.
"""
from __future__ import annotations

import ipaddress
import json
import math
from datetime import datetime, timezone
from urllib.parse import urlsplit


MAX_EVIDENCE_AGE_DAYS = 180
MAX_FACTS = 40
MAX_FINDINGS = 20


def _stamp(value) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _fresh(value, now: datetime) -> bool:
    parsed = _stamp(value)
    if parsed is None:
        return False
    age = (now - parsed).total_seconds()
    return -300 <= age <= MAX_EVIDENCE_AGE_DAYS * 86400


def _valid_evidence_url(value) -> bool:
    try:
        parsed = urlsplit(str(value or "").strip())
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            return False
        host = parsed.hostname.encode("idna").decode("ascii").lower().rstrip(".")
        try:
            address = ipaddress.ip_address(host)
            if not address.is_global:
                return False
        except ValueError:
            if "." not in host or host in {"localhost"} or host.endswith(".local"):
                return False
        _ = parsed.port
        return True
    except (ValueError, UnicodeError):
        return False


def _text(value, limit: int = 1200) -> str:
    return " ".join(str("" if value is None else value).split())[:limit]


def _positive_confidence(value) -> float:
    try:
        number = float(value)
        return number if math.isfinite(number) and 0 <= number <= 1 else 0.0
    except (TypeError, ValueError):
        return 0.0


class ResearchAgent:
    """Build a conservative, source-linked company research brief."""

    @staticmethod
    def build_brief(company: dict, observations: list[dict], audit: dict | None,
                    contact_count: int = 0, now: datetime | None = None) -> dict:
        now = now or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        now = now.astimezone(timezone.utc)

        latest_by_fact: dict[str, dict] = {}
        for item in sorted(observations, key=lambda row: _stamp(row.get("observed_at")) or datetime.min.replace(tzinfo=timezone.utc), reverse=True):
            code = _text(item.get("fact_type"), 100).casefold()
            if code and code not in latest_by_fact:
                latest_by_fact[code] = item

        verified_facts, unverified = [], []
        for code, item in latest_by_fact.items():
            source_url = _text(item.get("source_url"), 1000)
            confidence = _positive_confidence(item.get("confidence"))
            value = _text(item.get("value_text"), 2000)
            if item.get("value_num") is not None:
                value = _text(item.get("value_num"), 2000) or value
            record = {
                "fact_type": _text(item.get("fact_type"), 100),
                "value": value,
                "confidence": confidence,
                "source": _text(item.get("source_name"), 120),
                "source_url": source_url,
                "observed_at": _text(item.get("observed_at"), 80),
            }
            if _fresh(item.get("observed_at"), now) and confidence >= 0.70 and _valid_evidence_url(source_url) and value:
                verified_facts.append(record)
            else:
                record["review_reason"] = (
                    "stale_or_missing_timestamp" if not _fresh(item.get("observed_at"), now)
                    else "missing_or_invalid_source_url" if not _valid_evidence_url(source_url)
                    else "confidence_below_0.70" if confidence < 0.70
                    else "empty_value"
                )
                unverified.append(record)

        audit_status = "missing"
        website_findings, hypotheses = [], []
        if audit:
            audit_status = "fresh" if _fresh(audit.get("created_at"), now) else "stale"
            if audit_status == "fresh":
                try:
                    raw_findings = audit.get("findings_json") or "[]"
                    parsed_findings = json.loads(raw_findings) if isinstance(raw_findings, str) else raw_findings
                    if not isinstance(parsed_findings, list):
                        parsed_findings = []
                except (TypeError, ValueError):
                    parsed_findings = []
                for finding in parsed_findings[:MAX_FINDINGS]:
                    if not isinstance(finding, dict):
                        continue
                    detail = _text(finding.get("detail"), 500)
                    evidence_url = _text(finding.get("page_url") or audit.get("website"), 1000)
                    entry = {
                        "code": _text(finding.get("code"), 100),
                        "severity": _text(finding.get("severity"), 24),
                        "detail": detail,
                        "evidence_url": evidence_url if _valid_evidence_url(evidence_url) else "",
                    }
                    website_findings.append(entry)
                    if detail and entry["severity"].lower() in {"warning", "error"}:
                        hypotheses.append({
                            "hypothesis": "Potential website improvement: " + detail,
                            "evidence_url": entry["evidence_url"],
                            "status": "requires_manual_confirmation",
                        })

        known_codes = {
            item["fact_type"].casefold() for item in verified_facts
            if item["fact_type"].casefold() in {
                "services", "service_list", "products", "product_list", "target_customer",
                "customer_segment", "technology", "tech_stack", "booking_provider",
                "booking_link", "contact_path", "decision_maker",
            }
        }
        unknowns = []
        for label, codes in (
            ("Services offered", {"services", "service_list", "products", "product_list"}),
            ("Target customers", {"target_customer", "customer_segment"}),
            ("Technology stack", {"technology", "tech_stack"}),
            ("Booking and contact workflow", {"booking_provider", "booking_link", "contact_path"}),
        ):
            if not known_codes.intersection(codes):
                unknowns.append(label + ": no current source-backed observation.")
        if contact_count <= 0:
            unknowns.append("Decision-maker contacts: no linked contact is recorded.")

        name = _text(company.get("name"), 200) or "Unknown company"
        industry = _text(company.get("industry"), 120)
        location = _text(company.get("location"), 160)
        description = f"{name} is listed"
        if industry:
            description += f" in {industry}"
        if location:
            description += f" at {location}"
        description += f". The brief contains {len(verified_facts)} current source-linked facts"
        description += f" and {len(website_findings)} current website audit findings."
        if unknowns:
            description += f" {len(unknowns)} research gaps remain."

        next_steps = []
        if not verified_facts:
            next_steps.append("Run or confirm source-backed Sellbird company research before making company-specific claims.")
        if audit_status == "missing":
            next_steps.append("Run the bounded public website audit.")
        elif audit_status == "stale":
            next_steps.append("Refresh the website audit before relying on prior findings.")
        if unknowns:
            next_steps.append("Resolve the listed research gaps with dated evidence.")
        if not next_steps:
            next_steps.append("Review the evidence and confirm opportunity hypotheses manually before outreach.")

        return {
            "agent": "ResearchAgent",
            "generated_at": now.isoformat(timespec="seconds"),
            "company": {
                "name": name,
                "domain": _text(company.get("domain"), 255),
                "website": _text(company.get("website"), 500),
                "industry": industry,
                "company_size": _text(company.get("company_size"), 80),
                "location": location,
            },
            "summary": description,
            "audit_status": audit_status,
            "verified_facts": sorted(verified_facts, key=lambda item: item["fact_type"].casefold())[:MAX_FACTS],
            "unverified_observations": sorted(unverified, key=lambda item: item["fact_type"].casefold())[:MAX_FACTS],
            "website_findings": website_findings,
            "opportunity_hypotheses": hypotheses,
            "unknowns": unknowns,
            "next_steps": next_steps,
            "evidence_policy": (
                f"Verified facts require confidence >= 0.70, a syntactically valid HTTP(S) source URL (localhost and non-public IP literals are rejected), "
                f"and an observation within {MAX_EVIDENCE_AGE_DAYS} days. Audit findings are "
                "signals, not proven business facts. This brief uses existing local evidence only; "
                "it does not browse or call an AI provider."
            ),
        }
