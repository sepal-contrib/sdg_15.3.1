"""Shared render-tree helpers for the app test suite.

Every step's tests need to answer the same two questions: what text did this
render actually show, and which real widget sits where in the tree. Walking
``.children`` by hand here, once, is what lets a test assert on the RENDER
TREE itself rather than on an extracted helper's return value or a
``content`` list's length -- see the step test modules for why that
distinction matters.
"""

from __future__ import annotations

import re
from typing import Any

try:  # solara >= 1.69 renders Markdown into its own widget, with the HTML in `html`
    from solara.components.markdown import MarkdownWidget
except ImportError:
    MarkdownWidget = None

__all__ = (
    "alert_texts",
    "cell_texts",
    "field_messages",
    "find_widget",
    "find_widgets",
    "mapapp_map",
    "markdown_texts",
    "panel_footer",
    "panel_sections",
    "widgets_with_class",
)

_MARKDOWN_RE = re.compile(r'<div class="solara-markdown[^"]*"[^>]*>(.*?)</div>', re.DOTALL)


def markdown_texts(node: object) -> list[str]:
    """Every rendered markdown paragraph under ``node``, in tree order.

    Reads the real render tree (each ``solara.Markdown`` becomes a
    ``MarkdownWidget`` holding the rendered HTML in ``html``, or, before
    solara 1.69, a ``VuetifyTemplate`` whose ``template`` embeds it), so this
    sees exactly what a user would: not just that the component "did not
    raise", but which text -- the description, a selection, a validation
    problem -- actually appears.
    """
    texts = []
    template = getattr(node, "template", None)
    if MarkdownWidget is not None and isinstance(node, MarkdownWidget):
        texts.append(node.html.strip())
    elif isinstance(template, str) and "solara-markdown" in template:
        match = _MARKDOWN_RE.search(template)
        if match:
            texts.append(match.group(1).strip())
    for child in getattr(node, "children", None) or ():
        texts.extend(markdown_texts(child))
    return texts


def find_widget(root: object, cls: type) -> object | None:
    """The first ``cls`` instance in the render tree, walking ``.children``."""
    if isinstance(root, cls):
        return root
    for child in getattr(root, "children", None) or []:
        found = find_widget(child, cls)
        if found is not None:
            return found
    return None


def find_widgets(root: object, cls: type) -> list[object]:
    """Every ``cls`` instance in the render tree, in tree order."""
    found = [root] if isinstance(root, cls) else []
    for child in getattr(root, "children", None) or []:
        found.extend(find_widgets(child, cls))
    return found


def widgets_with_class(root: object, name: str) -> list[Any]:
    """Every widget whose ``class_`` holds ``name``, in tree order."""
    found = [root] if name in (getattr(root, "class_", None) or "").split() else []
    for child in getattr(root, "children", None) or []:
        if not isinstance(child, str):
            found.extend(widgets_with_class(child, name))
    return found


def _only(found: list[Any], what: str) -> Any:
    assert len(found) == 1, f"expected one {what} in the render tree, found {len(found)}"
    return found[0]


# The native MapApp (`pysepal.solara.components.map_app`) is a plain component:
# its map, panel sections and footer render as real children of the tree. The
# helpers below find them by the class names its `shell.py` and
# `right_panel.py` give them.


def mapapp_map(root: object) -> Any:
    """The widget the MapApp shell shows as its map."""
    container = _only(widgets_with_class(root, "sepal-mapapp__map"), "MapApp map container")
    return _only(list(container.children), "map in the MapApp map container")


def _slot_items(parent: Any, what: str) -> list[Any]:
    """The items of the shell's ``Slot`` under ``parent``: its one classless
    child div, which wraps each item in a div of its own."""
    slot = _only([c for c in parent.children if not getattr(c, "class_", None)], what)
    return [wrapper.children[0] for wrapper in slot.children]


