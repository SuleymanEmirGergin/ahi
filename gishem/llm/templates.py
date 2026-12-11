import re

from gishem.contracts import Lang

# Every number reaches a template through a {{placeholder}}, never as a bare digit.
TEMPLATES: dict[str, dict[Lang, str]] = {
    "handoff_notice": {
        "tr": "Sorunuzu ekibimize ilettim. Bir çalışanımız buradan size yazacak.",
        "en": "I've passed your question to our team. A staff member will reply here.",
    },
    # F2 gives staff no way to write into a web chat, so the web notice promises no reply there
    "handoff_notice_web": {
        "tr": "Sorunuzu mekanın ekibine ilettim. Ekip bu pencereden yazamıyor, mekana kendi"
              " iletişim bilgilerinden ulaşabilirsiniz.",
        "en": "I've passed your question to the venue's team. They can't reply in this window,"
              " so please contact the venue directly.",
    },
    "budget_fallback": {
        # no handoff follows a budget fallback, so it promises no staff reply
        "tr": "Şu an sorunuzu yanıtlayamıyorum, kusura bakmayın.",
        "en": "Sorry, I can't answer that right now.",
    },
    "ask_date": {
        "tr": "Hangi tarih için bilet almak istersiniz?",
        "en": "Which date would you like tickets for?",
    },
    "ask_ticket": {
        "tr": "Hangi bilet türünü istersiniz? Seçenekler: {{options}}",
        "en": "Which ticket type would you like? Options: {{options}}",
    },
    "ask_session": {
        "tr": "O gün şu saatlerde seansımız var: {{sessions}}. Hangisi size uyar?",
        "en": "We have sessions at {{sessions}} that day. Which one suits you?",
    },
    "closed_day": {
        "tr": "O tarihte açık değiliz. Başka bir tarih söyler misiniz?",
        "en": "We are not open on that date. Could you give me another date?",
    },
    "offer": {
        "tr": "{{date}} tarihi, {{session}} seansı için {{items}}. Toplam tutar {{price}}."
              " Bilet sayfasının linkini göndereyim mi?",
        "en": "For {{date}}, session {{session}}: {{items}}. The total is {{price}}."
              " Shall I send you the ticket page link?",
    },
    "offer_no_session": {
        "tr": "{{date}} tarihi için {{items}}. Toplam tutar {{price}}."
              " Seansı bilet sayfasında seçebilirsiniz. Bilet sayfasının linkini göndereyim mi?",
        "en": "For {{date}}: {{items}}. The total is {{price}}."
              " You can pick the session on the ticket page. Shall I send you the ticket page link?",
    },
    "offer_ask_session": {
        "tr": "{{date}} tarihi için {{items}}. Toplam tutar {{price}}."
              " O gün şu saatlerde seansımız var: {{sessions}}. Hangisi size uyar?",
        "en": "For {{date}}: {{items}}. The total is {{price}}."
              " We have sessions at {{sessions}} that day. Which one suits you?",
    },
    "link_prefilled": {
        "tr": "Seçiminizi bilet sayfasına ekledim. Bilet alımınızı buradan tamamlayabilirsiniz:"
              " {{link}}",
        "en": "I've added your selection to the ticket page. You can complete your purchase here:"
              " {{link}}",
    },
    "link_summary": {
        "tr": "{{summary}} Ödemeyi mekanın sayfasında yapabilirsiniz: {{link}}",
        "en": "{{summary}} You can pay on the venue's page: {{link}}",
    },
    "generic_fallback": {
        "tr": "Bu konuda kesin bir bilgim yok. Ekibimize sorup size yazacağım.",
        "en": "I don't have a definite answer on that. I'll ask our team and get back to you.",
    },
    # sent only after a verified sale (orders.render_confirmation); the gate compares it exactly
    "confirmation": {
        "tr": "Ödemeniz {{venue}} tarafından onaylandı: {{when}} için {{items}}."
              " Biletiniz mekanın gönderdiği e-postada.",
        "en": "Your payment has been confirmed by {{venue}}: {{items}} for {{when}}."
              " Your ticket is in the email the venue sent you.",
    },
    # the reply to a restart word that reopens a closed consent (turn.run, before any model call)
    "restart": {
        "tr": "Tekrar merhaba. Size nasıl yardımcı olabilirim?",
        "en": "Welcome back. How can I help?",
    },
    # the reply to an image, voice note or location with no text (turn.run, no model call)
    "media_unsupported": {
        "tr": "Şimdilik yalnızca yazılı mesajları okuyabiliyorum."
              " Sorunuzu yazarak gönderir misiniz?",
        "en": "For now I can only read text messages. Could you type your question?",
    },
    # spec section 10: a WhatsApp conversation's first message (turn._send); the gate compares
    # it exactly. DUR/STOP and BAŞLA/START are the words roles.py reads without the model.
    "wa_notice": {
        "tr": "Merhaba, ben {{venue}} adına cevap veren yapay zeka destekli bir asistanım."
              " İsterseniz sizi mekanın ekibine aktarırım. Size bir daha yazmamızı istemezseniz"
              " DUR, yeniden başlamak için BAŞLA yazabilirsiniz. Aydınlatma metni: {{notice_url}}",
        "en": "Hi, I'm an AI assistant answering for {{venue}}. I can pass you to the venue's"
              " team if you like. Reply STOP if you don't want us to write again, and START to"
              " begin again. Privacy notice: {{notice_url}}",
    },
    "brief_fallback": {
        "tr": "Konuşma ekibe devredildi. Sebep: {{reason}}",
        "en": "This conversation was handed to the team. Reason: {{reason}}",
    },
}

PLACEHOLDER = re.compile(r"\{\{\s*([^{}]*?)\s*\}\}")


def get(name: str, lang: Lang) -> str:
    return TEMPLATES[name][lang]


def fill(text: str, values: dict[str, str]) -> str:
    """Substitute {{name}} placeholders; an unknown name raises KeyError."""
    return PLACEHOLDER.sub(lambda m: values[m.group(1)], text)
