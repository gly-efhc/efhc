from __future__ import annotations

from base64 import urlsafe_b64encode
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from app.core.config_core import get_settings
from app.core.logging_core import get_logger
from app.core.security_core import create_jwt_token
from app.crud import outcome_crud as crud
from app.lib.ton_tx_hash import tx_hash_identity
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)

SUPPORTED_OUTCOME_LANGS = (
    "en",
    "ru",
    "uk",
    "de",
    "fr",
    "es",
    "it",
    "tr",
    "pl",
    "da",
    "hi",
    "id",
    "sw",
    "pt",
    "ko",
    "ja",
    "vi",
    "ms",
    "th",
    "fil",
    "nl",
    "pt-BR",
)

_WITHDRAW_COMMENT_DEFAULTS: dict[str, dict[str, str]] = {
    "withdraw_success_comment": {
        "en": "Withdrawal confirmed. Your EFHC payout is on the way.",
        "ru": "Вывод подтверждён. Выплата EFHC уже в пути.",
        "uk": "Виведення підтверджено. Виплата EFHC вже в дорозі.",
        "de": (
            "Auszahlung bestätigt. Ihre EFHC-Auszahlung ist unterwegs."
        ),
        "fr": "Retrait confirmé. Votre versement EFHC est en cours.",
        "es": "Retiro confirmado. Su pago EFHC ya está en camino.",
        "it": "Prelievo confermato. Il tuo pagamento EFHC è in arrivo.",
        "tr": "Çekim onaylandı. EFHC ödemeniz yolda.",
        "pl": "Wypłata potwierdzona. Twoja wypłata EFHC jest w drodze.",
        "da": (
            "Udbetalingen er bekræftet. Din EFHC-udbetaling er på vej."
        ),
        "hi": "निकासी की पुष्टि हो गई। आपका EFHC भुगतान रास्ते में है।",
        "id": (
            "Penarikan dikonfirmasi. Pembayaran "
            "EFHC Anda sedang diproses."
        ),
        "sw": "Utoaji umethibitishwa. Malipo yako ya EFHC yako njiani.",
        "pt": (
            'Levantamento confirmado. O seu pagamento EFHC está a '
            'caminho.'
        ),
        "ko": "출금이 확인되었습니다. EFHC 지급이 진행 중입니다.",
        "ja": "出金が確認されました。EFHCの支払いを処理しています。",
        "vi": (
            
                'Yêu cầu rút tiền đã được xác nhận. Khoản thanh toán '
                'EFHC của bạn đang được chuyển.'
            
        ),
        "ms": (
            'Pengeluaran disahkan. Bayaran EFHC anda sedang dihantar.'
        ),
        "th": "ยืนยันการถอนเงินแล้ว กำลังส่งการจ่าย EFHC ให้คุณ",
        "fil": (
            'Nakumpirma ang pag-withdraw. Ipinapadala na ang iyong '
            'EFHC.'
        ),
        "nl": "Opname bevestigd. Je EFHC-uitbetaling is onderweg.",
        "pt-BR": (
            'Saque confirmado. Seu pagamento em EFHC está a caminho.'
        ),
    },
    "withdraw_reject_comment": {
        "en": "The withdrawal request was not approved.",
        "ru": "Заявка на вывод не одобрена.",
        "uk": "Заявку на виведення не схвалено.",
        "de": "Der Auszahlungsantrag wurde nicht genehmigt.",
        "fr": "La demande de retrait n’a pas été approuvée.",
        "es": "La solicitud de retiro no fue aprobada.",
        "it": "La richiesta di prelievo non è stata approvata.",
        "tr": "Çekim talebi onaylanmadı.",
        "pl": "Wniosek o wypłatę nie został zatwierdzony.",
        "da": "Anmodningen om udbetaling blev ikke godkendt.",
        "hi": "निकासी का अनुरोध स्वीकृत नहीं हुआ।",
        "id": "Permintaan penarikan tidak disetujui.",
        "sw": "Ombi la kutoa fedha halijaidhinishwa.",
        "pt": "O pedido de levantamento não foi aprovado.",
        "pt-BR": "A solicitação de saque não foi aprovada.",
        "ko": "출금 신청이 승인되지 않았습니다.",
        "ja": "出金申請は承認されませんでした。",
        "vi": "Yêu cầu rút tiền không được chấp thuận.",
        "ms": "Permohonan pengeluaran tidak diluluskan.",
        "th": "คำขอถอนเงินไม่ได้รับการอนุมัติ",
        "fil": "Hindi naaprubahan ang kahilingan sa pag-withdraw.",
        "nl": "De opnameaanvraag is niet goedgekeurd.",
    },
}

