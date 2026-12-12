"""Routes every message from the owner: stop and resume, answers to requests, mandate updates."""
import logging
import re

from pydantic import ValidationError

from vekalet import store
from vekalet.channels import OwnerInbound
from vekalet.decide import QuoteRequest, decide_quote
from vekalet.ledger import append
from vekalet.report import build_report
from vekalet.mandate import Mandate, MandateChange, apply_change, fold, readback
from vekalet.roles import propose_change
from vekalet.stt import transcribe
from vekalet.tools import Deps

log = logging.getLogger(__name__)

YES = {"evet", "olur", "tamam", "tamamdir", "ok", "okey", "onay", "onayla", "onayliyorum",
       "peki", "aynen", "uygun"}
NO = {"hayir", "yok", "olmaz", "istemem", "reddet"}
NOT_UNDERSTOOD = "Anlayamadım, yazar mısın?"
FRESH_MIN = 10  # an approval older than this is stale: the customer has left


def _word(text: str) -> str:
    return fold(text).strip(" .!?,")


def _answer(text: str) -> str | None:
    """'yes' or 'no' for a short message made only of yes words or only of no words."""
    toks = re.findall(r"\w+", fold(text))
    if not toks or len(toks) > 3:
        return None
    if all(t in YES for t in toks):
        return "yes"
    if all(t in NO for t in toks):
        return "no"
    return None


def _said(changes: list[MandateChange]) -> str:
    return readback(changes, "").removeprefix("Anladığım:").strip()


def _checked(m: Mandate, changes: list[MandateChange]) -> Mandate | None:
    """The mandate after the changes, or None when they name a missing item or leave a hole."""
    try:
        new = apply_change(m, changes)
        return Mandate(**new.model_dump())  # apply_change assigns without validating
    except (ValueError, ValidationError):
        return None


async def _resolve(deps: Deps, conn, r: store.OwnerRequest, status: str,
                   answer: str | None) -> bool:
    if not await store.resolve_request(conn, r.id, status, answer):
        return False  # a late or second reply: already resolved, nothing happens twice
    await append(conn, deps.venue_id, "owner_reply",
                 {"request_id": str(r.id), "kind": r.kind, "status": status, "answer": answer})
    return True


async def _ask_readback(deps: Deps, conn, changes: list[MandateChange], text: str) -> None:
    """Ask the owner to confirm changes; an older unanswered read-back is closed first, so his
    next yes can only apply what he was just shown."""
    while old := await store.pending_request(conn, deps.venue_id, "readback"):
        await _resolve(deps, conn, old, "denied", None)
    await store.create_request(conn, deps.venue_id, "readback",
                               {"changes": [c.model_dump(mode="json") for c in changes]})
    await deps.owner_channel.send(text)


async def send_report(deps: Deps, conn) -> None:
    m = await store.current_mandate(conn, deps.venue_id)
    text, changes = build_report(await store.ledger_rows(conn), deps.clock().date(), m)
    if changes:  # the owner's "evet" goes through the read-back path and grows the mandate
        await _ask_readback(deps, conn, changes, text)
    else:
        await deps.owner_channel.send(text)


def _discount_text(r: store.OwnerRequest) -> str:
    items = ", ".join(f"{i['qty']} {i['name']}" for i in r.payload["request"]["items"])
    return f"{items} için yüzde {r.payload['pct']} indirim"


async def handle_owner(deps: Deps, msg: OwnerInbound) -> None:
    text = msg.text
    if msg.audio_ref:
        try:
            audio, mime = await deps.owner_channel.fetch_audio(msg.audio_ref)
            text = await transcribe(audio, mime)
        except Exception:
            log.exception("voice note could not be read")
            text = ""
    if not text or not text.strip():
        await deps.owner_channel.send(NOT_UNDERSTOOD)
        return
    word, ans = _word(text), _answer(text)
    async with deps.pool.connection() as conn:
        if word == "dur":
            await store.set_kill(conn, True)
            await deps.owner_channel.send("Durdum. Devam etmek için 'devam' yaz.")
            return
        if word == "devam":
            await store.set_kill(conn, False)
            await deps.owner_channel.send("Devam ediyorum, sipariş alıyorum.")
            return
        if word == "rapor":
            await send_report(deps, conn)
            return
        m = await store.current_mandate(conn, deps.venue_id)

        approvals = await store.fresh_approvals(conn, deps.venue_id, FRESH_MIN)
        discounts = [r for r in approvals if r.payload.get("type") == "discount"]
        questions = [r for r in approvals if r.payload.get("type") == "question"]
        if ans and discounts:  # a bare yes or no answers the discount, never a question
            r = discounts[0]
            if await _resolve(deps, conn, r, "approved" if ans == "yes" else "denied", text):
                verdict = "olur" if ans == "yes" else "olmaz"
                await deps.owner_channel.send(
                    f"Tamam, {_discount_text(r)} için '{verdict}' dedim, müşteriye ilettim.")
            return
        if questions:
            # the shop speaks for itself here: the owner's own words go to the customer ungated
            r = questions[0]
            if await _resolve(deps, conn, r, "approved", text):
                await deps.owner_channel.send(
                    f"Müşteriye ilettim. Soru: {r.payload['question']} Cevabın: {text}")
            return
        if discounts:
            r = discounts[0]
            p = await propose_change(deps.llm, deps.venue_id, text, m)
            temp = _checked(m, p.changes) if p.understood and p.changes else None
            if temp is None:
                await deps.owner_channel.send(
                    f"Anlayamadım. {_discount_text(r)} için evet ya da hayır yazar mısın?")
                return
            d = decide_quote(temp, QuoteRequest(**r.payload["request"]), deps.clock())
            await _resolve(deps, conn, r, "approved" if d.verdict == "ok" else "denied", text)
            await _ask_readback(deps, conn, p.changes,
                                readback(p.changes, "Bunu kalıcı madde yapayım mı?"))
            return

        r = await store.pending_request(conn, deps.venue_id, "readback")
        if r and ans:
            changes = [MandateChange(**c) for c in r.payload["changes"]]
            if ans == "no":
                await _resolve(deps, conn, r, "denied", text)
                await deps.owner_channel.send(f"Tamam, değiştirmedim: {_said(changes)}")
                return
            new = _checked(m, changes)
            if new is None:  # the mandate moved since the read-back and the change no longer fits
                await _resolve(deps, conn, r, "denied", text)
                await deps.owner_channel.send(NOT_UNDERSTOOD)
                return
            if await _resolve(deps, conn, r, "approved", text):
                await store.save_mandate(conn, deps.venue_id, new)
                await deps.owner_channel.send(
                    f"Tamam, vekâlet güncellendi (sürüm {new.version}): {_said(changes)}")
            return
        if ans:
            await deps.owner_channel.send("Bekleyen bir soru yok.")
            return

        p = await propose_change(deps.llm, deps.venue_id, text, m)
        if not (p.understood and p.changes) or _checked(m, p.changes) is None:
            # an unclear message leaves an open read-back as it is
            tail = f" Bekleyen soru: {_said([MandateChange(**c) for c in r.payload['changes']])}" \
                   " Evet mi hayır mı?" if r else ""
            await deps.owner_channel.send(NOT_UNDERSTOOD + tail)
            return
        await _ask_readback(deps, conn, p.changes, readback(p.changes, "Onaylıyor musun?"))
