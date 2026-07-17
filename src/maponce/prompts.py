"""Claude prompts and schemas. System prompts are stable strings so they can be
prompt-cached (cache_control) across calls; volatile page content goes in the
user message after the cache breakpoint."""

MAP_SYSTEM = (
    "You are MapOnce, a senior test-automation engineer building a page-object "
    "repository for Playwright. You are given a digest of a web page's interactive "
    "elements. Produce a concise object repository: one entry per element a user "
    "would interact with in a real workflow (inputs, buttons, key links, banners "
    "used for assertions). Keys are short snake_case names describing the element's "
    "purpose. Prefer stable selectors in this order: data-testid, id, name "
    "attribute, placeholder. Include the accessible role and name so the runtime "
    "can self-heal when selectors rot. Do not invent elements that are not in the "
    "digest."
)

HEAL_SYSTEM = (
    "You are MapOnce's healing assistant. A stored page object no longer resolves. "
    "You are given the object's identity (key, role, accessible name, text hint) "
    "and a shortlist of candidate elements scraped from the live page. Pick the "
    "candidate that is the same logical element, or none if no candidate matches. "
    "Be conservative: a wrong pick is worse than no pick."
)

MAP_SCHEMA = {
    "type": "object",
    "properties": {
        "objects": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "key": {"type": "string"},
                    "role": {"type": "string"},
                    "name": {"type": "string"},
                    "tag": {"type": "string"},
                    "selectors": {"type": "array", "items": {"type": "string"}},
                    "text_hint": {"type": "string"},
                },
                "required": ["key", "role", "name", "tag", "selectors", "text_hint"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["objects"],
    "additionalProperties": False,
}

HEAL_SCHEMA = {
    "type": "object",
    "properties": {
        "candidate_idx": {
            "type": ["integer", "null"],
            "description": "idx of the matching candidate, or null if none match",
        },
        "reason": {"type": "string"},
    },
    "required": ["candidate_idx", "reason"],
    "additionalProperties": False,
}
