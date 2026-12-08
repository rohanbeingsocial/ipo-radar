"""Publish the refreshed IPO dataset to Kaggle as a new dataset version.

Runs after the daily refresh on the VM (automation/vm/daily.sh) whenever the
dataset changed; .github/workflows/kaggle-publish.yml is the manual fallback. Needs a Kaggle
access token (kaggle.com/settings -> API -> Create New Token) in the
KAGGLE_API_TOKEN environment variable (GitHub repo secret). The dataset
lives at kaggle.com/datasets/<token owner>/india-mainboard-ipos-20yr and
is created automatically on the first run.

Each version goes up through the Kaggle CLI's Python API (kaggle>=2.2, which
accepts the KGAT_ access tokens; 1.x answered them with 401) together with a
dataset-metadata.json: the page description (DATASET_README), subtitle, tags,
and a description for every file from kaggle_columns.json. If the CLI can't be
used, kagglehub uploads the files alone, as before.

Column descriptions: Kaggle stores none of those sent through its API (checked
8 Dec 2026 with CLI 2.2.5: neither a new version nor `kaggle datasets metadata
--update` kept them, though both are accepted). They were saved instead from
the dataset page, through the call its own Edit button makes, for every CSV
column and every workbook sheet, from kaggle_columns.json (whose xlsx entries
hold one description per column name, written to hold for every sheet that
has it). The CSV columns are still sent with each version, which costs
nothing and logs any column kaggle_columns.json lacks.

The licence (CC BY 4.0, named "Attribution 4.0 International (CC BY 4.0)" in the
API), sources and update frequency were set once on 8 Dec 2026 with
`kaggle datasets metadata --update`; Kaggle keeps them across versions. The
data's licence is LICENSE at the repo root.
"""
import csv
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SLUG = "india-mainboard-ipos-20yr"
SUBTITLE = "NSE/BSE mainboard IPOs since 2005: subscription, listing day, KPIs, returns"
KEYWORDS = ["finance", "investing", "india", "tabular", "economics"]
COLUMNS = ROOT / "automation" / "kaggle_columns.json"

FILES = [
    ROOT / "ipodata" / "finalipodata.xlsx",
    ROOT / "ipodata" / "finalipodata.csv",
    ROOT / "ipodata" / "finalipodata_expanded_20yr.xlsx",
    ROOT / "data" / "cg_issue.csv",
    ROOT / "data" / "cg_subs.csv",
    ROOT / "data" / "cg_listing.csv",
    ROOT / "data" / "ipo_outcomes.csv",
    ROOT / "data" / "cg_details.csv",
    ROOT / "data" / "cg_gmp.csv",
]

DATASET_README = """\
# India Mainboard IPOs: 20 Years of Data

NSE/BSE **mainboard** IPOs from 2005 onward — issue structure, category-wise
subscription, listing-day prices, KPIs, market context and post-listing price
paths out to 24 months. Refreshed daily from a self-updating pipeline
(https://github.com/rohanbeingsocial/ipo-radar) that pulls Chittorgarh's IPO
archives, SEBI's Red-Herring Prospectus filings, and Yahoo Finance daily and
commits the results.

## Files

| File | What it is |
|---|---|
| `finalipodata.xlsx` | **The main table**, one row per IPO, newest first. **Sheet1**: 47 columns: dates, NIFTY 50 at listing (10:00 level, previous close, change, monthly mood), sector, cap, face value, offer / GMP / estimated price, listing-day open and close with gains, LTP and LTP gain, category subscription (QIB / bNII / sNII / Retail), net worth, EBITDA margin, ROE, ROCE, D/E, PAT margin, RoNW, P/B, shares offered per category, lot size, pre/post-issue EPS and P/E, and each category's % of the issue. **Cleaned**: listed IPOs, 36 modelling columns. **Sources**: which values were computed rather than published. **ReadMe**: column definitions. |
| `finalipodata.csv` | Sheet1 of the workbook as CSV. |
| `finalipodata_expanded_20yr.xlsx` | The joined dataset, one row per IPO. Sheets: **Expanded** (all columns), **Original** (source template), **ReadMe** (column dictionary). |
| `cg_issue.csv` | Issue structure: dates, price band, issue size, fresh/OFS split, ISIN, NSE/BSE codes. |
| `cg_subs.csv` | Final subscription multiples by category: QIB, bNII, sNII, Retail, Total. |
| `cg_listing.csv` | Listing-day open/high/low/close and listing gain vs offer price. |
| `ipo_outcomes.csv` | Post-listing outcomes from daily price paths: returns vs offer at 6m/12m/24m, drawdown bottom (depth and session), peak, sessions to each. Returns are anchored to the unadjusted day-1 close to neutralise split adjustments. |
| `cg_details.csv` | Per-IPO sector (Yahoo profile) and the reserved offer split: % QIB / % Retail / % NII, with anchor = 60% of the QIB portion. |
| `cg_gmp.csv` | Grey-market premium captured while an IPO was open, and the implied estimated listing price (offer + GMP). GMP is third-party and pre-listing only. |

Key columns are documented row-by-row in the workbook's **ReadMe** sheet.

## Sources & method

- **Chittorgarh.com** IPO archives (issue structure, subscription, listing-day prices).
- **SEBI** Red-Herring Prospectus filings (document-level features scored by the
  open-source pipeline in the repo above).
- **NSE** official NIFTY 50 history; **Dhan** 1-minute NIFTY 50 (10:00 level on
  listing day) and last traded prices; **ipowatch** grey-market premium.
- **Yahoo Finance** daily closes for post-listing paths; long-horizon coverage
  skews to survivors (delisted names drop out), so treat 24m columns accordingly.

## License

© 2026 Rohan Deogaonkar. This compilation (the selection, cleaning, joins and computed
columns such as post-listing outcomes, NIFTY context and category shares) is licensed under
**CC BY 4.0** (https://creativecommons.org/licenses/by/4.0/): use it for anything, including
commercially, as long as you credit *Rohan Deogaonkar, "India Mainboard IPOs: 20 Years of
Data", Kaggle*. The licence covers this compilation only: the underlying facts and material
from the sources credited above stay with them, under their own terms.

## Disclaimer

Verify against primary sources before relying on any figure. **This dataset is for research
and education. It is not investment advice and not a recommendation.**
"""


