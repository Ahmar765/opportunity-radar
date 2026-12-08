"""Extract street addresses and postal codes printed on business pages and linked map queries."""

import re
from urllib.parse import parse_qs, urlsplit, unquote


US_STATES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA",
    "colorado": "CO", "connecticut": "CT", "delaware": "DE", "florida": "FL", "georgia": "GA",
    "hawaii": "HI", "idaho": "ID", "illinois": "IL", "indiana": "IN", "iowa": "IA",
    "kansas": "KS", "kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD",
    "massachusetts": "MA", "michigan": "MI", "minnesota": "MN", "mississippi": "MS", "missouri": "MO",
    "montana": "MT", "nebraska": "NE", "nevada": "NV", "new hampshire": "NH", "new jersey": "NJ",
    "new mexico": "NM", "new york": "NY", "north carolina": "NC", "north dakota": "ND", "ohio": "OH",
    "oklahoma": "OK", "oregon": "OR", "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC",
    "south dakota": "SD", "tennessee": "TN", "texas": "TX", "utah": "UT", "vermont": "VT",
    "virginia": "VA", "washington": "WA", "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
    "district of columbia": "DC",
}
US_STATE_CODES = set(US_STATES.values())
CA_PROVINCE_CODES = {"AB", "BC", "MB", "NB", "NL", "NS", "NT", "NU", "ON", "PE", "QC", "SK", "YT"}
_FULL_STATES_ALT = "|".join(sorted((re.escape(name) for name in US_STATES), key=len, reverse=True))
_ALL_CODES_ALT = "|".join(sorted(US_STATE_CODES | CA_PROVINCE_CODES))

STREET = re.compile(
    r"\b\d{1,6}(?:-\d{1,6})?\s+(?:(?:[A-Za-z0-9.'’#-]+)\s+){0,7}"
    r"(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Drive|Dr|Lane|Ln|Court|Ct|"
    r"Way|Highway|Hwy|Parkway|Pkwy|Place|Pl|Terrace|Ter|Circle|Cir|Trail|Trl|Broadway|"
    r"Plaza|Plz|Square|Sq|Pike|Loop|Crossing|Xing)\b\.?",
    re.I)
POSTAL = re.compile(r"\b(?:[A-Z]{2}\s+\d{5}(?:-\d{4})?|[A-Z]\d[A-Z]\s?\d[A-Z]\d)\b", re.I)
POSTAL_FLEX = re.compile(
    rf"\b(?:(?P<us_code>{_ALL_CODES_ALT})|(?P<us_name>{_FULL_STATES_ALT}))\s*,?\s+"
    rf"(?P<zip>\d{{5}}(?:-\d{{4}})?|[A-Z]\d[A-Z]\s?\d[A-Z]\d)\b",
    re.I,
)
STANDALONE_POSTAL = re.compile(
    rf"\b(?:(?P<us_code>{_ALL_CODES_ALT})|(?P<us_name>{_FULL_STATES_ALT}))\s*,?\s+"
    rf"(?P<zip>\d{{5}}(?:-\d{{4}})?|[A-Z]\d[A-Z]\s?\d[A-Z]\d)\b",
    re.I,
)
SUITE = re.compile(r"^\s*,?\s*(?:(?:Suite|Ste|Unit|Floor|Fl|#)\s*[A-Za-z0-9-]+)\b", re.I)
_NOISE = re.compile(r"[|!?]|\b(?:phone|email|hours|copyright)\b", re.I)


def is_us_state(value: str) -> bool:
    clean = re.sub(r"[^a-z]+", " ", (value or "").casefold()).strip()
    if not clean:
        return False
    if clean.upper() in US_STATE_CODES or clean in US_STATES:
        return True
    # Handle forms like "New York (NY)".
    return any(part.upper() in US_STATE_CODES or part in US_STATES for part in clean.split())


def _sources(text, links):
    sources = [text or ""]
    for link in links or ():
        parsed = urlsplit(link["url"])
        host = (parsed.hostname or "").lower()
        if not (host == "maps.apple.com" or host == "maps.google.com"
                or host.endswith(".google.com") or host == "google.com"):
            continue
        query = parse_qs(parsed.query)
        for key in ("q", "query", "destination", "daddr", "address"):
            sources.extend(query.get(key, []))
        if "/maps/place/" in parsed.path:
            sources.append(unquote(parsed.path.split("/maps/place/", 1)[1].split("/", 1)[0]).replace("+", " "))
    return sources


