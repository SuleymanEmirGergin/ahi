"""Routes every message from the owner: stop and resume, answers to requests, mandate updates."""
import logging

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

YES = {"evet", "olur", "tamam", "ok", "onay", "onayliyorum", "evet olur"}
NO = {"hayir", "yok", "olmaz", "hayir olmaz"}
NOT_UNDERSTOOD = "Anlayamadım, yazar mısın?"


def _word(text: str) -> str:
    return fold(text).strip(" .!?,")


def _checked(m: Mandate, changes: list[MandateChange]) -> Mandate | None:
    """The mandate after the changes, or None when they name a missing item or leave a hole."""
    try:
        new = apply_change(m, changes)
        return Mandate(**new.model_dump())  # apply_change assigns without validating
    except (ValueError, ValidationError):
        return None


async def _resolve(deps: Deps, conn, r: store.OwnerRequest, status: str, answer: str) -> bool:
    if not await store.resolve_request(conn, r.id, status, answer):
        return False  # a late or second reply: already resolved, nothing happens twice
    await append(conn, deps.venue_id, "owner_reply",
                 {"request_id": str(r.id), "kind": r.kind, "status": status, "answer": answer})
    return True


async def _ask_readback(deps: Deps, conn, changes: list[MandateChange], ask: str) -> None:
    await store.create_request(conn, deps.venue_id, "readback",
                               {"changes": [c.model_dump(mode="json") for c in changes]})
    await deps.owner_channel.send(readback(changes, ask))


async def send_report(deps: Deps, conn) -> None:
    text, changes = build_report(await store.ledger_rows(conn), deps.clock().date())
    await deps.owner_channel.send(text)
    if changes:  # the owner's "evet" goes through the read-back path and grows the mandate
        await store.create_request(conn, deps.venue_id, "readback",
                                   {"changes": [c.model_dump(mode="json") for c in changes]})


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
    word = _word(text)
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

        r = await store.pending_request(conn, deps.venue_id, "approval")
        if r and r.payload.get("type") == "question":
            # the shop speaks for itself here: the owner's own words go to the customer ungated
            await _resolve(deps, conn, r, "approved", text)
            await deps.owner_channel.send("Tamam, müşteriye ilettim.")
            return
        if r:
            if word in YES:
                await _resolve(deps, conn, r, "approved", text)
                await deps.owner_channel.send("Tamam, müşteriye ilettim.")
                return
            if word in NO:
                await _resolve(deps, conn, r, "denied", text)
                await deps.owner_channel.send("Tamam, olmaz dedim.")
                return
            p = await propose_change(deps.llm, deps.venue_id, text, m)
            temp = _checked(m, p.changes) if p.understood and p.changes else None
            if temp is None:
                await deps.owner_channel.send("Anlayamadım, evet ya da hayır yazar mısın?")
                return
            d = decide_quote(temp, QuoteRequest(**r.payload["request"]), deps.clock())
            await _resolve(deps, conn, r, "approved" if d.verdict == "ok" else "denied", text)
            await _ask_readback(deps, conn, p.changes, "Bunu kalıcı madde yapayım mı?")
            return

        r = await store.pending_request(conn, deps.venue_id, "readback")
        if r and (word in YES or word in NO):
            if word in NO:
                await _resolve(deps, conn, r, "denied", text)
                await deps.owner_channel.send("Tamam, değiştirmedim.")
                return
            changes = [MandateChange(**c) for c in r.payload["changes"]]
            new = _checked(m, changes)
            if new is None:  # the mandate moved since the read-back and the change no longer fits
                await _resolve(deps, conn, r, "denied", text)
                await deps.owner_channel.send(NOT_UNDERSTOOD)
                return
            await _resolve(deps, conn, r, "approved", text)
            await store.save_mandate(conn, deps.venue_id, new)
            await deps.owner_channel.send(f"Tamam, vekâlet güncellendi (sürüm {new.version}).")
            return
        if r:  # a new instruction replaces a read-back the owner did not answer
            await _resolve(deps, conn, r, "denied", text)
        if word in YES or word in NO:
            await deps.owner_channel.send("Bekleyen bir soru yok.")
            return

        p = await propose_change(deps.llm, deps.venue_id, text, m)
        if not (p.understood and p.changes) or _checked(m, p.changes) is None:
            await deps.owner_channel.send(NOT_UNDERSTOOD)
            return
        await _ask_readback(deps, conn, p.changes, "Onaylıyor musun?")
