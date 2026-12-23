# trAIn

A local dashboard for your Garmin data. It has charts, AI insights and a chat that can drill into them.
Claude runs through your logged-in **Claude Code** CLI (`claude -p`), so usage counts toward your Claude plan
and you don't need an API key.

- **Charts** use your Garmin history, stored locally in `data/health.db`.
- **Insights** use that history too, and can check your claude.ai **Strava connector** for things like best
  efforts and zones.
- **Chat** can query that database, draw charts inline, and use your claude.ai **Strava connector** for
  Strava-only detail (segments, kudos, Relative Effort, gear). Strava is only reached through that connector,
  because Strava's API policy bans AI use of API data. Strava data isn't stored, apart from any figures
  quoted in saved insight reports.
- **Training plan:** paste the link to a Claude Docs doc holding your plan into the Status menu, and insights
  and chat read it live through your claude.ai Claude Docs connector to compare it with what you actually did.
  Claude can only read the plan: every other Claude Docs tool is blocked.

![Overview tab with insights, training readiness and weekly training time](docs/screenshots/dashboard.png)

The dashboard is split into Overview, Training, Recovery, Progress and Activities tabs:

![Switching between the dashboard tabs](docs/screenshots/tabs.gif)

Click an activity to open it, with its route, heart rate zones, weather and laps:

![Activity detail with route map, heart rate zones and laps](docs/screenshots/activity.png)

_Screenshots use generated demo data._

## Setup

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
claude            # then /login, if Claude Code isn't logged in
```

## Get data in (pick one)

```bash
python -m app.seed                 # demo data, to try the UI (remove with: python -m app.seed --clear)
```

- **Garmin export (official):** request your data at Garmin Connect → Account → Data Management →
  Export Your Data. Unzip it, then run `python -m app.garmin_import ~/Downloads/<export-folder>`
  or use **Manual import** in the UI.
- **Live Garmin sync (unofficial `garminconnect` library, a grey area under Garmin's terms):** copy
  `.env.example` to `.env`, fill in `GARMIN_EMAIL`/`GARMIN_PASSWORD`, and run
  `python -m app.garmin_sync --login` once in a terminal (this handles MFA). After that the **Sync Garmin**
  button works. Besides wellness and activities, sync pulls:
  - Garmin's training readiness (and the factors behind it), training status, acute/chronic load, race
    predictions, and endurance and hill scores where your watch has them
  - sleep stages, breathing rate and SpO2 while asleep, and intensity minutes
  - weigh-ins from the last year, used for a weight trend and W/kg on your power thresholds
  - laps and weather for each activity (older activities fetch theirs the first time you open them)
  - lactate threshold and FTP history, personal records, and gear with its distance
  - each new activity's GPS route, saved in `data/tracks/` (not the database) so the activity view can list
    other runs or rides on the same route. Run `python -m app.garmin_sync --tracks` once to fetch routes for
    older activities

  Readiness and race predictions backfill 180 days on their first sync. Anything Garmin serves one day at a
  time (training status, load, sleep detail) only goes back to your first sync, so run
  `python -m app.garmin_sync --days 180` once if you want that history too.

## Run

```bash
uvicorn app.main:app --reload      # http://localhost:8000
```

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

The tests cover the read-only SQL guard, the token safeguards, the metric maths and the Garmin export parser.
Each test uses its own temporary database, and a fake `claude` script stands in for real runs, so the
tests never touch `data/` or use your Claude plan.

## How it fits together

| File | Role |
|---|---|
| `app/metrics.py` | Training load (Banister TRIMP), CTL/ATL/TSB, KPIs, the summary sent to Claude |
| `app/claude_cli.py` | Runs `claude -p --output-format stream-json` with built-in tools disabled. Only `healthdb`, Strava and the Claude Docs read tool are allowed |
| `app/healthdb_mcp.py` | stdio MCP server: `query_data` (read-only, single SELECT), `get_metric_series`, `show_chart` |
| `app/routes.py` | Finds other efforts on the same route by comparing GPS tracks in app code, so Claude's tools never see a route |
| `app/insights.py` | Gets JSON insights from Claude via `--json-schema` and validates them with Pydantic |
| `app/main.py` | FastAPI routes; chat is streamed to the browser as server-sent events |

Set `CLAUDE_MODEL=sonnet` (or `opus`) in `.env` to choose the model. The default is your Claude Code default.

## Missing data

The watch only records what it's worn for. Charts and tiles with no data are hidden and return if data
appears. Claude is told how complete each metric is, and treats gaps as "not recorded".

## Token safeguards

Only one Claude run happens at a time, and closing the page stops a chat run in progress. These limits apply,
and each can be changed in `.env`:

| Setting | Default | What happens |
|---|---|---|
| `CLAUDE_DAILY_RUN_LIMIT` | 30 | New runs are refused for the rest of the local day |
| `CLAUDE_MAX_TOOL_CALLS` | 15 | The run is stopped after passing this many tool calls |
| `CLAUDE_RUN_TIMEOUT_S` | 240 | The run is stopped after this many seconds |
| `CLAUDE_MAX_CHAT_TURNS` | 20 | That chat refuses new messages; start a new one |

`ANTHROPIC_API_KEY` and `ANTHROPIC_AUTH_TOKEN` are removed from the environment passed to `claude`, so usage
can't move from your plan to an API bill. The header shows today's run count and tokens.