_WITHDRAW_PROMO_DEFAULTS: dict[str, dict[str, str]] = {
    "title": {
        "en": "Keep building your EFHC reserve",
        "ru": "Продолжайте наращивать свой резерв EFHC",
        "uk": "Продовжуйте нарощувати свій резерв EFHC",
        "de": "Bauen Sie Ihre EFHC-Reserve weiter auf",
        "fr": "Continuez à renforcer votre réserve EFHC",
        "es": "Siga fortaleciendo su reserva EFHC",
        "it": "Continua a rafforzare la tua riserva EFHC",
        "tr": "EFHC rezervinizi güçlendirmeye devam edin",
        "pl": "Dalej wzmacniaj swoją rezerwę EFHC",
        "da": "Fortsæt med at styrke din EFHC-reserve",
        "hi": "अपना EFHC रिज़र्व आगे बढ़ाते रहें",
        "id": "Terus bangun cadangan EFHC Anda",
        "sw": "Endelea kujenga akiba yako ya EFHC",
        "pt": "Continue a aumentar a sua reserva EFHC",
        "ko": "EFHC 준비금을 계속 늘리세요",
        "ja": "EFHCリザーブを引き続き増やしましょう",
        "vi": "Tiếp tục tích lũy dự trữ EFHC",
        "ms": "Terus bina rizab EFHC anda",
        "th": "สะสมเงินสำรอง EFHC ของคุณต่อไป",
        "fil": "Patuloy na palaguin ang iyong reserbang EFHC",
        "nl": "Blijf je EFHC-reserve opbouwen",
        "pt-BR": "Continue aumentando sua reserva de EFHC",
    },
    "body": {
        "en": (
            "Return to the profile and continue your clean-energy path."
        ),
        "ru": "Вернитесь в профиль и продолжайте путь чистой энергии.",
        "uk": (
            "Поверніться до профілю й продовжуйте шлях чистої енергії."
        ),
        "de": (
            "Kehren Sie zum Profil zurück und setzen Sie "
            "Ihren Weg sauberer Energie fort."
        ),
        "fr": (
            "Retournez au profil et poursuivez "
            "votre parcours d'énergie propre."
        ),
        "es": (
            "Vuelva al perfil y continúe su camino de energía limpia."
        ),
        "it": (
            "Torna al profilo e continua "
            "il tuo percorso di energia pulita."
        ),
        "tr": (
            "Profile dönün ve temiz enerji yolculuğunuza devam edin."
        ),
        "pl": (
            "Wróć do profilu i kontynuuj swoją drogę czystej energii."
        ),
        "da": (
            "Vend tilbage til profilen og fortsæt "
            "din vej med ren energi."
        ),
        "hi": ("प्रोफ़ाइल पर लौटें और अपनी स्वच्छ ऊर्जा यात्रा जारी रखें।"),
        "id": (
            "Kembali ke profil dan lanjutkan "
            "perjalanan energi bersih Anda."
        ),
        "sw": (
            "Rudi kwenye wasifu na uendelee "
            "na njia yako ya nishati safi."
        ),
        "pt": (
            "Regresse ao perfil e continue "
            "o seu percurso de energia limpa."
        ),
        "ko": "프로필로 돌아가 청정 에너지 여정을 계속하세요.",
        "ja": (
            'プロフィールに戻り、クリーンエネルギーの歩みを続けましょう。'
        ),
        "vi": "Quay lại hồ sơ và tiếp tục hành trình năng lượng sạch.",
        "ms": (
            'Kembali ke profil dan teruskan perjalanan tenaga bersih '
            'anda.'
        ),
        "th": "กลับไปที่โปรไฟล์และเดินหน้าบนเส้นทางพลังงานสะอาดต่อไป",
        "fil": (
            
                'Bumalik sa profile at ipagpatuloy ang iyong '
                'paglalakbay tungo sa malinis na enerhiya.'
            
        ),
        "nl": (
            
                'Ga terug naar je profiel en zet je reis naar schone '
                'energie voort.'
            
        ),
        "pt-BR": (
            'Volte ao perfil e continue sua jornada pela energia limpa.'
        ),
    },
    "cta_label": {
        "en": "Open profile",
        "ru": "Открыть профиль",
        "uk": "Відкрити профіль",
        "de": "Profil öffnen",
        "fr": "Ouvrir le profil",
        "es": "Abrir perfil",
        "it": "Apri profilo",
        "tr": "Profili aç",
        "pl": "Otwórz profil",
        "da": "Åbn profil",
        "hi": "प्रोफ़ाइल खोलें",
        "id": "Buka profil",
        "sw": "Fungua wasifu",
        "pt": "Abrir perfil",
        "ko": "프로필 열기",
        "ja": "プロフィールを開く",
        "vi": "Mở hồ sơ",
        "ms": "Buka profil",
        "th": "เปิดโปรไฟล์",
        "fil": "Buksan ang profile",
        "nl": "Profiel openen",
        "pt-BR": "Abrir perfil",
    },
}


