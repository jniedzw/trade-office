"""The web pages for sharing records with an accountant (Pro Plus). accountant.py has the rules.

/accountant is the tradesperson's own page: pick a period, share it, turn a link off.
/a/{code} is what the accountant opens. There's no login, so every request checks the link's
signature, its expiry, and that the tradesperson hasn't turned it off.
"""

import re
import tempfile

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response, StreamingResponse

import accountant
import database
import firms
import settings
from diary import to_uk, uk_now
from expenses import NOT_HMRC, NOT_HMRC_FIRM
from export import XLSX, make_accountant_export, receipt_file, write_zip
from plans import plan_includes
from quotes import link_is_valid, money, uk_date
from web import logged_in_client, logged_out, page

router = APIRouter()

CHUNK = 64 * 1024


def today():
    return uk_now(database.now_utc()).date()


def private(response):
    """Tell browsers not to keep a page or file, or pass its address on to other sites."""
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


def file_name(records):
    """Return a download's name, like "Daves-Plumbing-2026-10-06-to-2027-01-05"."""
    # Plain letters only, because a header can't hold every character a business name can.
    business = re.sub(r"[^A-Za-z0-9]+", "-", records["business_name"].replace("'", "").replace("’", "")).strip("-")
    period = records["period"]
    return f"{business or 'Records'}-{period.start}-to-{period.last_day}"


def record_parts(client, period, folder=""):
    """Yield the files in a client's zip as (name, bytes): the spreadsheet, then each receipt photo."""
    records = accountant.records_for(client, period)
    yield f"{folder}{file_name(records)}.xlsx", make_accountant_export(records)
    for expense in records["expenses"]:
        if expense.id in records["photo_ids"]:
            data = database.receipt_photo_for(client.id, expense.id)
            # A photo deleted a moment ago comes back as None, so it's left out.
            if data:
                yield folder + receipt_file(expense), data


