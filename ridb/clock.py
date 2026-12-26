"""One clock for everything the web app shows: Indochina Time, UTC+7.

The containers run in UTC and a browser can be in any zone, so nothing may rely on the local
zone of either. The servers stamp with `stamp()`; the pages format with the same fixed offset
(window.RIDB.stamp in ridb/shell.py, which takes TZ_HOURS from here).
"""
import datetime

TZ_HOURS = 7
TZ_NAME = "UTC+7"
_TZ = datetime.timezone(datetime.timedelta(hours=TZ_HOURS))


def stamp(t=None):
    """'YYYY-MM-DD HH:MM:SS' in UTC+7 for epoch seconds `t` (default: now)."""
    d = datetime.datetime.now(_TZ) if t is None else datetime.datetime.fromtimestamp(t, _TZ)
    return d.strftime("%Y-%m-%d %H:%M:%S")


def today():
    """Today's date in UTC+7 (the default for a missing start or claim date)."""
    return datetime.datetime.now(_TZ).date()


def day_of(iso_utc):
    """The UTC+7 date of a stored 'YYYY-MM-DDTHH:MM:SSZ' stamp (the files in results/ use UTC)."""
    try:
        d = datetime.datetime.strptime(iso_utc, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
        return d.astimezone(_TZ).strftime("%Y-%m-%d")
    except (TypeError, ValueError):
        return (iso_utc or "?")[:10]