@dataclass
class OutcomeCommentBlock:
    text: str
    template_key: str | None
    source: str
    locale: str
    manual_override_used: bool
    auto_translated: bool


@dataclass
class OutcomePromoBlock:
    enabled: bool
    key: str | None
    title: str | None
    body: str | None
    cta_label: str | None
    cta_url: str | None
    source: str | None


@dataclass
class WithdrawOutcomeBundle:
    request_id: int
    global_id: int
    tg_id: int | None
    outcome_kind: str
    locale: str
    comment: OutcomeCommentBlock
    promo: OutcomePromoBlock | None
    top_zone_enabled: bool
    metadata: dict[str, Any]


def _append_token(url: str, token: str) -> str:
    """Добавить handoff bearer во fragment, не в HTTP query."""

    parts = urlsplit(url)
    fragment = dict(parse_qsl(parts.fragment, keep_blank_values=True))
    fragment["token"] = token
    return urlunsplit(
        (
            parts.scheme,
            parts.netloc,
            parts.path,
            parts.query,
            urlencode(fragment),
        )
    )


def _derive_web_profile_public_url() -> str | None:
    settings = get_settings()
    explicit = str(
        getattr(settings, "WEB_PROFILE_PUBLIC_URL", "") or ""
    ).strip()
    if explicit:
        return explicit
    handoff = str(
        getattr(settings, "HUB_EFHC_BUY_URL", "") or ""
    ).strip()
    if not handoff:
        return None
    parts = urlsplit(handoff)
    if not parts.scheme or not parts.netloc:
        return None
    return urlunsplit(
        (
            parts.scheme,
            parts.netloc,
            "/web-profile",
            "",
            "",
        )
    )


def create_withdraw_outcome_web_profile_url(
    *,
    global_id: int,
) -> str | None:
    base = _derive_web_profile_public_url()
    if not base:
        return None
    ttl = int(
        getattr(get_settings(), "HUB_EFHC_HANDOFF_TTL_SEC", 300) or 300
    )
    token = create_jwt_token(
        "hub_efhc_handoff",
        expires_delta=timedelta(seconds=ttl),
        extra={
            "kind": "hub_efhc_handoff",
            "aud": "efhc_buy_site",
            "global_id": int(global_id),
        },
    )
    return _append_token(base, token)


