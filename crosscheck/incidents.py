"""Incident view: for a security incident, who must be told, how, and by when.

For each of our breach-notification obligations (for one customer or all), code
shows the recipient, method, what starts the clock, the time allowed and any
exceptions, and calculates a deadline ONLY when everything it needs is known:

  - a person has confirmed or corrected the obligation;
  - no amendment may replace it (or a person decided it still applies);
  - the document is not a draft;
  - the time is a number in hours, calendar days or weeks, counted as "within";
  - we know what starts the clock, and the person entered that time;
  - a valid timezone was given.

Otherwise it shows the contract's wording and names every missing input, for
example "business days: no holiday calendar has been given". Nothing is guessed.
Times are added as elapsed time (24 hours is 24 hours, even across a clock change).
"""
import datetime
import re
import zoneinfo

from . import db

# What starts the clock, recognised from the contract's own words.
TRIGGERS = {
    "aware": ("became aware of the incident", r"aware|knowledge|learn"),
    "discovered": ("discovered or detected it", r"discover|detect|identif"),
    "confirmed": ("confirmed it", r"confirm|verif|determin"),
}


def trigger_kind(trigger_text):
    """Which entered time applies to this clause, or None when the words fit no kind or several."""
    found = [kind for kind, (_, words) in TRIGGERS.items() if re.search(words, trigger_text or "", re.I)]
    return found[0] if len(found) == 1 else None


def parse_times(times, tz_name):
    """The times the person entered (local, in their timezone) as timezone-aware values.
    Raises ValueError for a bad timezone or time."""
    try:
        tz = zoneinfo.ZoneInfo(tz_name)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError, TypeError):
        raise ValueError(f"“{tz_name}” is not a timezone name such as Europe/London or America/New_York") from None
    out = {}
    for kind, value in (times or {}).items():
        if kind not in TRIGGERS:
            raise ValueError(f"unknown time: {kind}")
        if not value:
            continue
        try:
            local = datetime.datetime.fromisoformat(value)
        except ValueError:
            raise ValueError(f"“{value}” is not a date and time") from None
        if local.tzinfo is not None:
            raise ValueError("enter the local time without an offset; the timezone is given separately")
        out[kind] = local.replace(tzinfo=tz)
    return tz, out


def missing_inputs(ob, entered):
    """Everything that stops a deadline being calculated for this obligation."""
    missing = []
    if ob["review_status"] not in ("confirmed", "corrected"):
        missing.append("not reviewed by a person: confirm or correct the obligation first")
    if ob["standing"] == "possibly_superseded":
        missing.append("an amendment may replace this clause: decide that first")
    if ob["signed_status"] == "draft":
        missing.append("it comes from a draft document")
    t = ob["timing"] or {}
    if t.get("value") is None:
        missing.append(f"the contract gives no number of hours or days" +
                       (f" (it says “{t['wording']}”)" if t.get("wording") else ""))
    else:
        if t.get("operator") not in ("at_most", "exactly", None):
            missing.append("the time is not a “within” deadline")
        if t.get("calendar") == "business":
            missing.append("business days: no holiday calendar or working week has been given")
        elif t["unit"] == "days" and t.get("calendar") != "calendar":
            missing.append("the contract does not say calendar days or business days")
        elif t["unit"] in ("months", "years"):
            missing.append(f"{t['unit']}: no rule for the length of a {t['unit'][:-1]} has been set")
    trigger = t.get("trigger_text")
    if not trigger:
        missing.append("the contract does not say what starts the clock")
    else:
        kind = trigger_kind(trigger)
        if kind is None:
            missing.append(f"no matching time can be entered for “{trigger}”")
        elif kind not in entered:
            missing.append(f"no time was entered for when we {TRIGGERS[kind][0]} (the clock starts at “{trigger}”)")
    return missing


def deadline(ob, entered):
    t = ob["timing"]
    start = entered[trigger_kind(t["trigger_text"])]
    hours = {"hours": 1, "days": 24, "weeks": 24 * 7}[t["unit"]] * t["value"]
    utc = start.astimezone(datetime.timezone.utc) + datetime.timedelta(hours=hours)
    return start, utc


def incident(customer_id, times, tz_name):
    """The incident view. Returns {"timezone", "entries", "replaced"}; raises ValueError for bad input."""
    tz, entered = parse_times(times, tz_name)
    rows = db.search_obligations(customer_id or None, "breach_notification", None, "active")
    entries, replaced = [], []
    for ob in rows:
        if ob["responsible_party"] not in ("us", "both"):
            continue                                   # the customer's duty to tell us is not ours to meet
        main = next((e["quote"] for e in ob["evidence"] if e["role"] == "main"), "")
        entry = {"id": ob["id"], "customer": ob["customer"], "document_name": ob["document_name"], "quote": main,
                 "recipient": ob["details"].get("recipient"), "method": ob["details"].get("method"),
                 "timing": ob["timing"], "exceptions": ob["exceptions"], "conditions": ob["conditions"],
                 "review_status": ob["review_status"], "standing": ob["standing"]}
        if ob["standing"] == "superseded":
            replaced.append(entry)
            continue
        entry["missing"] = missing_inputs(ob, entered)
        if not entry["missing"]:
            start, utc = deadline(ob, entered)
            entry["clock_started"] = start.isoformat(timespec="minutes")
            entry["deadline"] = utc.astimezone(tz).isoformat(timespec="minutes")
            entry["deadline_utc"] = utc.isoformat(timespec="minutes")
        entries.append(entry)
    entries.sort(key=lambda e: (e.get("deadline_utc") is None, e.get("deadline_utc") or "", e["customer"] or ""))
    return {"timezone": tz_name, "entries": entries, "replaced": replaced}
