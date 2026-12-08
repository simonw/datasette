"""
Cog helpers for generating docs/template_context.rst from the Context
dataclasses and TEMPLATE_BASE_CONTEXT - same pattern as json_api_doc.py.
"""

import inspect


def template_context(cog):
    from datasette.app import TEMPLATE_BASE_CONTEXT
    from datasette.template_contexts import PAGES

    cog.out("\n")
    _section(
        cog,
        "Base context",
        (
            "These variables are available on every page rendered by "
            "Datasette, including pages rendered by plugins that use "
            ":ref:`datasette.render_template() <datasette_render_template>`. "
            "Plugins can add additional variables using the "
            ":ref:`plugin_hook_extra_template_vars` hook."
        ),
    )
    for name, doc in TEMPLATE_BASE_CONTEXT.items():
        cog.out(f".. template-var:: base.{name}\n\n")
        cog.out(f"    {doc}\n\n")

    for key, klass in PAGES.items():
        if klass.stable:
            _page(cog, key, klass, "-")

    cog.out(".. _template_context_debugging_tools:\n\n")
    _section(
        cog,
        "Debugging tools",
        (
            "These pages are tools for debugging a Datasette instance. Their "
            "variables are documented here for reference but are **not** part "
            "of the stable contract described at the top of this page: they "
            "may change or be removed in any release."
        ),
    )
    for key, klass in PAGES.items():
        if not klass.stable:
            _page(cog, key, klass, "~")


def _page(cog, key, klass, underline):
    # The first paragraph of the docstring introduces the page, any
    # further paragraphs follow the sentence naming its template
    first, *rest = [
        " ".join(paragraph.split())
        for paragraph in inspect.cleandoc(klass.__doc__).split("\n\n")
    ]
    intro = "\n\n".join(
        [f"{first} Rendered using the ``{klass.documented_template}`` template."] + rest
    )
    _section(cog, klass.page_title(), intro, underline)
    if klass.extras_scope is not None:
        cog.out(
            "Many of these keys are shared with the :ref:`JSON API "
            "<json_api>` for this page.\n\n"
        )
    for f in sorted(klass.documented_fields(), key=lambda f: f.name):
        cog.out(f".. template-var:: {key}.{f.name} {f.type_name}\n\n")
        cog.out(f"    {f.help}\n\n")


def _section(cog, title, intro, underline="-"):
    cog.out(f"{title}\n{underline * len(title)}\n\n")
    cog.out(f"{intro}\n\n")