_PAYOUT_TELEGRAM_COPY = {
    "en": (
        "Payout #{id} completed",
        "Amount",
        "Open app",
        "Transaction in TON",
    ),
    "ru": (
        "Выплата №{id} выполнена",
        "Сумма",
        "Открыть приложение",
        "Транзакция в TON",
    ),
    "uk": (
        "Виплату №{id} виконано",
        "Сума",
        "Відкрити застосунок",
        "Транзакція в TON",
    ),
    "de": (
        "Auszahlung Nr. {id} abgeschlossen",
        "Betrag",
        "App öffnen",
        "Transaktion in TON",
    ),
    "fr": (
        "Versement n° {id} effectué",
        "Montant",
        "Ouvrir l’application",
        "Transaction sur TON",
    ),
    "es": (
        "Pago n.º {id} completado",
        "Importe",
        "Abrir aplicación",
        "Transacción en TON",
    ),
    "it": (
        "Pagamento n. {id} completato",
        "Importo",
        "Apri l’app",
        "Transazione su TON",
    ),
    "tr": (
        "{id} numaralı ödeme tamamlandı",
        "Tutar",
        "Uygulamayı aç",
        "TON işlemi",
    ),
    "pl": (
        "Wypłata nr {id} zrealizowana",
        "Kwota",
        "Otwórz aplikację",
        "Transakcja w TON",
    ),
    "da": (
        "Udbetaling nr. {id} gennemført",
        "Beløb",
        "Åbn appen",
        "Transaktion i TON",
    ),
    "hi": ("भुगतान #{id} पूरा हुआ", "राशि", "ऐप खोलें", "TON में लेनदेन"),
    "id": (
        "Pembayaran #{id} selesai",
        "Jumlah",
        "Buka aplikasi",
        "Transaksi di TON",
    ),
    "sw": (
        "Malipo #{id} yamekamilika",
        "Kiasi",
        "Fungua programu",
        "Muamala kwenye TON",
    ),
    "pt": (
        "Pagamento n.º {id} concluído",
        "Montante",
        "Abrir aplicação",
        "Transação na TON",
    ),
    "ko": ("지급 #{id} 완료", "금액", "앱 열기", "TON 거래"),
    "ja": ("支払い #{id} 完了", "金額", "アプリを開く", "TONの取引"),
    "vi": (
        "Khoản thanh toán #{id} đã hoàn tất",
        "Số tiền",
        "Mở ứng dụng",
        "Giao dịch trên TON",
    ),
    "ms": (
        "Pembayaran #{id} selesai",
        "Jumlah",
        "Buka aplikasi",
        "Transaksi di TON",
    ),
    "th": (
        "การจ่ายเงิน #{id} สำเร็จ",
        "จำนวนเงิน",
        "เปิดแอป",
        "ธุรกรรมบน TON",
    ),
    "fil": (
        "Nakumpleto ang pagbabayad #{id}",
        "Halaga",
        "Buksan ang app",
        "Transaksyon sa TON",
    ),
    "nl": (
        "Uitbetaling #{id} voltooid",
        "Bedrag",
        "App openen",
        "Transactie in TON",
    ),
    "pt-BR": (
        "Pagamento nº {id} concluído",
        "Valor",
        "Abrir aplicativo",
        "Transação na TON",
    ),
}


def build_withdraw_outcome_telegram_message(
    *, bundle: WithdrawOutcomeBundle
) -> str:
    title, amount_label, _, _ = _PAYOUT_TELEGRAM_COPY[
        normalize_outcome_lang(bundle.locale)
    ]
    amount = Decimal(str(bundle.metadata["amount"]))
    return (
        '✅ '
        f"""{title.format(id=bundle.request_id)}"""
        '\n'
        f"""{amount_label}"""
        ': '
        f"""{amount:.8f}"""
        ' EFHC'
    )


def _withdraw_outcome_ton_url(bundle: WithdrawOutcomeBundle) -> str:
    # Both links open the operation in the explorer. A normalized
    # external
    # message identifier is not the receiving transaction hash.
    _, _, tx_hash = tx_hash_identity(
        str(bundle.metadata.get("tx_hash") or "")
    )
    if (
        tx_hash is None
        and bundle.metadata.get("confirmation_source")
        == "tonconnect_response"
    ):
        _, _, tx_hash = tx_hash_identity(
            str(bundle.metadata.get("external_message_hash") or "")
        )
    if tx_hash is None:
        raise ValueError("Missing exact payout explorer identity")
    viewer = "tonviewer.com"
    identifier = (
        urlsafe_b64encode(bytes.fromhex(tx_hash))
        .decode("ascii")
        .rstrip("=")
    )
    return f"https://{viewer}/transaction/{identifier}"


