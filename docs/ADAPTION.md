# Adaption Labs integration: Sentinel learns from its own incidents

**Pitch in one line:** *Sentinel turns every verified incident into training data. Adaption Labs expands that
data into a full "Sentinel-Incidents" dataset and trains a small, cheap "Sentinel-RCA" model, which plugs into
Sentinel's AI chain next to Gemini. Our evaluation script compares Gemini, Sentinel-RCA and plain rules.*

```mermaid
flowchart LR
  S[Sentinel incidents\nSQLite, verified fixes] -->|adaption_export.py| D[Sentinel-Incidents\nprompt / completion JSONL]
  D -->|upload| A[Adaption Adaptive Data\nevaluate · adapt · augment]
  A -->|AutoScientist| M[Sentinel-RCA model]
  M -->|chat completions| C[Sentinel AI chain\nGemini → Sentinel-RCA → rules]
  A -->|held-out test| E[adaption_eval.py\naccuracy table]
```

## What was added (all optional, nothing changes unless you set the new .env values)

| File | What it does |
|---|---|
| `sentinel-core/adaption_export.py` | Exports verified incidents as `prompt` (the exact prompt Sentinel sends its AI) + `completion` (JSON answer whose fix was **verified** to work). Adds 34 templated seed rows covering all 7 failure types. Writes JSONL + CSV, a stratified train/test split and the "invent" seed description. Can upload / augment / invent / download through the Adaption SDK (paid steps only estimate unless you add `--yes`) |
| `sentinel-core/adaption_eval.py` | Runs rules, Gemini and Sentinel-RCA on the held-out test set and writes `exports/eval_results.md` (table for the slides) |
| `sentinel-core/ai.py` | New optional **Sentinel-RCA** step: any OpenAI-compatible chat completions endpoint, by default Adaption's. Chain order set by `AI_ORDER` |
| `sentinel-core/config.py` | New settings; Gemini fallback is now `gemini-3.5-flash-lite` (2.5 models return 404 for new keys) |
| `sentinel-core/monitor.py` | `GET /api/adaption/dataset.jsonl` downloads the dataset straight from the running Sentinel (works on the cloud VM) |

## Step 1: build the dataset (2 minutes)

Run a few demo scenarios first (each verified fix = one real training row). Then in `sentinel-core`:

```powershell
pip install -r requirements.txt        # adds the "adaption" SDK
python adaption_export.py
```

Output in `sentinel-core\exports\`:

- `sentinel_incidents.jsonl` / `.csv`: all rows
- `sentinel_incidents_train.jsonl` / `.csv`: upload this one to Adaption
- `sentinel_incidents_test.jsonl`: held-out rows for the evaluation (do **not** upload)
- `adaption_seed_prompt.txt`: description for Adaption's "invent a dataset"

Columns: `prompt`, `completion` (JSON), plus `incident_id, service, failure_type, action, outcome, label_source
(real-incident | template), ai_source`.

## Step 2: Adaption web app (click by click)

1. Sign in at https://adaptionlabs.ai/app (no API key needed in the app).
2. **Create dataset → upload a local file** → choose `exports\sentinel_incidents_train.csv` (CSV, JSON, JSONL and Parquet are accepted).
3. **Select columns:** `prompt` → **Prompt**, `completion` → **Completion**. Leave the other columns unmapped (or map
   `failure_type` and `service` as **Context** if you want the model to see them).
4. **Data Evaluation:** note the letter grade, quality score and detected domain. Screenshot it for the slides ("baseline").
5. **Recipes:** keep **Prompt Deduplication** and **Hallucination Mitigation**. Turn **off** Prompt Rephrasing
   (our prompts are machine-generated and must keep their exact format).
6. **Blueprint:** answer **Yes** to "add brand guidelines or global constraints" and paste:
   `Completions must be a single JSON object with keys summary, root_cause, root_cause_service, evidence,
   confidence, severity, recommended_action, action_reason, alternative_action, risky, jarvis_line.
   recommended_action is one of restart, recreate, scale, rollback, none. Evidence must be copied from the prompt.
   Heal only the root service.`
7. **Summary:** use **Reduce Rows** if needed, check the credit cost against your 1000 credits, then launch.
8. When the job completes, open the **View** tab and compare source vs. adapted rows and the new quality score.
9. **Expand:** use **Augment** to add rows similar to ours (start with 200-300 and check the cost first).
10. **Visualize** (the tab in your link `?tab=visualize`): ask plain-language questions about the dataset, for example
    "How many rows per failure_type?", "Which action is most common per service?", "Show confidence by severity".
    Use these charts on the "AI & data" slide. *(This tab is not described in Adaption's public docs, so the exact
    buttons are unverified.)*
11. **AutoScientist:** start a run on the adapted dataset (instruction training, prompt/completion). It reports a
    **best win rate** and lets you download the best checkpoint. Check the cost screen before launching.

## Step 2 (alternative): same thing from the command line

Put the key in `.env` (Adaption app → Settings → API keys, starts with `pt_live_`):

```
ADAPTION_API_KEY=pt_live_...
```

```powershell
python adaption_export.py --upload                     # upload + set prompt/completion mapping, shows the Adaptive Data cost
python adaption_export.py --upload --yes               # same, and runs Adaptive Data (spends credits)
python adaption_export.py --adapt --dataset-id <id> --yes   # map columns + adapt a dataset you already uploaded
python adaption_export.py --augment 300 --dataset-id <id>            # shows the credit estimate only
python adaption_export.py --augment 300 --dataset-id <id> --yes      # runs it (spends credits)
python adaption_export.py --invent 200                               # estimate for inventing 200 rows from the seed description
python adaption_export.py --download <new_id>                        # saves exports\adaption_<id>.jsonl
python adaption_export.py --upload --raw               # AutoScientist-only upload (skips Adaptive Data)
```

**Why "Prompt length 0 words" happened:** the first version uploaded with `processing_mode="raw"`. Raw mode is
Adaption's AutoScientist-only path: it skips Adaptive Data, and Adaption's quality evaluation runs *after an
adaptation run*, so the Measure numbers stay empty. Now `--upload` does a normal upload and sets the column
mapping in the `adapt` call (`column_mapping={"prompt": "prompt", "completion": "completion"}`), with Prompt
Rephrasing off, deduplication on, and the JSON blueprint. After the run the script prints the quality grade
before → after. Upload a new copy this way; Adaption's docs say not to call `adapt` on a raw dataset.

AutoScientist from Python (verified against SDK 0.20.0; it starts a paid run straight away):

```python
from adaption import Adaption
c = Adaption()   # reads ADAPTION_API_KEY
run = c.autoscientist.create(dataset_id="<adapted id>", training_method="instruction",
                             data_format="instruction", augmentation_domain_rows=500, augmentation_general_rows=200)
