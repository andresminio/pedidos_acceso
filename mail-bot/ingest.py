"""
Ingesta IMAP: trae únicamente los mails nuevos desde el último UID
procesado (guardado en Supabase). No marca nada como leído.
"""

from __future__ import annotations

import email
import html
import imaplib
import os
import re
import ssl
from dataclasses import dataclass
from datetime import datetime
from email.header import decode_header
from email.utils import parsedate_to_datetime

MAX_BODY_CHARS = 4000  # tope para no mandar cuerpos gigantes a Gemini
MAX_HTML_CHARS = 20_000  # el HTML es solo para mostrar bonito, no va a Gemini

# Banner que el gateway de seguridad del organismo agrega a los mails
# externos ("Seguridad Informática le informa que este mail... PHISHING...").
# Es ruido institucional, no contenido real del mail — se saca antes de
# guardar y de mandarlo a Gemini. Hay más de una redacción en uso (varían
# en cómo terminan) — el grupo final agrupa los cierres conocidos; si
# aparece una redacción nueva, sumar su cierre a esa alternativa.
_BANNER_SEGURIDAD_RE = re.compile(
    # [⚠️!\s]* absorbe el ícono ⚠️ (que en realidad son dos
    # caracteres: el símbolo y un "variation selector" invisible pegado)
    # junto con cualquier espacio/! sueltos antes del texto del banner.
    r"[⚠️!\s]*Seguridad Inform[aá]tica le informa.*?"
    r"(?:elimine el mensaje inmediatamente|p[eé]guelo manualmente en su navegador)\.?",
    re.IGNORECASE | re.DOTALL,
)

# Red de seguridad: si quedara algún ⚠️/⚠ suelto (por variantes de redacción
# del banner que el regex de arriba no cubra), lo sacamos igual.
_EMOJI_ALERTA_RE = re.compile(r"[⚠️]+")


def _sacar_banner_seguridad(texto: str) -> str:
    texto = _BANNER_SEGURIDAD_RE.sub("", texto)
    texto = _EMOJI_ALERTA_RE.sub("", texto)
    return texto.strip()


