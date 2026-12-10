"""Extracción pura de tarjetas mínimas de ofertas desde el HTML de LinkedIn.

Dominio sin entrada ni salida; solo biblioteca estándar. Una tarjeta antigua es
un elemento `li`, `article`, `div` o `section` que contiene un enlace
`/jobs/view/<id>`; se usa la más interna. Las tarjetas actuales son botones con
`componentkey=job-card-component-ref-<id>`, sin enlace. No depende de clases CSS.
Se ignora `script`/`style`/`noscript`, `hidden`, `display:none` y `type=hidden`.
En las tarjetas antiguas también se ignora `aria-hidden`; en los botones actuales
puede contener el texto visible. Se
recogen solo los campos mínimos (`linkedin_id`, `title`, `company`,
`location`); `modality` es `unknown`. No se importa Playwright.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Final

from job_helper.domain.deduplication import deduplicate_offers
from job_helper.domain.job_offer import JobOffer
from job_helper.domain.modality import Modality

LINKEDIN_JOBS_VIEW_URL: Final = "https://www.linkedin.com/jobs/view/"

_VIEW_PATH_RE: Final = re.compile(r"/jobs/view/(?P<id>[^/?#\s]+)")
_BUTTON_KEY_RE: Final = re.compile(r"^job-card-component-ref-(?P<id>\d+)$")
_SCHEME_RE: Final = re.compile(r"^(?P<scheme>[a-zA-Z][a-zA-Z0-9+.\-]*):")
_ALLOWED_SCHEMES: Final = frozenset({"http", "https"})
_WHITESPACE_RE: Final = re.compile(r"\s+")

_ANCHOR_TAG: Final = "a"
_CARD_TAGS: Final = frozenset({"li", "article", "div", "section"})
_HIDDEN_TAGS: Final = frozenset({"script", "style", "noscript"})
_VOID_TAGS: Final = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "command",
        "embed",
        "hr",
        "img",
        "input",
        "keygen",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)
_BLOCK_TAGS: Final = frozenset(
    {
        "address",
        "article",
        "aside",
        "blockquote",
        "body",
        "br",
        "caption",
        "center",
        "dd",
        "details",
        "dialog",
        "dir",
        "div",
        "dl",
        "dt",
        "fieldset",
        "figcaption",
        "figure",
        "footer",
        "form",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "head",
        "header",
        "hgroup",
        "hr",
        "html",
        "legend",
        "li",
        "main",
        "menu",
        "nav",
        "ol",
        "p",
        "pre",
        "section",
        "summary",
        "table",
        "tbody",
        "td",
        "tfoot",
        "th",
        "thead",
        "tr",
        "ul",
    }
)


def linkedin_id_from_url(url: str | None) -> str | None:
    """Saca `<id>` del enlace `/jobs/view/<id>`; `None` si no hay.

    `<id>` son los caracteres hasta `/`, `?`, `#` o espacio; id vacío→`None`.
    Enlaces relativos y absolutos (`http`/`https`, con o sin `www`, `linkedin.com`)
    valen; `currentJobId`, `refId`, `tracking`, query y fragmento no estorban;
    `None`, vacío, `#`, `javascript:`, `mailto:` u otro esquema→`None`; otros
    enlaces→`None`.
    """
    if url is None:
        return None
    candidate = url.strip()
    if not candidate or candidate.startswith("#"):
        return None
    scheme_match = _SCHEME_RE.match(candidate)
    if scheme_match and scheme_match.group("scheme").lower() not in _ALLOWED_SCHEMES:
        return None
    without_fragment = candidate.split("#", 1)[0]
    match = _VIEW_PATH_RE.search(without_fragment)
    if match is None:
        return None
    return match.group("id")


def jobs_view_url(linkedin_id: str) -> str:
    """URL canónica `https://www.linkedin.com/jobs/view/<id>`."""
    return LINKEDIN_JOBS_VIEW_URL + linkedin_id


def extract_job_cards(html: str) -> tuple[JobOffer, ...]:
    """Extrae tarjetas mínimas del HTML, en orden del documento, sin repetir id.

    Tarjeta mínima: `linkedin_id`, `title` (primera línea visible dentro del
    enlace `/jobs/view/<id>`, si no hay, primera línea de la tarjeta),
    `company` (primera línea visible fuera de enlace distinta del título; `""`
    si no hay), `location` (siguiente línea visible fuera de enlace distinta de
    título y empresa; `None` si no hay), `modality=unknown`, URL canónica.
    En los botones actuales, las tres primeras líneas son título, empresa y
    ubicación. Sin id→tarjeta descartada. Texto visible en orden del DOM,
    espacios colapsados, vacíos ignorados. `deduplicate_offers` con `seen_ids`
    vacío; no muta; página sin resultados→`()`. Sin E/S.
    """
    builder = _TreeBuilder()
    builder.feed(html or "")
    builder.close()

    cards = _find_cards(builder.root)
    offers = [offer for card in cards if (offer := _card_to_offer(card)) is not None]
    return deduplicate_offers(offers, set())


@dataclass
class _Node:
    tag: str
    attrs: dict[str, str | None]
    parent: _Node | None
    order: int
    children: list[_Node | _Text] = field(default_factory=list)


@dataclass
class _Text:
    text: str


@dataclass
class _Line:
    text: str
    in_anchor: bool
    in_view_anchor: bool


class _TreeBuilder(HTMLParser):
    """Construye un árbol propio; no valida ni autocompleta salvo `li`/`p`."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node(tag="#root", attrs={}, parent=None, order=-1)
        self._stack: list[_Node] = [self.root]
        self._order = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        node = _Node(
            tag=tag,
            attrs={name.lower(): value for name, value in attrs},
            parent=self._stack[-1],
            order=self._order,
        )
        self._order += 1
        if tag in _VOID_TAGS:
            self._stack[-1].children.append(node)
            return
        if tag == "li":
            while self._stack[-1].tag == "li":
                self._stack.pop()
        elif tag == "p":
            while self._stack[-1].tag == "p":
                self._stack.pop()
        if tag in _BLOCK_TAGS and self._stack[-1].tag == "p":
            self._stack.pop()
        # Reajusta el padre tras posibles auto-cierres.
        node.parent = self._stack[-1]
        self._stack[-1].children.append(node)
        self._stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in _VOID_TAGS:
            return
        for index in range(len(self._stack) - 1, 0, -1):
            if self._stack[index].tag == tag:
                del self._stack[index:]
                return

    def handle_data(self, data: str) -> None:
        if data:
            self._stack[-1].children.append(_Text(text=data))


