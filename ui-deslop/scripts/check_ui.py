#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["playwright>=1.40"]
# ///
"""Render a page, save desktop and mobile screenshots, and list likely UI problems.

Usage: uv run --script check_ui.py <file.html or URL> [--out DIR] [--wait MS]

Findings are leads to look at, not verdicts. Nothing is written to the project:
screenshots go to a new temp folder unless --out is given.
uv installs Playwright for Python. The browser is separate: the script uses Playwright's
Chromium, or an installed Chrome. To get Chromium: uvx playwright install chromium
"""
import argparse
import os
import sys
import tempfile

SIZES = (("desktop", 1440, 900), ("mobile", 390, 844))

PAGE_JS = r"""() => {
  const out = {};
  const add = (k, v) => { (out[k] = out[k] || new Set()).add(v); };
  const visible = e => { const r = e.getBoundingClientRect(); return r.width > 1 && r.height > 1 && getComputedStyle(e).visibility !== 'hidden'; };
  const name = e => { const c = typeof e.className === 'string' && e.className.trim() ? '.' + e.className.trim().split(/\s+/).join('.') : ''; const t = (e.innerText || '').trim().replace(/\s+/g, ' ').slice(0, 40); return e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + c + (t ? ` "${t}"` : ''); };
  // The canvas turns any CSS color format into RGBA numbers.
  const cx = Object.assign(document.createElement('canvas'), {width: 1, height: 1}).getContext('2d', {willReadFrequently: true});
  const rgba = c => { cx.clearRect(0, 0, 1, 1); cx.fillStyle = c; cx.fillRect(0, 0, 1, 1); const d = cx.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2], d[3] / 255]; };
  const over = (f, b) => [0, 1, 2].map(i => f[i] * f[3] + b[i] * (1 - f[3]));
  const lum = c => { const f = c.map(v => { v /= 255; return v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }); return .2126 * f[0] + .7152 * f[1] + .0722 * f[2]; };
  const backdrop = e => { const s = []; for (let n = e; n; n = n.parentElement) { const q = getComputedStyle(n); if (q.backgroundImage !== 'none') return null; const c = rgba(q.backgroundColor); if (c[3] > 0) s.push(c); if (c[3] === 1) break; } return s.reverse().reduce((b, c) => over(c, b), [255, 255, 255]); };
  const boxed = e => { const q = getComputedStyle(e); return ['Top', 'Right', 'Bottom', 'Left'].every(k => parseFloat(q['border' + k + 'Width']) > 0); };
  const control = 'a[href],button,input:not([type=hidden]),select,textarea';
  for (const e of document.querySelectorAll('body, body *')) {
    if (['SCRIPT', 'STYLE', 'OPTION'].includes(e.tagName) || !visible(e)) continue;
    const q = getComputedStyle(e);
    const text = [...e.childNodes].filter(n => n.nodeType === 3).map(n => n.data).join(' ').trim();
    if (q.backgroundImage.includes('gradient')) add('Gradient', name(e));
    if (q.animationIterationCount.includes('infinite') && q.animationName !== 'none') add('Endless animation', name(e));
    if (text && q.textTransform === 'uppercase') add('All caps', name(e));
    const l = parseFloat(q.borderLeftWidth);
    if (l >= 2 && l > parseFloat(q.borderRightWidth)) add('Accent border on the left', name(e));
    if (!e.matches(control) && boxed(e)) for (let p = e.parentElement; p && p !== document.body; p = p.parentElement) if (boxed(p)) { add('Box inside a box', name(e)); break; }
    if (/\p{Emoji_Presentation}|\uFE0F|\u2728/u.test(text)) add('Emoji', name(e));
    if (/\S\s[·|•]\s\S/.test(text)) add('Separator between words', name(e));
    if (text && !e.disabled && q.color !== 'rgba(0, 0, 0, 0)') {
      const b = backdrop(e);
      if (b) { const x = lum(over(rgba(q.color), b)), y = lum(b), r = (Math.max(x, y) + .05) / (Math.min(x, y) + .05), z = parseFloat(q.fontSize), need = z >= 24 || (z >= 18.66 && +q.fontWeight >= 700) ? 3 : 4.5; if (r < need) add('Low contrast', `${name(e)} is ${(Math.floor(r * 100) / 100).toFixed(2)}:1, needs ${need}:1`); }
    }
    if (e.matches(control)) {
      const ref = (e.getAttribute('aria-labelledby') || '').split(/\s+/).map(i => i && document.getElementById(i)?.textContent).join(' ');
      const alt = [...e.querySelectorAll('img[alt],svg title')].map(i => i.alt || i.textContent).join(' ');
      const n = [ref, e.getAttribute('aria-label'), e.innerText, e.labels && [...e.labels].map(i => i.innerText).join(' '), alt, e.title, ['submit', 'button', 'reset'].includes(e.type) ? e.value : ''].filter(Boolean).join(' ');
      if (!/[\p{L}\p{N}]/u.test(n)) add('Control with no name', e.outerHTML.slice(0, 90));
    } else if (e.onclick && !e.closest(control) && e.tabIndex < 0 && !e.querySelector(control)) add('Clickable but not reachable by keyboard', name(e));
  }
  const extra = document.documentElement.scrollWidth - document.documentElement.clientWidth;
  if (extra > 0) add('Scrolls sideways', `by ${extra}px`);
  return Object.fromEntries(Object.entries(out).map(([k, v]) => [k, [...v]]));
}"""

