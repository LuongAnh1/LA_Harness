# Propose how to run this use case

Your requirements at `{{DRAFT_REF}}` are drafted and not reviewed yet. Before the work goes on, the owner chooses how
much process this change needs. Propose it in the JSON file below. Use what you already read in the repository, and
look up what you still need. Do not edit the document.

## The three routes

- `one_turn`: one agent settles the open questions itself, writes the code and tests, and records its decisions. No
  design and no plan. The machine gates and one independent final review still run.
- `final_review`: requirements, design and plan are written, then one agent codes at a time. The reviews in between
  are off; the final review and the scenario checks still run.
- `full`: every step is reviewed, the owner approves each step, and several agents may code in parallel.

A lighter route is faster, but a wrong requirement or design is found late or not at all. When you hesitate between
two routes, take the heavier one.

## The signs

Give each sign the level of the column that fits. The heaviest sign decides the route.

| Sign | `one_turn` | `final_review` | `full` |
| --- | --- | --- | --- |
| `change_scope` | a few files of one package | the API and the web | many shared parts |
| `database` | no change | a new field; stored rows stay valid as they are | stored rows, keys or constraints change |
| `access` | who may see or do something stays the same | one clear rule | a rule every page and every API must follow |
| `existing_behavior` | stays, apart from the one thing asked for | changes in one place | changes many lists or counts |
| `concurrency` | nothing to consider | nothing to consider | simultaneous actions change the outcome |
| `open_questions` | none, or a wrong choice is easy to change later | a few | many that depend on each other |

Judge the change the use case needs, not the length of its text: a short request can reach far. Before you call
`database`, `access` or `existing_behavior` light, look for every place that reads the same data or shows the same
behavior.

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

- `signs`: all six. `why` is one sentence. `files` lists the existing repository files that show it; it may be empty
  for a `one_turn` level and for `open_questions`.
- `expected_files`: the files you expect to change or add, including existing tests that check a behavior this change
  replaces. Search for such tests; they are often not next to the code.
- `one_turn` allows at most {{MAX_FILES}} files that are not tests, and no file under `{{SCHEMA_ROOT}}`.

```json
{
  "signs": {
    "change_scope": {"level": "one_turn", "why": "...", "files": ["path/to/file.tsx"]},
    "database": {"level": "one_turn", "why": "...", "files": []},
    "access": {"level": "one_turn", "why": "...", "files": []},
    "existing_behavior": {"level": "one_turn", "why": "...", "files": []},
    "concurrency": {"level": "one_turn", "why": "...", "files": []},
    "open_questions": {"level": "one_turn", "why": "...", "files": []}
  },
  "expected_files": [{"path": "path/to/file.tsx", "new": false}, {"path": "path/to/file.test.tsx", "new": true}],
  "route": "one_turn",
  "why": "...",
  "changes": [{"setting": "requirement_reviews", "value": 1, "why": "..."}]
}
```
