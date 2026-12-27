"""Page registry for the Streamlit UI.

``om_codeassistant_ui`` renders the sidebar from :func:`pages`, and the dashboard links
to the other pages through the *same* ``st.Page`` objects: ``st.page_link``
needs the instance that was registered with ``st.navigation``. The list is
therefore built once per process and memoized.

Every page callable is named ``render``, and ``st.Page`` infers a page's URL
pathname from the callable's ``__name__`` (not from the title) when no
``url_path`` is given, so each page needs an explicit, unique ``url_path`` --
otherwise Streamlit raises "Multiple Pages specified with URL pathname render".
"""

from __future__ import annotations

import streamlit as st

_PAGES = None


def pages():
    """Return the memoized list of ``st.Page`` objects, in navigation order."""
    global _PAGES
    if _PAGES is None:
        # Imported lazily: the views import ``core`` modules themselves, so a
        # module-level import here would create a cycle.
        from views import (
            analyzer,
            builder,
            converter,
            dashboard,
            editor,
            patcher,
            starter,
        )

        _PAGES = [
            st.Page(
                dashboard.render,
                title="Dashboard",
                icon="🏠",
                url_path="dashboard",
                default=True,
            ),
            st.Page(
                patcher.render,
                title="Project Assistant",
                icon="🔍",
                url_path="patcher",
            ),
            st.Page(starter.render, title="Starter", icon="🧭", url_path="starter"),
            st.Page(editor.render, title="Editor", icon="📝", url_path="editor"),
            st.Page(builder.render, title="Builder", icon="🔨", url_path="builder"),
            st.Page(analyzer.render, title="Analyzer", icon="🔬", url_path="analyzer"),
            st.Page(
                converter.render, title="Converter", icon="🔄", url_path="converter"
            ),
        ]
    return _PAGES


def other_pages(current_title):
    """Every page except the one titled ``current_title`` (navigation order)."""
    return [page for page in pages() if page.title != current_title]