async def mark_withdraw_outcome_delivery(
    db: AsyncSession,
    *,
    request_id: int,
    channel: str,
    status: str,
) -> None:
    await crud.write_delivery_status(
        db,
        {
            "request_id": int(request_id),
            "status": str(status),
            "path": [str(channel)],
        },
    )


async def send_withdraw_outcome_telegram_notification(
    db: AsyncSession,
    *,
    bundle: WithdrawOutcomeBundle,
) -> bool:
    if (
        bundle.outcome_kind != "success"
        or bundle.metadata.get("status") != "PAID"
        or bundle.tg_id is None
    ):
        await mark_withdraw_outcome_delivery(
            db,
            request_id=int(bundle.request_id),
            channel="telegram_delivery",
            status="not_applicable",
        )
        return False
    try:
        from aiogram.types import (
            FSInputFile,
            InlineKeyboardButton,
            InlineKeyboardMarkup,
            WebAppInfo,
        )
        from app.bot.bot import get_bot
        from app.bot.daily_report import DAILY_REPORT_ANIMATION
        from app.bot.keyboards import _webapp_url

        _, _, app_label, tx_label = _PAYOUT_TELEGRAM_COPY[
            normalize_outcome_lang(bundle.locale)
        ]
        app_url = _webapp_url("/")
        parts = urlsplit(app_url)
        if (
            parts.scheme != "https"
            or not parts.hostname
            or parts.username
            or parts.password
        ):
            raise ValueError("Missing configured Mini App URL")
        markup = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=app_label, web_app=WebAppInfo(url=app_url)
                    )
                ],
                [
                    InlineKeyboardButton(
                        text=tx_label,
                        url=_withdraw_outcome_ton_url(bundle),
                    )
                ],
            ]
        )
        await get_bot().send_animation(
            chat_id=int(bundle.tg_id),
            animation=FSInputFile(DAILY_REPORT_ANIMATION),
            caption=build_withdraw_outcome_telegram_message(
                bundle=bundle
            ),
            reply_markup=markup,
            parse_mode=None,
        )
    except Exception as exc:
        logger.warning(
            "withdraw outcome telegram notify failed: "
            "req=%s global_id=%s recipient=<redacted> err=%s",
            bundle.request_id,
            bundle.global_id,
            exc,
        )
        await mark_withdraw_outcome_delivery(
            db,
            request_id=int(bundle.request_id),
            channel="telegram_delivery",
            status="failed",
        )
        return False
    await mark_withdraw_outcome_delivery(
        db,
        request_id=int(bundle.request_id),
        channel="telegram_delivery",
        status="sent",
    )
    return True


def normalize_outcome_lang(lang: str | None) -> str:
    lc = str(lang or "").strip().lower().replace("_", "-")
    if lc == "pt-br" or lc.startswith("pt-br-"):
        return "pt-BR"
    for code in SUPPORTED_OUTCOME_LANGS:
        if lc == code or lc.startswith(f"{code}-"):
            return code
    return "ru"


def _default_value(bucket: str, lang: str) -> str | None:
    values = _WITHDRAW_COMMENT_DEFAULTS.get(bucket)
    if values:
        return values.get(lang) or values.get("ru")
    values = _WITHDRAW_PROMO_DEFAULTS.get(bucket)
    if values:
        return values.get(lang) or values.get("ru") or values.get("en")
    return None


async def get_user_outcome_lang(
    db: AsyncSession,
    *,
    global_id: int,
) -> str:
    row = (
        await crud.read_user_language_meta(
            db,
            {"global_id": int(global_id)},
        )
    ).first()
    if not row:
        return "ru"
    if len(row) > 1 and row[1]:
        return normalize_outcome_lang(str(row[1]))
    if not isinstance(row[0], dict):
        return "ru"
    meta = row[0]
    for key in (
        "lang",
        "language",
        "language_code",
        "ui_lang",
        "preferred_language",
    ):
        value = meta.get(key)
        if value:
            return normalize_outcome_lang(str(value))
    return "ru"