run = c.autoscientist.wait_for_completion(run.id)
print(run.status, run.best_win_rate)
```

## Step 3: plug Sentinel-RCA into Sentinel

Add to `.env` and restart Sentinel:

```
ADAPTION_API_KEY=pt_live_...
SENTINEL_RCA_MODEL=<model id>          # a model id from Adaption's model list (see below)
# SENTINEL_RCA_URL defaults to https://api.prod.adaptionlabs.ai/api/v1/chat/completions
AI_ORDER=gemini,rca                    # Gemini first, Sentinel-RCA if Gemini fails. Use rca,gemini to put Adaption first
```

List the model ids your key can use:

```powershell
python -c "from adaption import Adaption; [print(m.id) for m in Adaption().models.list().data]"
```

The dashboard header then shows `Gemini · gemini-3.5-flash-lite → Sentinel-RCA <model>`. Incidents diagnosed by it
show the source `sentinel-rca (<model>)`, and its tokens appear in the Cost panel.

**Your own fine-tuned checkpoint:** AutoScientist gives you a checkpoint download. If it appears in the model list
above, use that id. Otherwise serve it with any OpenAI-compatible server (vLLM, Ollama, LM Studio) and set
`SENTINEL_RCA_URL=http://<host>:<port>/v1/chat/completions` and `SENTINEL_RCA_MODEL=<name>`. Serving needs a GPU
machine, not the e2-medium VM.

## Step 4: evaluation table for the slides

```powershell
python adaption_eval.py                                 # held-out test set, every configured AI
python adaption_eval.py --data exports\adaption_<id>.jsonl --limit 40   # on Adaption's expanded data
```

Writes `exports\eval_results.md`, for example:

| Model | Valid JSON | Correct action | Correct root service | Allowed action | Evidence grounded | Avg latency |
|---|---|---|---|---|---|---|
| Rules only (no AI) | … | … | … | … | n/a | … |
| Gemini (gemini-3.5-flash-lite) | … | … | … | … | … | … |
| Sentinel-RCA (…) | … | … | … | … | … | … |

Be honest on the slide: the rules see their own failure-type guess inside the prompt, so on templated rows they
score near 100 % on "correct action". The AI models add explanation, evidence and cases the rules get wrong.

## Pitch lines for the judges

- "Every incident Sentinel fixes and verifies becomes a labelled training example. The label isn't what the AI
  said, it's **what actually worked**."
- "Adaption Labs graded our dataset, cleaned it and expanded it from a few dozen incidents to hundreds, covering all
  seven failure types."
- "AutoScientist trained Sentinel-RCA, a small model that speaks our exact JSON format and plugs into the AI chain
  next to Gemini. If one provider is down, operations continue."
- "We measure it: valid JSON, correct action, correct root service, grounded evidence, latency, on held-out incidents."
- "Cost: a small specialised model plus the knowledge base means fewer and cheaper calls to large models."

## What is verified and what isn't

| Item | Status |
|---|---|
| SDK methods `upload_file(...)`, `adapt(column_mapping, recipe_specification, brand_controls, estimate)`, `get_status`, `wait_for_evaluation`, `augment(similar_rows, estimate)`, `invent(dataset_prompt, rows, training_type, estimate)`, `wait_for_completion`, `download(file_format="jsonl")`, `autoscientist.create(...)` | Checked against the installed `adaption` 0.20.0 package and the Adaption docs |
| Chat completions endpoint `POST https://api.prod.adaptionlabs.ai/api/v1/chat/completions`, Bearer key, OpenAI-style body | From Adaption's API reference. Sentinel's code was tested against a local stand-in server, **not** the real Adaption API (no key here) |
| Upload formats CSV / JSON / JSONL / Parquet, column roles Prompt / Context / Completion | From Adaption docs |
| Whether an AutoScientist model shows up in the model list for chat completions | **Unverified**: check the model list after training |
| Visualize tab buttons | **Unverified**: not in the public docs |
| Credit costs | Always run the estimate first (`--augment` / `--invent` without `--yes`, or the Summary screen in the app) |
