"""Self-healing element resolution.

Ladder (cheapest first):
  1. stored selectors        - pure Playwright, 0 tokens
  2. role + accessible name  - Playwright get_by_role, 0 tokens
  3. fuzzy attribute match   - difflib over candidate metadata, 0 tokens
  4. AI fallback (optional)  - Claude picks from top-K scoped candidates
Every heal is verified (tag/visibility) before it is trusted, then written
back to the repo with provenance.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

from .repo import ObjectSpec

FUZZY_THRESHOLD = 0.55

_CANDIDATE_JS = """
() => {
  const sel = 'input, button, a, select, textarea, [role], label, h1, h2, h3, [data-testid]';
  return Array.from(document.querySelectorAll(sel)).slice(0, 150).map((el, i) => {
    const labFor = el.id ? document.querySelector(`label[for="${el.id}"]`) : null;
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute('type') || '').toLowerCase();
    // Never capture a text-bearing field's live VALUE: it may be a password or
    // PII, and an element's identity comes from its label/name/placeholder, not
    // its contents. Buttons/links/headings expose their label via innerText;
    // submit/button inputs expose theirs via the value attribute.
    const labelFromValue = tag === 'input' && (type === 'submit' || type === 'button');
    const text = (el.innerText || (labelFromValue ? el.value : '') || '').trim().slice(0, 80);
    let html = el.outerHTML.slice(0, 300);
    if (tag === 'input' || tag === 'textarea') {
      html = html.replace(/value="[^"]*"/i, 'value="[redacted]"');  // defense in depth
    }
    return {
      idx: i,
      tag: tag,
      type: el.getAttribute('type') || '',
      id: el.id || '',
      name: el.getAttribute('name') || '',
      testid: el.getAttribute('data-testid') || '',
      placeholder: el.getAttribute('placeholder') || '',
      aria: el.getAttribute('aria-label') || '',
      label: labFor ? labFor.innerText.trim() : '',
      text: text,
      html: html,
    };
  });
}
"""


@dataclass
class Resolution:
    locator: object          # playwright Locator
    rung: str                # which ladder rung resolved it
    healed: bool
    new_selector: str | None = None


def _visible_unique(page, selector: str):
    try:
        loc = page.locator(selector)
        if loc.count() == 1 and loc.first.is_visible():
            return loc.first
    except Exception:
        pass
    return None


def _candidate_selector(c: dict) -> str | None:
    """Build the most stable selector available for a scraped candidate."""
    if c.get("testid"):
        return f'[data-testid="{c["testid"]}"]'
    if c.get("id"):
        return f'#{c["id"]}'
    if c.get("name"):
        return f'{c["tag"]}[name="{c["name"]}"]'
    if c.get("placeholder"):
        return f'{c["tag"]}[placeholder="{c["placeholder"]}"]'
    return None


def _score(spec: ObjectSpec, c: dict) -> float:
    """Fuzzy similarity between the spec's identity and a candidate's metadata."""
    wants = " ".join(x for x in [spec.name, spec.text_hint, spec.key.replace("_", " ")] if x).lower()
    fields = [c.get("label"), c.get("aria"), c.get("placeholder"), c.get("text"),
              c.get("id"), c.get("name"), c.get("testid")]
    best = 0.0
    for f in fields:
        if not f:
            continue
        r = difflib.SequenceMatcher(None, wants, str(f).lower()).ratio()
        best = max(best, r)
    if spec.tag and c.get("tag") == spec.tag:
        best += 0.15
    if spec.role == "button" and (c.get("tag") == "button" or c.get("type") in ("submit", "button")):
        best += 0.1
    return best


def _verify(spec: ObjectSpec, c: dict) -> bool:
    """Post-heal invariant check so healing never silently grabs the wrong thing."""
    if spec.tag and c.get("tag") != spec.tag:
        return False
    return True


def resolve(page, spec: ObjectSpec, ai_client=None, metrics=None) -> Resolution:
    # Rung 1: stored selector ladder (deterministic, free)
    for sel in spec.selectors:
        loc = _visible_unique(page, sel)
        if loc is not None:
            return Resolution(locator=loc, rung="selector", healed=False)

    # Rung 2: role + accessible name (deterministic, free)
    if spec.role and spec.name:
        try:
            loc = page.get_by_role(spec.role, name=re.compile(re.escape(spec.name), re.I))
            if loc.count() == 1 and loc.first.is_visible():
                return Resolution(locator=loc.first, rung="role+name", healed=True,
                                  new_selector=None)
        except Exception:
            pass

    # Collect candidates once for rungs 3 and 4
    candidates = page.evaluate(_CANDIDATE_JS)

    # Rung 3: fuzzy metadata match (deterministic, free)
    scored = sorted(candidates, key=lambda c: _score(spec, c), reverse=True)
    if scored and _score(spec, scored[0]) >= FUZZY_THRESHOLD and _verify(spec, scored[0]):
        sel = _candidate_selector(scored[0])
        if sel:
            loc = _visible_unique(page, sel)
            if loc is not None:
                return Resolution(locator=loc, rung="fuzzy", healed=True, new_selector=sel)

    # Rung 4: AI fallback - scoped to top-K candidates, not the whole page
    if ai_client is not None:
        from .mapper import ai_pick_candidate  # lazy import; anthropic optional
        pick = ai_pick_candidate(ai_client, spec, scored[:10], metrics=metrics)
        if pick is not None and _verify(spec, pick):
            sel = _candidate_selector(pick)
            if sel:
                loc = _visible_unique(page, sel)
                if loc is not None:
                    return Resolution(locator=loc, rung="ai", healed=True, new_selector=sel)

    raise LookupError(
        f"maponce: could not resolve object '{spec.key}' "
        f"(tried {len(spec.selectors)} stored selectors + healing ladder)"
    )
