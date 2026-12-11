"""Model roles. The model only proposes; the owner's yes and the deterministic code decide."""
import json
from uuid import UUID

from pydantic import BaseModel

from gishem.llm import LLM, Abstain, BudgetExceeded
from vekalet.mandate import Mandate, MandateChange

PROPOSE = """You turn a Turkish restaurant owner's message into changes to the shop's mandate.
The mandate is the JSON below: menu items with price and stock (var, az, bitti), discount rules
(min_qty, max_pct), hours, promises the shop may make, remedies it may offer, health claims.
Rules:
- Only change what the owner actually said. Never invent items, prices or numbers.
- Use the exact item names from the mandate. A new dish is add_item with its price.
- "bitti" means stock bitti, "azaldı" means az, "geldi"/"var" means var.
- "10 porsiyon üstüne yüzde 10" is add_discount min_qty=10 max_pct=10.
- If the message is not a change to the mandate, or you are unsure, set understood=false and
  return no changes.
Mandate:
"""


class ProposedChanges(BaseModel):
    changes: list[MandateChange]
    understood: bool


async def propose_change(llm: LLM, venue_id: UUID, text: str, m: Mandate) -> ProposedChanges:
    system = PROPOSE + json.dumps(m.model_dump(mode="json"), ensure_ascii=False)
    try:
        return await llm.parse("propose_change", "small", system, text, ProposedChanges, venue_id,
                               max_out=1024)
    except (Abstain, BudgetExceeded):
        return ProposedChanges(changes=[], understood=False)


ANSWER = """You answer a customer's question for a Turkish restaurant, in Turkish, in one or two
short sentences. Use only the facts in the mandate JSON below. Write numbers as digits.
If the mandate does not contain the answer, or the question asks for a promise, a price, a
health or allergy claim missing from the mandate's health list, or anything not written there,
set out_of_mandate=true and answer=null.
Never invent. Mandate:
"""


class ShopAnswer(BaseModel):
    answer: str | None
    out_of_mandate: bool


async def answer_question(llm: LLM, venue_id: UUID, question: str, m: Mandate) -> ShopAnswer:
    system = ANSWER + json.dumps(m.model_dump(mode="json"), ensure_ascii=False)
    try:
        return await llm.parse("answer_question", "small", system, question, ShopAnswer, venue_id,
                               max_out=512)
    except (Abstain, BudgetExceeded):
        return ShopAnswer(answer=None, out_of_mandate=True)