def spreadsheet_file(name, data):
    """Return a spreadsheet as a download."""
    return private(Response(data, media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="{name}.xlsx"'}))


def zip_file(name, parts):
    """Return a zip of (name, bytes) pairs as a download."""
    # Built on disk and sent in pieces: a year of receipt photos could be more than the server's memory.
    file = tempfile.TemporaryFile()
    try:
        write_zip(file, parts)
        size = file.tell()
        file.seek(0)
    except Exception:
        file.close()
        raise

    def pieces():
        # Closing a TemporaryFile deletes it, even if the download is stopped halfway.
        with file:
            while piece := file.read(CHUNK):
                yield piece

    return private(StreamingResponse(pieces(), media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{name}.zip"', "Content-Length": str(size),
    }))


def records_file(client, period, kind):
    """Return the download: the spreadsheet on its own ("xlsx"), or with the receipt photos ("zip")."""
    records = accountant.records_for(client, period)
    if kind == "xlsx":
        return spreadsheet_file(file_name(records), make_accountant_export(records))
    return zip_file(file_name(records), record_parts(client, period))


def plus_client(request):
    """Return (client, None) for a logged-in Pro Plus client, or (None, where to send them instead)."""
    client = logged_in_client(request)
    if client is None:
        return None, logged_out(request)
    if not plan_includes(client.plan, "plus"):
        return None, RedirectResponse("/money", status_code=303)
    return client, None


@router.get("/accountant", response_class=HTMLResponse)
def accountant_screen(request: Request, period: str = ""):
    """Pick a tax quarter or year, see its totals, and share it."""
    client, elsewhere = plus_client(request)
    if client is None:
        return elsewhere
    day = today()
    chosen = accountant.find_period(period, day)
    records = accountant.records_for(client, chosen)
    shares = []
    # No secret means no links can be made (or opened), the same as quotes and exports.
    if settings.QUOTE_LINK_SECRET:
        for share in database.accountant_shares(client.id, database.now_utc()):
            shares.append({
                "id": share.id, "period": accountant.make_period(share.start, share.end), "link": accountant.share_link(share),
                "until": uk_date(to_uk(share.expires_at)),
                "downloaded": uk_date(to_uk(share.downloaded_at)) if share.downloaded_at else "",
            })
    return private(page(
        request, "accountant.html", client=client, tab="money", chosen=chosen, so_far=chosen.end > day,
        quarters=accountant.quarters(day), years=accountant.years(day), figures=records["figures"],
        photos=len(records["photo_ids"]), missing=len(records["expenses"]) - len(records["photo_ids"]),
        anything=accountant.has_records(records), shares=shares, money=money, not_hmrc=NOT_HMRC,
        firm=firms.firm_of_trade(client.id),
    ))


@router.get("/accountant/records.{kind}")
def my_records(request: Request, kind: str, period: str = ""):
    """The same files the accountant gets, for the tradesperson to check or send themselves."""
    client, elsewhere = plus_client(request)
    if client is None:
        return elsewhere
    if kind not in ("xlsx", "zip"):
        return Response(status_code=404)
    return records_file(client, accountant.find_period(period, today()), kind)


@router.post("/accountant/share")
def make_link(request: Request, period: str = Form("")):
    """The Share button: make a private link for this period, or show the one already made."""
    client, elsewhere = plus_client(request)
    if client is None:
        return elsewhere
    chosen = accountant.find_period(period, today())
    did = "accountant_failed"
    if settings.QUOTE_LINK_SECRET and accountant.has_records(accountant.records_for(client, chosen)):
        accountant.share_for(client.id, chosen)
        did = "accountant_link"
    return RedirectResponse(f"/accountant?period={chosen.key}&did={did}#links", status_code=303)


@router.post("/accountant/disconnect")
def disconnect(request: Request):
    """Stop their accountant seeing their records."""
    client, elsewhere = plus_client(request)
    if client is None:
        return elsewhere
    firms.disconnect_trade(client.id)
    return RedirectResponse("/accountant?did=accountant_gone", status_code=303)


@router.post("/accountant/{share_id}/off")
def turn_link_off(request: Request, share_id: int, period: str = Form("")):
    """Turn a link off straight away. Only the client's own."""
    client, elsewhere = plus_client(request)
    if client is None:
        return elsewhere
    gone = database.remove_accountant_share(client.id, share_id)
    key = accountant.find_period(period, today()).key
    return RedirectResponse(f"/accountant?period={key}&did={'accountant_off' if gone else 'nothing'}", status_code=303)


def open_share(code, expires, sig):
    """Return (share, client) if this link works right now, or None."""
    if not link_is_valid("accountant", code, expires, sig, database.now_utc()):
        return None
    share = database.get_accountant_share(code)
    client = database.get_client(share.client_id) if share else None
    # It stops if they pause, leave, or move off Pro Plus, like the rest of the receipts feature.
    if client is None or not client.active or not plan_includes(client.plan, "plus"):
        return None
    return share, client


def link_stopped(request):
    """What the accountant sees when a link is old, turned off or wrong."""
    return private(page(
        request, "message.html", status_code=404, heading="This link has stopped working",
        text="Links to someone's records only last 30 days, and they can turn them off sooner. Ask them for a new one.",
    ))


@router.get("/a/{code}", response_class=HTMLResponse)
def accountant_view(request: Request, code: str, expires: int = 0, sig: str = ""):
    """What the accountant opens: the totals, and the files to download."""
    found = open_share(code, expires, sig)
    if found is None:
        return link_stopped(request)
    share, client = found
    period = accountant.make_period(share.start, share.end)
    records = accountant.records_for(client, period)
    return private(page(
        request, "accountant_view.html", business_name=client.business_name, period=period, so_far=period.end > today(),
        figures=records["figures"], photos=len(records["photo_ids"]),
        missing=len(records["expenses"]) - len(records["photo_ids"]), until=uk_date(to_uk(share.expires_at)),
        files=f"/a/{share.code}/records", signed=f"expires={expires}&sig={sig}", money=money, not_hmrc=NOT_HMRC_FIRM,
    ))


@router.get("/a/{code}/records.{kind}")
def accountant_file(request: Request, code: str, kind: str, expires: int = 0, sig: str = ""):
    """The accountant's downloads."""
    found = open_share(code, expires, sig)
    if found is None or kind not in ("xlsx", "zip"):
        return link_stopped(request)
    share, client = found
    response = records_file(client, accountant.make_period(share.start, share.end), kind)
    # Only a download counts, because WhatsApp opens the page by itself to make its preview.
    database.mark_share_downloaded(share.id)
    return response
