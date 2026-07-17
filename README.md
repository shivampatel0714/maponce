# maponce

**AI-built, self-healing page object repositories for Playwright — map once, replay forever.**

AI browser agents re-derive *"where is the submit button?"* on every single run. Each step
ships an accessibility tree or screenshot to the model (5–50K tokens on a real page), so a
20-step workflow can burn six figures of tokens **per run** — plus seconds of LLM latency per
step, plus non-determinism.

`maponce` inverts that: **AI pays tokens once** (initial mapping, or when a selector breaks),
**deterministic Playwright replays for free forever.**

```
map (AI or heuristic, once)          run (every time)
┌──────────────────────────┐        ┌────────────────────────────────┐
│ page ──► object repo     │  ───►  │ repo ──► Playwright locators   │
│         (YAML, versioned)│        │  0 tokens, ms latency,         │
└──────────────────────────┘        │  deterministic & auditable     │
                                    └───────────┬────────────────────┘
                                                │ selector broke?
                                    ┌───────────▼────────────────────┐
                                    │ healing ladder                 │
                                    │ 1. stored selectors      free  │
                                    │ 2. role + accessible name free │
                                    │ 3. fuzzy metadata match  free  │
                                    │ 4. Claude, top-K scoped  ~1-2K │
                                    │    candidates only      tokens │
                                    │ verify → promote → provenance  │
                                    └────────────────────────────────┘
```

## Why this architecture

| | AI agent per run | maponce |
|---|---|---|
| Tokens per 20-step run | ~100K–500K (est.*) | **0** steady-state |
| Latency per step | seconds (LLM round-trip) | milliseconds |
| Determinism | low — same flow may diverge | high — same run, same result |
| On UI change | re-reasons every run, forever | heals **once**, writes it back |
| Auditability | prompt logs | YAML diff + per-heal provenance |

\* Estimate assumes ~12K tokens per AI-driven browser step (accessibility tree + reasoning).
Configure your own baseline with `MAPONCE_BASELINE_TOKENS`; the `stats` command reports
`est_tokens_avoided` using that documented assumption — order-of-magnitude honesty, not
false precision.

The same idea powers UiPath object repositories, Healenium's self-healing selectors, and
action-caching in tools like Stagehand. `maponce` is the lightweight, Playwright-native,
YAML-diffable version — built on a principle I apply everywhere: **use LLMs at build time,
keep the production runtime deterministic and auditable.**

## Quickstart

```bash
pip install -e ".[ai,dev]"     # or plain `pip install -e .` for the 0-token core
playwright install chromium
```

**60-second demo** (bundled site, no API key needed — v2 is a "redesign" that renames every
id and drops every data-testid the v1 repo depends on):

```bash
cd examples

# 1. Map v1 into an object repository (heuristic backend, 0 tokens)
maponce map "file:///$(pwd)/demo_site/v1/index.html" -o repo.yaml

# 2. Replay on v1 — every step hits the stored-selector rung. 0 tokens.
maponce run login_flow.yaml -r repo.yaml

# 3. Point the SAME repo at v2 — selectors are all broken; watch them heal
#    through the free rungs, pass the flow, and write the fixes back.
maponce run login_flow.yaml -r repo.yaml --base "file:///$(pwd)/demo_site/v2/index.html"

# 4. Token economics
maponce stats
```

With an Anthropic API key (`export ANTHROPIC_API_KEY=...`):

```bash
maponce map <url> -o repo.yaml --ai   # Claude curates the repo (claude-opus-4-8)
maponce run flow.yaml -r repo.yaml    # AI rung available as the last-resort healer
```

## The healing ladder

1. **Stored selectors** — the ordered ladder in the repo, most stable first
   (`data-testid` → `id` → `name` → `placeholder`). Pure Playwright.
2. **Role + accessible name** — `get_by_role("textbox", name="Username")`. Survives most
   redesigns because labels outlive markup.
3. **Fuzzy metadata match** — `difflib` similarity over candidate labels/aria/placeholder/
   id/text, with tag/role verification so healing never silently grabs the wrong element.
4. **AI fallback** — only now does Claude get involved, and only with the **top-K scoped
   candidates** (hundreds of tokens), never the whole page. Conservative by prompt: a wrong
   pick is worse than no pick.

Every heal is **verified** (tag/role invariants), **promoted** (the new selector is written
to the front of the ladder), and **recorded** (`provenance.heals[]` with timestamp and rung)
— so the repo is a reviewable artifact, not hidden state. Rungs 2–3 heal without promoting a
selector; they're free at runtime, and the YAML diff still shows the heal event.

## Object repository format

```yaml
version: 1
base_url: https://app.example.com
objects:
  username:
    role: textbox
    name: Username
    tag: input
    selectors:            # ordered ladder, most stable first
      - '#username'
    text_hint: Username
    provenance:
      created_by: heuristic          # or: ai (model recorded)
      heals:
        - {at: '2026-07-14T22:11:04+00:00', rung: fuzzy, selector: '#user-email'}
      last_verified: '2026-07-14T22:11:04+00:00'
```

## Anthropic API usage

The AI layer follows current Claude API best practice:

- `claude-opus-4-8` (override with `MAPONCE_MODEL`)
- **Prompt caching** — stable system prompts carry `cache_control`; the volatile DOM digest
  rides in the user turn after the cache breakpoint
- **Structured outputs** — `output_config.format` with a JSON schema; no brittle parsing
- **Adaptive thinking** for the mapping/healing judgment
- Scoped context — healing sends the top-K candidate shortlist, not the page

## Honest limitations

- Low cache-hit workloads (run-once flows on fast-changing pages) live in the AI rung and
  save little — this tool shines on **stable, repeated** workflows.
- Canvas-rendered or aggressively randomized DOMs rot faster than healing keeps up.
- Anti-bot walls are out of scope.
- The repo itself is an artifact to maintain (that's also the point: it's *reviewable*).

## Transparency

Built AI-assisted (Claude Code) — fitting, since AI-assisted engineering with a
deterministic, auditable runtime is exactly what this project argues for. Every line was
reviewed, and the demo + tests run without any AI in the loop.

## License

MIT
