# Propose how to run this use case

Your requirements at `{{DRAFT_REF}}` are drafted and not reviewed yet. Before the work goes on, the owner chooses how
much process this change needs. Propose it in the JSON file below. Use what you already read in the repository, and
look up what you still need. Do not edit the document.

## The three routes

- `one_turn`: one agent settles the open questions itself, writes the code and tests, and records its decisions. No
  design and no plan. The machine gates and one independent final review still run; there are no scenario checks.
- `final_review`: requirements, design and plan are written, then one agent codes at a time. The reviews in between
  are off; the final review and the scenario checks still run.
- `full`: every step is reviewed, the owner approves each step, and several agents may code in parallel.

## What to look at

Look into each point and write down what you found, with the files that show it. These are facts for the owner, not
scores: no single point decides the route.

- `change_scope`: which parts of the product must change, and which of them must change together?
- `database`: does the change only add something, or must stored rows, keys or constraints change?
- `access`: does a rule about who may see or do something change, and how many places must follow it?
- `existing_behavior`: which lists, counts or pages that people already use will behave differently?
- `concurrency`: does the use case need its own rule for simultaneous actions, or is the ordinary outcome fine (the
  last save wins, an existing constraint refuses the second)?
- `open_questions`: what would a wrong answer to a `human_required` question cost: a small edit later, or another data
  model or access rule? You have already settled the other questions.

A short request can reach far: look for every place that reads the same data or shows the same behavior.

## Choose the route

Weigh the whole picture. Which mistakes are likely in this use case, and would the checks a route still has catch them?
Too light costs rework after the code exists; too heavy costs hours of reviews and approvals that find nothing.
Recommend the route you would choose yourself. The owner reads your reasons and may decide otherwise.

## Examples

- Change the "Read more..." text on the article card: `one_turn`. One component, nothing else depends on the text.
- Disable the "Post Comment" button while the comment box is blank: `one_turn`. One page; the API already refuses it.
- Only the author may edit or delete an article: `final_review`. The API and the web change, with one clear rule.
- Save an article as a private draft: `full`. Every list, count, page and API must hide drafts, stored articles need a
  state, and two tabs can save or publish at once.
- User names must not differ only by letter case: `full`, although the request is one sentence. The user name is a key
  that articles and comments refer to, and stored names may already collide.

## The settings

Each route starts from these values; `-` means the route does not have the setting.

{{SETTINGS}}

List a setting in `changes` only when this use case needs another value than its route has, with the reason. Most
proposals need none.

## The file

- `signs`: all six points. `finding` is one or two sentences. `files` lists the existing repository files that show it, or
  `[]`.
- `why`: the mistakes that are likely here and what catches them on this route.
- `why_not_lighter`: what the next lighter route would miss; `null` for `one_turn`.
- `expected_files`: the files you expect to change or add, including existing tests that check a behavior this change
  replaces. Search for such tests; they are often not next to the code.
- `one_turn` allows at most {{MAX_FILES}} files that are not tests, and no file under `{{SCHEMA_ROOT}}`.

```json
{
  "signs": {
    "change_scope": {"finding": "...", "files": ["path/to/file.tsx"]},
    "database": {"finding": "...", "files": []},
    "access": {"finding": "...", "files": []},
    "existing_behavior": {"finding": "...", "files": []},
    "concurrency": {"finding": "...", "files": []},
    "open_questions": {"finding": "...", "files": []}
  },
  "expected_files": [{"path": "path/to/file.tsx", "new": false}, {"path": "path/to/file.test.tsx", "new": true}],
  "route": "...",
  "why": "...",
  "why_not_lighter": "...",
  "changes": [{"setting": "requirement_reviews", "value": 1, "why": "..."}]
}
```