def main() -> int:
    has_token = os.environ.get("KAGGLE_API_TOKEN", "").strip()
    has_pair = os.environ.get("KAGGLE_USERNAME", "").strip() and os.environ.get(
        "KAGGLE_KEY", ""
    ).strip()
    if not (has_token or has_pair):
        print("KAGGLE_API_TOKEN not set - skipping publish")
        return 0

    missing = [str(p) for p in FILES if not p.exists()]
    if missing:
        print("missing dataset files:", ", ".join(missing))
        return 1

    with open(ROOT / "data" / "cg_issue.csv", encoding="utf-8", newline="") as f:
        n_ipos = sum(1 for _ in f) - 1

    stage = Path(tempfile.mkdtemp(prefix="kaggle_stage_"))
    for p in FILES:
        shutil.copy2(p, stage / p.name)
    (stage / "README.md").write_text(DATASET_README, encoding="utf-8")

    msg = os.environ.get("KAGGLE_VERSION_NOTES") or \
        f"auto refresh {datetime.now(timezone.utc):%Y-%m-%d} ({n_ipos} IPOs)"
    done = publish_with_cli(stage, msg)
    if done is None:
        import kagglehub  # deferred so the no-credentials skip path needs no install

        user = kagglehub.whoami()["username"]
        kagglehub.dataset_upload(f"{user}/{SLUG}", str(stage), version_notes=msg)
        print(f"published kaggle.com/datasets/{user}/{SLUG} (without descriptions): {msg}")
        return 0
    return 0 if done else 1


def resources(stage: Path) -> list:
    """File and column descriptions for every staged file, from kaggle_columns.json.
    Columns follow each CSV's own header, so a column a source adds still uploads,
    only without a description until one is added (the log names it)."""
    files = json.loads(COLUMNS.read_text(encoding="utf-8"))["files"]
    out = []
    for p in sorted(stage.iterdir()):
        spec = files.get(p.name, {})
        r = {"path": p.name, "description": spec.get("description", "")}
        if p.suffix == ".csv":
            with p.open(encoding="utf-8", newline="") as f:
                header = next(csv.reader(f))
            cols = {k.strip(): v for k, v in spec.get("columns", {}).items()}
            r["schema"] = {"fields": [{"name": h, "description": cols.get(h.strip(), "")} for h in header]}
            undocumented = [h for h in header if h.strip() not in cols]
            if undocumented:
                print(f"  {p.name}: no description in kaggle_columns.json for {undocumented}")
        out.append(r)
    return out


def publish_with_cli(stage: Path, msg: str):
    """New version through the Kaggle CLI's API, carrying the descriptions.
    True when published, False when Kaggle refused it, None when the CLI can't
    be used here (the caller then uploads with kagglehub)."""
    try:
        from kaggle.api.kaggle_api_extended import KaggleApi

        api = KaggleApi()
        api.authenticate()
        user = api.get_config_value("username")
        if not user:
            raise RuntimeError("no username after authenticating")
    except (Exception, SystemExit) as e:  # noqa: BLE001 - any CLI problem means "use kagglehub"
        print(f"  kaggle CLI unavailable ({type(e).__name__}); uploading with kagglehub instead")
        return None
    meta = {"id": f"{user}/{SLUG}", "title": DATASET_README.splitlines()[0].lstrip("# ").strip(),
            "subtitle": SUBTITLE, "description": DATASET_README, "keywords": KEYWORDS,
            "resources": resources(stage)}
    (stage / "dataset-metadata.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    res = api.dataset_create_version(str(stage), version_notes=msg, quiet=True, dir_mode="skip")
    if res is None or str(getattr(res, "status", "")).lower() != "ok":
        print(f"Kaggle refused the version: {getattr(res, 'error', None) or 'no response'}")
        return False
    if getattr(res, "invalidTags", None):
        print(f"  tags Kaggle did not accept: {res.invalidTags}")
    print(f"published kaggle.com/datasets/{user}/{SLUG}: {msg}")
    return True


if __name__ == "__main__":
    sys.exit(main())