def panel_sections(root: object) -> list[list[Any]]:
    """Each right-panel section's content items, in section order.

    The header, description and divider of a section are optional siblings of
    its content, each with a class of its own.
    """
    body = _only(widgets_with_class(root, "sepal-right-panel__body"), "right-panel body")
    (column,) = body.children
    return [_slot_items(section, "section content") for section in column.children]


def panel_footer(root: object) -> list[Any]:
    """The items pinned below the right panel's scrolling sections; empty without a footer."""
    panel = _only(widgets_with_class(root, "sepal-right-panel"), "right panel")
    footers = widgets_with_class(panel, "drawer-footer")
    if not footers:
        return []
    return _slot_items(_only(footers, "right-panel footer"), "footer content")


def cell_texts(node: object, tag: str) -> list[str]:
    """Every ``rv.Html(tag=tag, children=[a_string])`` cell's text, in tree
    order -- for a hand-built ``rv.SimpleTable`` row, which has no other
    identifying trait to select "the name column" by. A cell that instead
    holds a widget (an action button, say) contributes nothing here, so this
    also doubles as "every plain-text cell", never the ones carrying controls.
    """
    children = getattr(node, "children", None) or ()
    texts = []
    if getattr(node, "tag", None) == tag:
        texts.extend(child for child in children if isinstance(child, str))
    for child in children:
        if not isinstance(child, str):
            texts.extend(cell_texts(child, tag))
    return texts


def alert_texts(node: object) -> list[tuple[str, str]]:
    """Every rendered validation message under ``node``, as ``(severity, text)``.

    The ``markdown_texts`` counterpart for ``app/panels/problems.py``. Steps
    used to render each problem as its own ``solara.Markdown``, bolded when
    fatal, which ``markdown_texts`` could read; they now render one
    ``rv.Alert`` per severity holding one ``rv.Html`` div per message, so the
    severity lives on the alert and the text one level below it.

    ``severity`` is the alert's own ``type`` trait -- ``"error"`` for a fatal
    problem, ``"warning"`` otherwise -- so a test can assert that a problem
    is shown AND that it is shown as blocking, which the old bold-or-not
    markdown could only express as a string prefix.
    """
    import ipyvuetify as v

    texts: list[tuple[str, str]] = []
    for alert in find_widgets(node, v.Alert):
        for row in getattr(alert, "children", None) or ():
            for text in getattr(row, "children", None) or ():
                if isinstance(text, str):
                    texts.append((alert.type, text))
    return texts


#: How `app/panels/fields.py`'s standalone message line marks its severity --
#: a Vuetify theme colour class, not a style attribute, so the rendered widget
#: still says which of the two it is.
_SEVERITY_BY_CLASS = {"error--text": "error", "warning--text": "warning"}


def field_messages(node: object) -> list[tuple[str, str]]:
    """Every validation message a CONTROL carries, as ``(severity, text)``.

    The counterpart to :func:`alert_texts` for ``app/panels/fields.py``. A
    step's problems no longer collect in one alert at the bottom: a fatal one
    is handed to its own control as Vuetify's ``error-messages``, and a
    non-fatal one is drawn by ``FieldMessages`` directly underneath. This
    reads both, in tree order, so a test can assert which control a message
    landed on by reading the order it comes back in.

    ``alert_texts`` still reports what no control claimed -- the two are
    disjoint, and a test that wants "every message this step shows" asks both.
    """
    messages: list[tuple[str, str]] = []

    def walk(current: object) -> None:
        for text in getattr(current, "error_messages", None) or ():
            if isinstance(text, str):
                messages.append(("error", text))
        severity = _SEVERITY_BY_CLASS.get(getattr(current, "class_", None) or "")
        if severity is not None:
            messages.extend(
                (severity, child)
                for child in getattr(current, "children", None) or ()
                if isinstance(child, str)
            )
        for child in getattr(current, "children", None) or ():
            if not isinstance(child, str):
                walk(child)

    walk(node)
    return messages
