# Forge architecture

How a clinician's question becomes a checked answer, who owns each part, and where it stands.
Status as of 11 Nov 2026, branch `tyrone/merge-ui-adapter` (not yet merged to `main`).

## The flow

```mermaid
flowchart TD
    U["Clinician uploads data + dictionary"] --> P["Data checks<br/>sentinels, ranges, categories, outliers"]
    P -->|"asks before changing anything"| C{"Clinician confirms fixes"}
    C --> B["Data description (brief)<br/>what one row is, patient-level vs day-level columns,<br/>counting rules, optional paper notes"]
    Q["Clinician asks a question"] --> B
    subgraph checks["Two independent checks (never see each other's answer)"]
        direction TB
        S["SQL agent (writer)<br/>question → SQL<br/>+ up to 3 verified examples"] --> D["DuckDB runs the SQL<br/>read-only, safety check first"]
        K["Checker agent<br/>question → pandas code<br/>no examples"] --> X["Sandbox runs the code<br/>no files, no imports, time limit"]
    end
    B --> S
    B --> K
    D --> R{"Referee (plain code, no AI)<br/>same unit, groups, n and values?<br/>possible values?"}
    X --> R
    R -->|"agree"| A["Answer shown:<br/>'Checked by two independent methods'"]
    R -->|"two meanings"| L["Asks the clinician which one"]
    R -->|"disagree"| F["Value-free feedback<br/>(up to 2 retries)"]
    F --> checks
    R -->|"still disagree after 3 rounds"| N["'I couldn't verify this answer'<br/>no numbers; Rephrase / Send to data team"]
    A --> T["Thumbs up → example library<br/>Thumbs down → data team"]
    A & L & N --> H["Question history<br/>(weekly summary)"]
```

**What the AI never sees:** patient rows, cell values, or the other agent's answer. AI models only read the data description; code runs the actual numbers.

## Who owns what

| Part | Owner | Where | Status |
|---|---|---|---|
| Web app (upload, ask, results, charts) | Vincent; redesign by Ahmed | `securequery/` | ✅ built, redesign merged with the checked/can't-verify screens |
| Backend API | Vincent | `backend/api/` | ✅ built |
| SQL agent (writer) + SQL safety check | Vincent | `backend/sql_agent/` | ✅ built; now declares what it counted |
| Data checks + confirm screen | Tyrone (checks), Vincent (screen) | `forge/prep.py`, `ImportDatasetModal` | ✅ built; outlier flags added |
| Data description (brief) | Tyrone | `forge/brief.py`, `prefetched_context.py` | ✅ built |
| Checker agent, sandbox, referee, cross-check loop | Tyrone | `forge/`, `backend/verification/` | ✅ built, tested with fake AI only |
| Verified-example library, question history | Tyrone | `backend/sql_agent/examples.py`, `backend/verification/` | ✅ built, tested with fake AI only |
| Benchmarks (15 synthetic, 16 published numbers) and scoring | Ahmed (harness), Tyrone (backend score) | `benchmark*.csv`, `verification/score_backend.py` | ✅ synthetic 15/15; published set waits for real data |
| Second "LLM checker" / verification agent | Angelina, Andrew (name from the 6 Nov recording, please confirm) | separate repository | ❓ not on our GitHub, see open item 3 |
| Azure deployment, keys | Max (with Cathy) | Azure project `2026-hackathon` | ❌ not deployed |

## Corrections to what we said on 6 Nov

- **The writer and checker do not cooperate or share methods.** We built them to be independent on purpose: if they compared notes, they could agree on the same mistake. They only get a note on what kind of disagreement happened (for example "different units"), never the other's answer.
- **"Learning" means the verified-example library.** A clinician's thumbs-up on a checked answer saves the question and SQL; the SQL agent sees up to 3 related examples next time. The system does not write its own rules.
- **The data checks are plain code, not AI agents.** They flag odd values and ask the clinician; nothing changes without consent.

## Open items

1. **Real column names:** the real data identifies patients by `anonymized_id`; our code expects `patient_id`. This must be mapped before any real run (PLAN A4).
2. **Data version:** the published-numbers benchmark uses CarpeDiem v1.9.1 (704 patients). Confirm the lab's copy is the same version.
3. **One checker, not two:** we need the link to the separate LLM checker, then decide whether to merge it with `backend/verification/` or drop one.
4. **API use:** all testing so far uses fake AI. The first real run (synthetic benchmark, then published numbers in Azure) waits for approval.
5. **Access:** add Cathy (`Cloverbunny`) to the GitHub repository; deploy with Max so clinicians can try it.