async def get_system_template(
    db: AsyncSession,
    *,
    key: str,
    lang: str,
) -> str | None:
    norm_lang = normalize_outcome_lang(lang)
    search_keys = [f"{key}.{norm_lang}"]
    if norm_lang != "ru":
        search_keys.append(f"{key}.ru")
    search_keys.append(str(key))
    for lookup in search_keys:
        row = (
            await crud.read_outcome_template(
                db,
                {"key": lookup},
            )
        ).first()
        if row and row[0] is not None:
            value = str(row[0]).strip()
            if value:
                return value
    return _default_value(str(key), norm_lang)


@dataclass
class AdminWithdrawOutcomePreview:
    request_id: int
    withdrawal_status: str
    preview_mode: str
    bundle: WithdrawOutcomeBundle


async def resolve_withdraw_comment(
    db: AsyncSession,
    *,
    global_id: int,
    outcome_kind: str,
    manual_override: str | None = None,
    auto_translated: bool = False,
    locale: str | None = None,
) -> OutcomeCommentBlock:
    lang = (
        normalize_outcome_lang(locale)
        if locale
        else (await get_user_outcome_lang(db, global_id=int(global_id)))
    )
    # Legacy manual arguments remain accepted for compatibility. They
    # are
    # administrative audit data, not localized customer-facing comments.
    template_key = (
        "withdraw_success_comment"
        if outcome_kind == "success"
        else "withdraw_reject_comment"
    )
    text_out = _default_value(template_key, lang)
    return OutcomeCommentBlock(
        text=str(text_out or "").strip(),
        template_key=template_key,
        source="system_template",
        locale=lang,
        manual_override_used=False,
        auto_translated=False,
    )


async def resolve_withdraw_promo(
    db: AsyncSession,
    *,
    outcome_kind: str,
    locale: str,
    context: str = "default",
) -> OutcomePromoBlock | None:
    if outcome_kind != "success":
        return None
    lang = normalize_outcome_lang(locale)
    row = (
        await crud.read_withdraw_fallback_promo(
            db,
            {"locale": lang, "context": context},
        )
    ).first()
    if row:
        return OutcomePromoBlock(
            enabled=True,
            key=f"fallback_promo:{int(row[0])}",
            title=str(row[1] or "").strip() or None,
            body=str(row[2] or "").strip() or None,
            cta_label=str(row[3] or "").strip() or None,
            cta_url=str(row[4] or "").strip() or None,
            source="fallback_promo",
        )
    return OutcomePromoBlock(
        enabled=True,
        key="fallback_promo:withdraw_success",
        title=_default_value("title", lang),
        body=_default_value("body", lang),
        cta_label=_default_value("cta_label", lang),
        cta_url="/profile",
        source="fallback_promo_default",
    )


async def save_withdraw_outcome_event(
    db: AsyncSession,
    *,
    bundle: WithdrawOutcomeBundle,
) -> None:
    promo = bundle.promo
    await crud.upsert_withdraw_outcome(
        db,
        {
            "withdraw_request_id": int(bundle.request_id),
            "global_id": int(bundle.global_id),
            "tg_id": int(bundle.tg_id)
            if bundle.tg_id is not None
            else None,
            "outcome_kind": bundle.outcome_kind,
            "locale": bundle.locale,
            "comment_template_key": bundle.comment.template_key,
            "comment_text": bundle.comment.text,
            "comment_source": bundle.comment.source,
            "manual_override_used": bundle.comment.manual_override_used,
            "auto_translated": bundle.comment.auto_translated,
            "promo_enabled": bool(promo and promo.enabled),
            "promo_key": promo.key if promo else None,
            "promo_title": promo.title if promo else None,
            "promo_body": promo.body if promo else None,
            "promo_cta_label": promo.cta_label if promo else None,
            "promo_cta_url": promo.cta_url if promo else None,
            "promo_source": promo.source if promo else None,
            "source_snapshot": __import__("json").dumps(
                bundle.metadata,
                ensure_ascii=False,
            ),
        },
    )