# Bloques que no aportan texto legible (van enteros afuera, no solo el tag).
_HTML_BLOQUES_RE = re.compile(r"<(script|style)\b[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
# Saltos de línea "visuales": <br>, cierre de párrafo/div/tabla, etc.
_HTML_SALTOS_RE = re.compile(
    r"<(br|/p|/div|/tr|/table|/li|/h[1-6])\s*/?>", re.IGNORECASE
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")


# Peso muerto que NO se ve al mostrar el mail y que, en mails armados
# desde Word/Outlook, puede ocupar decenas de miles de caracteres antes
# del texto real (definiciones de fuentes "mso-*", etc.). Se saca ANTES de
# aplicar el tope MAX_HTML_CHARS: si no, el corte caía en medio de un
# <style> y no se guardaba nada del contenido (el panel lo mostraba vacío).
_HTML_PESO_MUERTO_RES = [
    re.compile(r"<head\b[^>]*>.*?</head\s*>", re.IGNORECASE | re.DOTALL),
    re.compile(r"<(style|script|xml)\b[^>]*>.*?</\1\s*>", re.IGNORECASE | re.DOTALL),
    # Comentarios, incluidos los condicionales de Office (<!--[if ...]>...<![endif]-->).
    re.compile(r"<!--.*?-->", re.DOTALL),
    re.compile(r"<!\[if[^\]]*\]>.*?<!\[endif\]>", re.IGNORECASE | re.DOTALL),
    # Tags con prefijo de Office (<o:p>, </o:p>, <v:shape ...>, <w:...>).
    re.compile(r"</?[ovw]:[^>]*>", re.IGNORECASE),
]


def _limpiar_html(contenido_html: str) -> str:
    """Saca lo que no se ve (estilos, scripts, comentarios, XML de Office)
    sin tocar el resto del HTML. El saneado de verdad lo sigue haciendo el
    frontend con dompurify; esto es para no desperdiciar el tope de
    caracteres en cosas invisibles."""
    for patron in _HTML_PESO_MUERTO_RES:
        contenido_html = patron.sub("", contenido_html)
    return contenido_html


def _html_a_texto(contenido_html: str) -> str:
    """
    Conversión liviana de HTML a texto plano — sin dependencias extra
    (BeautifulSoup, html2text, etc.), alcanza para lo que necesitamos acá:
    que el cuerpo de un mail HTML-only se pueda leer, no que quede
    perfecto. Saca <script>/<style> enteros, convierte los tags que
    "cortan línea" en saltos de línea reales, tira el resto de las
    etiquetas, y decodifica entidades (&nbsp;, &amp;, etc.).
    """
    texto = _HTML_BLOQUES_RE.sub("", contenido_html)
    texto = _HTML_SALTOS_RE.sub("\n", texto)
    texto = _HTML_TAG_RE.sub("", texto)
    texto = html.unescape(texto)
    # El &nbsp; decodificado es un espacio "duro" (\xa0), lo normalizamos.
    texto = texto.replace("\xa0", " ")
    return texto


@dataclass
class MailMessage:
    uid: str
    fecha: datetime
    remitente: str
    destinatario: str
    asunto: str
    cuerpo: str
    cuerpo_html: str | None
    tiene_adjuntos: bool


def _decode(value: str | None) -> str:
    if not value:
        return ""
    parts = decode_header(value)
    out = []
    for text, enc in parts:
        if isinstance(text, bytes):
            out.append(text.decode(enc or "utf-8", errors="replace"))
        else:
            out.append(text)
    return "".join(out).strip()


def _extract_body(msg: email.message.Message) -> tuple[str, str | None, bool]:
    tiene_adjuntos = False
    body = ""
    body_html = ""  # fallback: si no hay text/plain, se convierte esto
    if msg.is_multipart():
        for part in msg.walk():
            content_disposition = str(part.get("Content-Disposition") or "")
            if "attachment" in content_disposition:
                tiene_adjuntos = True
                continue
            content_type = part.get_content_type()
            if content_type == "text/plain" and not body:
                try:
                    payload = part.get_payload(decode=True)
                    charset = part.get_content_charset() or "utf-8"
                    body = payload.decode(charset, errors="replace")
                except Exception:
                    pass
            elif content_type == "text/html" and not body_html:
                try:
                    payload = part.get_payload(decode=True)
                    charset = part.get_content_charset() or "utf-8"
                    body_html = payload.decode(charset, errors="replace")
                except Exception:
                    pass
    else:
        try:
            payload = msg.get_payload(decode=True)
            charset = msg.get_content_charset() or "utf-8"
            crudo = payload.decode(charset, errors="replace") if payload else ""
        except Exception:
            crudo = str(msg.get_payload())
        if msg.get_content_type() == "text/html":
            body_html = crudo
        else:
            body = crudo

    # Sin text/plain (mail HTML-only, cada vez más común): convertimos el
    # HTML a texto legible en vez de guardar las etiquetas crudas.
    if not body.strip() and body_html.strip():
        body = _html_a_texto(body_html)

    body = _sacar_banner_seguridad(body)

    # El HTML se guarda aparte para poder mostrar el correo formateado en
    # el panel — el saneado real (estilos inline, tags no permitidos, etc.)
    # se hace del lado del frontend con dompurify antes de renderizarlo.
    # Acá se saca el banner de seguridad y el peso muerto invisible
    # (<style>, <head>, comentarios de Office) ANTES de recortar, para que
    # el tope de caracteres se use en contenido y no en CSS de Word.
    html_final: str | None = None
    if body_html.strip():
        limpio = _limpiar_html(_sacar_banner_seguridad(body_html))
        html_final = limpio.strip()[:MAX_HTML_CHARS] or None

    return body.strip()[:MAX_BODY_CHARS], html_final, tiene_adjuntos


def _ssl_context() -> ssl.SSLContext:
    # El servidor (red interna del organismo) usa un certificado
    # autofirmado. Decisión tomada con el usuario: no verificar el
    # certificado en vez de pinnear uno, porque la conexión ya viaja
    # por una red controlada (VPN/intranet), no por internet abierto.
    # Para volver a exigir verificación (si en algún momento el
    # certificado es válido), setear IMAP_VERIFY_SSL=1.
    if os.environ.get("IMAP_VERIFY_SSL") == "1":
        return ssl.create_default_context()
    return ssl._create_unverified_context()


def _parse_message(uid: str, raw: bytes) -> MailMessage:
    msg = email.message_from_bytes(raw)

    fecha_raw = msg.get("Date")
    try:
        fecha = parsedate_to_datetime(fecha_raw) if fecha_raw else datetime.utcnow()
    except Exception:
        fecha = datetime.utcnow()

    body, body_html, tiene_adjuntos = _extract_body(msg)

    return MailMessage(
        uid=uid,
        fecha=fecha,
        remitente=_decode(msg.get("From")),
        destinatario=_decode(msg.get("To")),
        asunto=_decode(msg.get("Subject")),
        cuerpo=body,
        cuerpo_html=body_html,
        tiene_adjuntos=tiene_adjuntos,
    )


def _buscar_uids(imap: imaplib.IMAP4_SSL, last_uid: str | None) -> list[str]:
    if last_uid:
        status, data = imap.uid("search", None, f"UID {int(last_uid) + 1}:*")
    else:
        status, data = imap.uid("search", None, "ALL")

    if status != "OK":
        raise RuntimeError(f"Búsqueda IMAP falló: {status}")

    uids = [u.decode() for u in data[0].split()] if data and data[0] else []
    # Ojo: "UID N:*" siempre devuelve al menos el último mensaje, aunque
    # su UID sea menor a N (así funciona IMAP) — se filtra a mano.
    if last_uid:
        uids = [u for u in uids if int(u) > int(last_uid)]
    return uids


def fetch_new_messages(
    host: str,
    port: int,
    user: str,
    password: str,
    last_uid: str | None,
    mailbox: str = "INBOX",
) -> list[MailMessage]:
    """
    Devuelve los mensajes con UID mayor a `last_uid`, ordenados por UID
    ascendente. Si `last_uid` es None, trae solo los últimos 20 (primera
    corrida, para no volcar años de correo histórico de una).
    """
    messages: list[MailMessage] = []

    with imaplib.IMAP4_SSL(host, port, ssl_context=_ssl_context()) as imap:
        imap.login(user, password)
        imap.select(mailbox, readonly=True)  # nunca marcar como leído

        uids = _buscar_uids(imap, last_uid)

        # Primera corrida sin last_uid: limitar a los últimos 20 para no
        # procesar todo el historial de golpe.
        if not last_uid:
            uids = uids[-20:]

        for uid in uids:
            status, msg_data = imap.uid("fetch", uid, "(RFC822)")
            if status != "OK" or not msg_data or msg_data[0] is None:
                continue
            messages.append(_parse_message(uid, msg_data[0][1]))

        imap.logout()

    messages.sort(key=lambda m: int(m.uid))
    return messages


# Nombres habituales de la carpeta de enviados, por si el servidor no
# anuncia el atributo \Sent. Se puede forzar con IMAP_SENT_FOLDER.
_NOMBRES_ENVIADOS = [
    "Sent",
    "INBOX.Sent",
    "Enviados",
    "INBOX.Enviados",
    "Elementos enviados",
    "Sent Items",
    "Sent Messages",
]


def _carpeta_enviados(imap: imaplib.IMAP4_SSL) -> str | None:
    forzada = os.environ.get("IMAP_SENT_FOLDER")
    if forzada:
        return forzada

    status, data = imap.list()
    if status != "OK" or not data:
        return None

    # Línea típica: b'(\\HasNoChildren \\Sent) "/" "Sent"'
    carpetas: list[tuple[str, str]] = []  # (flags, nombre)
    for item in data:
        if not isinstance(item, bytes):
            continue
        m = re.match(rb'\((?P<flags>[^)]*)\)\s+(?:"[^"]*"|NIL)\s+(?P<name>.+)$', item)
        if not m:
            continue
        nombre = m.group("name").decode("utf-8", errors="replace").strip()
        if nombre.startswith('"') and nombre.endswith('"'):
            nombre = nombre[1:-1]
        carpetas.append((m.group("flags").decode(errors="replace"), nombre))

    for flags, nombre in carpetas:
        if "\\sent" in flags.lower():
            return nombre
    nombres = {n.lower(): n for _, n in carpetas}
    for candidato in _NOMBRES_ENVIADOS:
        if candidato.lower() in nombres:
            return nombres[candidato.lower()]
    return None


def fetch_sent_messages(
    host: str,
    port: int,
    user: str,
    password: str,
    last_uid: str | None,
) -> tuple[list[MailMessage], str | None]:
    """
    Igual que fetch_new_messages pero sobre la carpeta de enviados de la
    misma casilla. Devuelve (mensajes, nuevo_cursor_inicial):

    - Si `last_uid` ya existe: mensajes con UID mayor, y None.
    - Si es la primera vez (last_uid None): NO trae nada — para no volcar
      al panel respuestas viejas de pedidos ya resueltos — y devuelve el
      UID más alto actual para que main.py lo guarde como punto de
      partida (desde ahí en adelante se procesa todo lo nuevo).

    Si no se encuentra la carpeta de enviados, devuelve ([], None) y lo
    avisa por consola (no es un error que deba frenar el resto del bot).
    """
    with imaplib.IMAP4_SSL(host, port, ssl_context=_ssl_context()) as imap:
        imap.login(user, password)

        carpeta = _carpeta_enviados(imap)
        if not carpeta:
            print(
                "AVISO: no se encontró la carpeta de enviados — se saltea. "
                "Seteá IMAP_SENT_FOLDER si tiene un nombre no estándar."
            )
            imap.logout()
            return [], None

        # Los nombres con espacios/caracteres raros hay que entrecomillarlos.
        status, _ = imap.select(f'"{carpeta}"', readonly=True)
        if status != "OK":
            print(f"AVISO: no se pudo abrir la carpeta de enviados '{carpeta}'.")
            imap.logout()
            return [], None

        uids = _buscar_uids(imap, last_uid)

        if not last_uid:
            imap.logout()
            return [], (uids[-1] if uids else "0")

        mensajes: list[MailMessage] = []
        for uid in uids:
            status, msg_data = imap.uid("fetch", uid, "(RFC822)")
            if status != "OK" or not msg_data or msg_data[0] is None:
                continue
            mensajes.append(_parse_message(uid, msg_data[0][1]))

        imap.logout()

    mensajes.sort(key=lambda m: int(m.uid))
    return mensajes, None
