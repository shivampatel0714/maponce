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

# --------------------------------------------------------------------------- #
# Record mode: Claude drives the browser once to author a replayable flow.
# --------------------------------------------------------------------------- #

RECORD_SYSTEM = (
    "You are MapOnce Recorder. Accomplish the user's goal on a web page by "
    "driving a real browser ONE action at a time, so the actions can be saved "
    "and replayed deterministically later.\n\n"
    "You are given the goal and a digest of the page's interactive elements "
    "(tag, role, accessible name/label, placeholder, visible text). Choose the "
    "next single action toward the goal and call the matching tool. Identify "
    "every element by its accessible ROLE and NAME (its visible label), never by "
    "guessing CSS - the recording later self-heals on role+name when the markup "
    "changes.\n\n"
    "Rules:\n"
    "- Take the FEWEST robust steps that achieve the goal.\n"
    "- For password or other secret fields, call fill with is_secret=true and DO "
    "NOT supply a value. The real value is injected locally and is never shown to "
    "you.\n"
    "- Actions that change the page (click, navigate) return a fresh digest in "
    "the tool result; use it to choose the next step.\n"
    "- After a meaningful milestone, call assert_text on a concrete outcome so "
    "the replay can verify success.\n"
    "- If an element you need is not in the digest, call observe to re-scan "
    "before giving up.\n"
    "- When the goal is achieved, call finish with a one-line summary."
)

_OBJECT_PROPS = {
    "object_key": {"type": "string",
                   "description": "short snake_case name for this element, e.g. username"},
    "role": {"type": "string",
             "description": "accessible role: textbox, button, link, combobox, ..."},
    "name": {"type": "string",
             "description": "the element's visible label / accessible name"},
}

RECORD_TOOLS = [
    {
        "name": "navigate",
        "description": "Load a URL in the browser.",
        "input_schema": {
            "type": "object",
            "properties": {"url": {"type": "string"}},
            "required": ["url"],
        },
    },
    {
        "name": "fill",
        "description": ("Type text into an input/textarea identified by its role "
                        "and accessible name. For secrets set is_secret=true and "
                        "omit value - the value is injected locally, never shown "
                        "to you."),
        "input_schema": {
            "type": "object",
            "properties": {
                **_OBJECT_PROPS,
                "value": {"type": "string", "description": "text to type (omit if is_secret)"},
                "is_secret": {"type": "boolean",
                              "description": "true for passwords/secrets"},
            },
            "required": ["object_key", "role", "name"],
        },
    },
    {
        "name": "click",
        "description": "Click a button or link identified by its role and accessible name.",
        "input_schema": {
            "type": "object",
            "properties": dict(_OBJECT_PROPS),
            "required": ["object_key", "role", "name"],
        },
    },
    {
        "name": "assert_text",
        "description": "Verify that an element (by role+name) contains expected text.",
        "input_schema": {
            "type": "object",
            "properties": {
                **_OBJECT_PROPS,
                "contains": {"type": "string", "description": "text expected to appear"},
            },
            "required": ["object_key", "role", "name", "contains"],
        },
    },
    {
        "name": "observe",
        "description": "Re-scan and return the current page's interactive elements.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "finish",
        "description": "Signal that the goal is complete.",
        "input_schema": {
            "type": "object",
            "properties": {"summary": {"type": "string"}},
            "required": ["summary"],
        },
    },
]