FOCUS_JS = r"""() => {
  const e = document.activeElement;
  if (!e || e === document.body) return null;
  if (e.dataset.checkUiSeen) return 'done';
  // Focus styling may sit on the control, a pseudo-element, or a wrapper such as a table row.
  const look = () => { let o = ''; for (let n = e, i = 0; n && i < 4; n = n.parentElement, i++) for (const p of [null, '::before', '::after']) { const q = getComputedStyle(n, p); o += [q.outlineStyle === 'none' ? '' : q.outlineStyle + q.outlineWidth + q.outlineColor, q.boxShadow, q.borderColor, q.backgroundColor, q.textDecorationLine].join() + '|'; } return o; };
  const on = look(); e.blur(); const off = look(); e.focus({focusVisible: true});
  e.dataset.checkUiSeen = '1';
  return on === off ? e.outerHTML.replace(' data-check-ui-seen="1"', '').slice(0, 90) : '';
}"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("page")
    ap.add_argument("--out")
    ap.add_argument("--wait", type=int, default=500, help="milliseconds to wait after load")
    a = ap.parse_args()
    url = a.page
    if "://" not in url:
        if not os.path.isfile(url):
            sys.exit(f"No such file: {url}")
        url = "file://" + os.path.abspath(url)
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        sys.exit("Playwright isn't installed. Run this script with: uv run --script")
    out = a.out or tempfile.mkdtemp(prefix="check-ui-")
    os.makedirs(out, exist_ok=True)
    with sync_playwright() as p:
        browser = None
        seen = {}
        for options in ({}, {"channel": "chrome"}):
            try:
                browser = p.chromium.launch(**options)
                break
            except Exception as error:
                problem = str(error).splitlines()[0]
        if browser is None:
            sys.exit(f"Couldn't start a browser: {problem}\nTo install one: uvx playwright install chromium")
        for label, width, height in SIZES:
            page = browser.new_page(viewport={"width": width, "height": height})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(url, wait_until="load")
            page.wait_for_timeout(a.wait)
            shot = os.path.join(out, f"{label}.png")
            page.screenshot(path=shot, full_page=True)
            found = page.evaluate(PAGE_JS)
            if errors:
                found["Script error"] = errors
            if label == "desktop":
                missing = []
                for _ in range(60):
                    page.keyboard.press("Tab")
                    result = page.evaluate(FOCUS_JS)
                    if result is None or result == "done":
                        break
                    if result:
                        missing.append(result)
                if missing:
                    found["No visible focus"] = missing
            print(f"\n{label} {width}x{height}: {shot}")
            if not found:
                print("  Nothing flagged. Look at the screenshot: layout and wording aren't checked.")
            if label != "desktop":
                fresh = {k: [i for i in v if i not in seen.get(k, [])] for k, v in found.items()}
                if found:
                    print("  Desktop findings that also apply here aren't repeated.")
                found = {k: v for k, v in fresh.items() if v}
            seen = seen or found
            for kind, items in found.items():
                print(f"  {kind} ({len(items)})")
                for item in items[:6]:
                    print(f"    {item}")
                if len(items) > 6:
                    print(f"    and {len(items) - 6} more")
            page.close()
        browser.close()


if __name__ == "__main__":
    main()