class _LineSink:
    """Acumula texto visible y lo vuelca en líneas no vacías."""

    def __init__(self) -> None:
        self.lines: list[_Line] = []
        self._pieces: list[str] = []
        self._in_anchor = False
        self._in_view_anchor = False
        self._active = False

    def add(self, text: str, in_anchor: bool, in_view_anchor: bool) -> None:
        self._pieces.append(text)
        if not self._active:
            self._in_anchor = in_anchor
            self._in_view_anchor = in_view_anchor
            self._active = True
        else:
            self._in_anchor = self._in_anchor or in_anchor
            self._in_view_anchor = self._in_view_anchor or in_view_anchor

    def break_line(self) -> None:
        if not self._active:
            return
        text = _WHITESPACE_RE.sub(" ", "".join(self._pieces)).strip()
        if text:
            self.lines.append(
                _Line(
                    text=text,
                    in_anchor=self._in_anchor,
                    in_view_anchor=self._in_view_anchor,
                )
            )
        self._pieces = []
        self._in_anchor = False
        self._in_view_anchor = False
        self._active = False


def _is_hidden(node: _Node, *, show_aria_hidden: bool = False) -> bool:
    if node.tag in _HIDDEN_TAGS:
        return True
    attrs = node.attrs
    if "hidden" in attrs:
        return True
    aria_hidden = (attrs.get("aria-hidden") or "").strip().lower()
    if not show_aria_hidden and "aria-hidden" in attrs and aria_hidden != "false":
        return True
    if (attrs.get("type") or "").lower() == "hidden":
        return True
    return _style_hidden(attrs.get("style") or "")


def _style_hidden(style: str) -> bool:
    for declaration in style.split(";"):
        prop, sep, value = declaration.partition(":")
        if not sep or prop.strip().lower() != "display":
            continue
        if value.strip().lower().split("!", 1)[0].strip() == "none":
            return True
    return False


def _walk(node: _Node):
    if _is_hidden(node):
        return
    yield node
    for child in node.children:
        if isinstance(child, _Node):
            yield from _walk(child)


