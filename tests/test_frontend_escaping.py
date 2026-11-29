"""Source-supplied URLs must not be able to break out of the markup they land in.

GHSA-gqxx-2fh9-9hh8: a poster URL from the source went into ``<img src="...">``
unescaped, and ``encodeURI`` inside ``url('...')`` left the single quote alone.
The source - or whoever controls the configured domain - could run script in
the panel user's session.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"

POC = 'https://x.invalid/a.jpg" onerror="alert(document.domain)'
CSS_POC = "https://x.invalid/a.jpg');background:url('https://evil.invalid/x"


def _run_core(expr: str) -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    core = (STATIC / "core.js").read_text(encoding="utf-8")
    # Pull the two pure helpers out of core.js rather than loading the whole
    # file, which expects a DOM.
    src = []
    for name in ("escapeHtml", "cssUrl"):
        m = re.search(rf"^function {name}\(.*?^}}", core, re.S | re.M)
        assert m, f"{name} not found in core.js"
        src.append(m.group(0))
    script = "\n".join(src) + f"\nprocess.stdout.write(JSON.stringify({expr}));"
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def test_escape_html_covers_both_quote_styles():
    out = _run_core(f"escapeHtml({json.dumps(POC + chr(39))})")
    assert '"' not in out and "'" not in out
    assert "&quot;" in out and "&#39;" in out


def test_css_url_cannot_be_closed_from_inside():
    out = _run_core(f"cssUrl({json.dumps(CSS_POC)})")
    inner = out[len('url("'):-len('")')]
    assert out.startswith('url("') and out.endswith('")')
    for ch in "'\"()\\":
        assert ch not in inner, out


def test_no_url_is_interpolated_raw_into_a_css_url():
    offenders = []
    for path in STATIC.glob("*.js"):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            # cssUrl's own return line is the one place allowed to build it.
            if re.search(r"url\(['\"]?\$\{", line) and "${safe}" not in line:
                offenders.append(f"{path.name}:{n}: {line.strip()}")
    assert not offenders, "use cssUrl():\n" + "\n".join(offenders)


def test_poster_img_src_is_escaped():
    js = (STATIC / "page-search.js").read_text(encoding="utf-8")
    assert '<img src="${posterUrl}"' not in js
    assert '<img src="${escapeHtml(posterUrl)}"' in js
