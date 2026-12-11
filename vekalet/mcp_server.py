"""MCP tools for the customer's assistant (Claude custom connector), thin wrappers over tools.py."""
from decimal import Decimal

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

from vekalet import tools
from vekalet.decide import OrderLine, QuoteRequest
from vekalet.settings import VSettings

INSTRUCTIONS = (
    "Bu araçlar bir lokantanın vekâletli sipariş kapısıdır. Fiyatı ve toplamı asla kendin "
    "söyleme, sadece quote aracının döndüğünü aktar. Müşteri açıkça 'evet' demeden place_order "
    "çağırma. Bir istek ustaya giderse wait_owner ile cevabı bekle. Menüde ve vekâlette olmayan "
    "bir şeyi soru olarak ask_shop ile sor, kendin cevap uydurma.")

mcp = FastMCP(
    "Vekaletname", instructions=INSTRUCTIONS, stateless_http=True,
    streamable_http_path=f"/mcp/{VSettings().mcp_path_token}",
    # the public tunnel or domain sends its own Host header; the path token is the secret
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))

_deps: tools.Deps | None = None


def configure(deps: tools.Deps) -> None:
    global _deps
    _deps = deps


def _d() -> tools.Deps:
    if _deps is None:
        raise RuntimeError("deps not configured")
    return _deps


@mcp.tool()
async def menu() -> dict:
    """Dükkânın menüsü, fiyatları, stok durumu, saatleri ve söylenebilecek sağlık bilgileri."""
    return await tools.menu(_d())


@mcp.tool()
async def quote(items: list[OrderLine], discount_pct: Decimal | None = None) -> dict:
    """Sipariş için teklif al. Toplamı dükkânın vekâleti hesaplar. verdict 'ok' ise quote_id
    ile toplamı müşteriye oku ve onay iste. 'needs_owner' ise request_id ile wait_owner çağır.
    'denied' ise sebebi müşteriye aktar."""
    return await tools.quote(_d(), QuoteRequest(items=items, discount_pct=discount_pct))


@mcp.tool()
async def place_order(quote_id: str, customer_confirmed: bool, note: str | None = None) -> dict:
    """Siparişi ver. Sadece müşteri teklifi gördükten sonra açıkça 'evet' dediyse
    customer_confirmed=true ile çağır. Aynı teklif için ikinci çağrı aynı siparişi döner."""
    return await tools.place_order(_d(), quote_id, customer_confirmed, note)


@mcp.tool()
async def order_status(order_id: str) -> dict:
    """Siparişin durumu: alindi, hazirlaniyor, yolda ya da teslim."""
    return await tools.order_status(_d(), order_id)


@mcp.tool()
async def ask_shop(question: str) -> dict:
    """Menüde olmayan bir soruyu dükkâna sor. Cevap vekâlette yoksa soru ustaya gider,
    request_id ile wait_owner çağır."""
    return await tools.ask_shop(_d(), question)


@mcp.tool()
async def wait_owner(request_id: str) -> dict:
    """Ustanın cevabını en fazla 45 saniye bekle. status 'pending' dönerse müşteriye ustanın
    henüz cevap vermediğini söyle, istersen tekrar çağır."""
    return await tools.wait_owner(_d(), request_id)