def _clean_source(source: str) -> str:
    source = re.sub(r"[\t\r\n\u00a0]+", " ", source)
    source = re.sub(r"\b\d{1,2}(?::\d{2})?\s*(?:a\.?m\.?|p\.?m\.?)\b", " ", source, flags=re.I)
    # Remove complete phone numbers before looking for street-number ranges.
    # Otherwise a phone suffix such as 800-5207 can become the house number.
    source = re.sub(r"(?<!\d)(?:\+?1[\s().-]*)?\(?\d{3}\)?[\s().-]*\d{3}[\s().-]*\d{4}(?!\d)", " ", source)
    return re.sub(r" +", " ", source)


def addresses(text, links=(), city=""):
    found = {}
    for raw in _sources(text, links):
        source = _clean_source(raw)
        for match in STREET.finditer(source):
            street = match.group().strip().rstrip(".")
            tail = source[match.end():match.end() + 100]
            postal = POSTAL.search(tail)
            # Use the locality only when it ends in a recognizable postal address.
            if postal and not _NOISE.search(tail[:postal.end()]):
                locality = tail[:postal.end()]
                if city and city.casefold() not in locality.casefold():
                    continue
                value = street + locality
            else:
                suite = SUITE.match(tail)
                value = street + (suite.group() if suite else "")
            key = re.sub(r"[^a-z0-9]", "", value.casefold())
            if len(value) > len(found.get(key, "")):
                found[key] = value.strip(" ,")
    return list(found.values())


def address_records(text, links=(), city="", state=""):
    """Extract structured address components (street, city, state, zipcode) from text and map links."""
    records = {}
    for raw in _sources(text, links):
        source = _clean_source(raw)
        for match in STREET.finditer(source):
            street = match.group().strip().rstrip(".")
            tail = source[match.end():match.end() + 120]
            postal = POSTAL_FLEX.search(tail)
            if not (postal and not _NOISE.search(tail[:postal.end()])):
                postal = None
            suite = SUITE.match(tail)
            street_with_suite = (street + (suite.group() if suite else "")).strip(" ,")
            if postal:
                locality = tail[:postal.end()]
                matched_city = bool(city and city.casefold() in locality.casefold())
                if city and not matched_city:
                    continue
                between = tail[suite.end() if suite else 0:postal.start()].strip(" ,")
                found_state = (postal.group("us_code") or postal.group("us_name") or "").strip()
                found_zip = postal.group("zip").strip().upper()
                full = (street + locality).strip(" ,")
                record = {
                    "address": full,
                    "street": street_with_suite,
                    "city": between,
                    "state": found_state,
                    "zipcode": found_zip,
                    "matched_city": matched_city,
                }
            else:
                record = {
                    "address": street_with_suite,
                    "street": street_with_suite,
                    "city": "",
                    "state": "",
                    "zipcode": "",
                    "matched_city": False,
                }
            key = re.sub(r"[^a-z0-9]", "", record["address"].casefold())
            existing = records.get(key)
            if existing is None or (record["zipcode"] and not existing["zipcode"]) or len(record["address"]) > len(existing["address"]):
                records[key] = record
    return list(records.values())


def postal_codes(text, links=(), city="", state=""):
    """Extract ZIP/postal codes tied to state/city or map/address context."""
    from_records = [rec["zipcode"] for rec in address_records(text, links, city, state) if rec["zipcode"]]
    if from_records:
        return list(dict.fromkeys(from_records))
    city_lower = (city or "").strip().casefold()
    state_lower = (state or "").strip().casefold()
    state_code = US_STATES.get(state_lower, state_lower.upper() if state_lower.upper() in (US_STATE_CODES | CA_PROVINCE_CODES) else "")
    city_matched = []
    all_found = []
    for raw in _sources(text, links):
        source = _clean_source(raw)
        for match in STANDALONE_POSTAL.finditer(source):
            code = match.group("us_code")
            name = match.group("us_name")
            if code and code != code.upper():
                continue
            found_state = (code or name or "").strip()
            found_code = US_STATES.get(found_state.casefold(), found_state.upper())
            if state_code and found_code != state_code:
                continue
            zipcode = match.group("zip").strip().upper()
            # US 5-digit ZIP should pair with US state; Canadian postal with CA province.
            if zipcode[0].isalpha() and found_code not in CA_PROVINCE_CODES:
                continue
            if not zipcode[0].isalpha() and found_code not in US_STATE_CODES:
                continue
            context = source[max(0, match.start() - 80):match.start()]
            if _NOISE.search(context[-30:]):
                continue
            if city_lower and city_lower in context.casefold():
                city_matched.append(zipcode)
            all_found.append(zipcode)
    if city_lower:
        return list(dict.fromkeys(city_matched))
    return list(dict.fromkeys(all_found))