async def build_withdraw_outcome_bundle(
    db: AsyncSession,
    *,
    request_id: int,
    tg_id: int | None,
    outcome_kind: str,
    global_id: int,
    manual_comment: str | None = None,
    auto_translated: bool = False,
    locale: str | None = None,
) -> WithdrawOutcomeBundle:
    comment = await resolve_withdraw_comment(
        db,
        global_id=int(global_id),
        outcome_kind=outcome_kind,
        manual_override=manual_comment,
        auto_translated=auto_translated,
        locale=locale,
    )
    promo = await resolve_withdraw_promo(
        db,
        outcome_kind=outcome_kind,
        locale=comment.locale,
    )
    return WithdrawOutcomeBundle(
        request_id=int(request_id),
        global_id=int(global_id),
        tg_id=int(tg_id) if tg_id is not None else None,
        outcome_kind=outcome_kind,
        locale=comment.locale,
        comment=comment,
        promo=promo,
        top_zone_enabled=bool(promo and promo.enabled),
        metadata={
            "request_id": int(request_id),
            "outcome_kind": outcome_kind,
        },
    )


async def get_withdraw_outcome_bundle(
    db: AsyncSession,
    *,
    request_id: int,
    global_id: int,
) -> WithdrawOutcomeBundle:
    params = {
        "request_id": int(request_id),
        "global_id": int(global_id),
    }
    row = (await crud.read_owner_withdraw_outcome(db, params)).first()

    if not row:
        raise ValueError("withdraw outcome not found")
    if row[2] is None:
        status = str(row[17] or "")
        if status == "PAID":
            outcome_kind = "success"
        elif status in {"REJECTED", "CANCELED"}:
            outcome_kind = "reject"
        else:
            raise ValueError("withdraw outcome is not ready")
        bundle = await build_withdraw_outcome_bundle(
            db,
            request_id=int(row[0]),
            tg_id=int(row[1]) if row[1] is not None else None,
            global_id=int(row[18]),
            outcome_kind=outcome_kind,
        )
        return bundle
    promo = None
    if bool(row[9]):
        promo = OutcomePromoBlock(
            enabled=True,
            key=row[10],
            title=row[11],
            body=row[12],
            cta_label=row[13],
            cta_url=row[14],
            source=row[15],
        )
    # Keep historical event/audit data untouched. Render the prepared
    # comment
    # in the current authenticated user language instead of exposing raw
    # notes.
    comment = await resolve_withdraw_comment(
        db,
        global_id=int(row[18]),
        outcome_kind=str(row[2]),
    )
    return WithdrawOutcomeBundle(
        request_id=int(row[0]),
        global_id=int(row[18]),
        tg_id=int(row[1]) if row[1] is not None else None,
        outcome_kind=str(row[2]),
        locale=comment.locale,
        comment=comment,
        promo=promo,
        top_zone_enabled=bool(row[9]),
        metadata=dict(row[16] or {}),
    )


async def get_admin_withdraw_outcome_preview(
    db: AsyncSession,
    *,
    request_id: int,
    mode: str = "auto",
) -> AdminWithdrawOutcomePreview:
    row = (
        await crud.read_admin_withdraw_preview(
            db,
            {"request_id": int(request_id)},
        )
    ).first()
    if not row:
        raise ValueError("withdraw request not found")
    status = str(row[2] or "")
    norm_mode = str(mode or "auto").strip().lower()
    if norm_mode == "success":
        outcome_kind = "success"
    elif norm_mode == "reject":
        outcome_kind = "reject"
    elif status == "PAID":
        outcome_kind = "success"
        norm_mode = "stored"
    elif status in {"REJECTED", "CANCELED"}:
        outcome_kind = "reject"
        norm_mode = "stored"
    else:
        outcome_kind = "success"
        norm_mode = "pending_success_preview"
    if status in {"PAID", "REJECTED", "CANCELED"}:
        bundle = await get_withdraw_outcome_bundle(
            db,
            request_id=int(row[0]),
            global_id=int(row[3]),
        )
    else:
        bundle = await build_withdraw_outcome_bundle(
            db,
            request_id=int(row[0]),
            tg_id=int(row[1]) if row[1] is not None else None,
            global_id=int(row[3]),
            outcome_kind=outcome_kind,
        )
    return AdminWithdrawOutcomePreview(
        request_id=int(row[0]),
        withdrawal_status=status,
        preview_mode=norm_mode,
        bundle=bundle,
    )
