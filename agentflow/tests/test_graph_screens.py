"""The pure part of the TypeScript and JavaScript screen reader: a Next.js page file's path as a screen template."""

from __future__ import annotations

import pytest

from agentflow import graph_screens


@pytest.mark.parametrize("path, want", [
    ("web/app/orders/[id]/page.tsx", ("app", "/orders/:")),
    ("app/(shop)/cart/page.jsx", ("app", "/cart")),
    ("src/app/page.tsx", ("app", "/")),
    ("app/@modal/x/page.tsx", ("app", "/x")),
    ("app/docs/[[...slug]]/page.ts", ("app", "/docs/:")),
    ("app/_lib/page.tsx", None),
    ("app/orders/layout.tsx", None),
    ("pages/orders/[...slug].tsx", ("pages", "/orders/:")),
    ("pages/index.js", ("pages", "/")),
    ("pages/orders/index.tsx", ("pages", "/orders")),
    ("pages/about.tsx", ("pages", "/about")),
    ("pages/api/orders.ts", None),
    ("pages/_app.tsx", None),
    ("pages/_document.tsx", None),
    ("pages/_error.tsx", None),
    ("pages/middleware.ts", None),
    ("app/middleware.ts", None),
    ("app/api/orders/route.ts", None),
    ("src/components/page.tsx", None),
    ("pages/about.test.tsx", None),
    ("pages/about.md", None),
    ("pages/café.tsx", None),
])
def test_page_template(path, want):
    assert graph_screens.page_template(path) == want