def _view_id_of_anchor(node: _Node) -> str | None:
    if node.tag != _ANCHOR_TAG:
        return None
    return linkedin_id_from_url(node.attrs.get("href"))


def _view_id_of_button(node: _Node) -> str | None:
    """Lee el ID de las tarjetas actuales de LinkedIn sin enlace HTML."""
    if node.tag != "div" or node.attrs.get("role") != "button":
        return None
    match = _BUTTON_KEY_RE.fullmatch(node.attrs.get("componentkey") or "")
    return match.group("id") if match else None


def _nearest_card(node: _Node) -> _Node | None:
    current = node.parent
    while current is not None and current.tag != "#root":
        if current.tag in _CARD_TAGS:
            return current
        current = current.parent
    return None


def _find_cards(root: _Node) -> list[_Node]:
    cards: list[_Node] = []
    seen: set[int] = set()
    for node in _walk(root):
        if _view_id_of_button(node) is not None:
            cards.append(node)
            seen.add(id(node))
            continue
        if _view_id_of_anchor(node) is None:
            continue
        card = _nearest_card(node)
        if card is None or id(card) in seen:
            continue
        seen.add(id(card))
        cards.append(card)
    cards.sort(key=lambda card: card.order)
    return cards


def _first_view_id(card: _Node) -> str | None:
    button_id = _view_id_of_button(card)
    if button_id is not None:
        return button_id
    for node in _walk(card):
        view_id = _view_id_of_anchor(node)
        if view_id is not None:
            return view_id
    return None


def _walk_lines(
    node: _Node | _Text,
    sink: _LineSink,
    view_anchor_id: str,
    in_anchor: int,
    in_view_anchor: int,
    show_aria_hidden: bool = False,
) -> None:
    if isinstance(node, _Text):
        sink.add(node.text, in_anchor > 0, in_view_anchor > 0)
        return
    if _is_hidden(node, show_aria_hidden=show_aria_hidden):
        return
    tag = node.tag
    is_anchor = tag == _ANCHOR_TAG
    # `span` cierra línea fuera de enlace; dentro de enlace no parte el título.
    is_block = tag in _BLOCK_TAGS or is_anchor or (tag == "span" and in_anchor == 0)
    if is_block:
        sink.break_line()
    child_in_anchor = in_anchor + (1 if is_anchor else 0)
    child_in_view_anchor = in_view_anchor + (
        1 if is_anchor and _view_id_of_anchor(node) == view_anchor_id else 0
    )
    for child in node.children:
        _walk_lines(
            child,
            sink,
            view_anchor_id,
            child_in_anchor,
            child_in_view_anchor,
            show_aria_hidden,
        )
    if is_block:
        sink.break_line()


def _collect_lines(
    card: _Node, view_anchor_id: str, *, show_aria_hidden: bool = False
) -> list[_Line]:
    sink = _LineSink()
    _walk_lines(card, sink, view_anchor_id, 0, 0, show_aria_hidden)
    sink.break_line()
    return sink.lines


def _card_to_offer(card: _Node) -> JobOffer | None:
    view_id = _first_view_id(card)
    if view_id is None:
        return None
    is_button = _view_id_of_button(card) is not None
    lines = _collect_lines(card, view_id, show_aria_hidden=is_button)

    if is_button:
        # La tarjeta sin enlace expone título, empresa y ubicación en ese orden.
        text_lines = [line.text for line in lines]
        title = text_lines[0] if text_lines else ""
        company = text_lines[1] if len(text_lines) > 1 else ""
        location = text_lines[2] if len(text_lines) > 2 else None
        return JobOffer(
            linkedin_id=view_id,
            title=title,
            company=company,
            modality=Modality.UNKNOWN,
            url=jobs_view_url(view_id),
            location=location,
        )

    in_view = [line.text for line in lines if line.in_view_anchor]
    if in_view:
        title = in_view[0]
    elif lines:
        title = lines[0].text
    else:
        title = ""

    outside = [line.text for line in lines if not line.in_anchor]
    candidates = [text for text in outside if text != title]
    company = candidates[0] if candidates else ""
    location = next((text for text in candidates[1:] if text != company), None)

    return JobOffer(
        linkedin_id=view_id,
        title=title,
        company=company,
        modality=Modality.UNKNOWN,
        url=jobs_view_url(view_id),
        location=location,
    )
