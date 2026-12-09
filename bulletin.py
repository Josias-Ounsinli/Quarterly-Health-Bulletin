"""Read the assignment exports and calculate comparable bulletin figures."""
from pathlib import Path

import pandas as pd

FILES = {
    "clinical": "clinical_neonatal.csv",
    "facilities": "facilities.csv",
    "governance": "governance.csv",
    "staffing": "healthcare_workers.csv",
    "operations": "operations.csv",
}
METRICS = {
    "total_deliveries": "Reported deliveries",
    "live_births": "Live births",
    "stillbirths": "Stillbirths",
    "neonatal_deaths_0_7d": "Reported neonatal deaths (0-7 days)",
    "neonatal_deaths_8_28d": "Reported neonatal deaths (8-28 days)",
    "death_birth_asphyxia": "Reported deaths attributed to birth asphyxia",
    "death_prematurity": "Reported deaths attributed to prematurity",
    "death_sepsis": "Reported deaths attributed to sepsis",
    "death_congenital": "Reported deaths attributed to congenital causes",
    "death_other": "Reported deaths attributed to other causes",
    "avg_gestational_age": "Mean reported gestational age (weeks; unweighted)",
    "preterm_births_28_32w": "Reported preterm births (28-32 weeks)",
    "preterm_births_32_37w": "Reported preterm births (32-37 weeks)",
    "apgar_less_7_at_5min": "Reported Apgar scores below 7 at 5 minutes",
    "birth_weight_less_2500g": "Reported birth weights below 2,500 g",
}
MEAN_METRICS = {"avg_gestational_age"}
QUARTERS = ("2024Q2", "2024Q3")
MONTHS = tuple(pd.period_range("2024-01", "2024-12", freq="M").astype(str))
KEY = ["facility_id", "reporting_month"]


def load_sources(folder=None):
    folder = Path(folder) if folder is not None else Path(__file__).parent / "data"

    return {
        name: pd.read_csv(folder / filename, dtype={"facility_id": "string"},
                          keep_default_na=False, na_values=[""])
        for name, filename in FILES.items()
    }


def facility_snapshot(sources):
    # Join at facility level. Avoid repeating staffing or equipment for every month.
    result = sources["facilities"].copy()

    for name in ("governance", "staffing", "operations"):
        result = result.merge(sources[name], on="facility_id", how="left", validate="one_to_one")

    return result


def reporting_grid(sources):
    clinical = sources["clinical"]
    expected = pd.MultiIndex.from_product(
        [sources["facilities"]["facility_id"].unique(), MONTHS], names=KEY
    ).to_frame(index=False)
    counts = clinical.groupby(KEY).size().rename("source_rows").reset_index()
    grid = expected.merge(counts, on=KEY, how="left")
    grid["source_rows"] = grid["source_rows"].fillna(0).astype(int)
    grid["status"] = grid["source_rows"].map(
        lambda n: "Missing" if n == 0 else "Usable" if n == 1 else "Repeated key"
    )

    # Keep all expected slots, but never choose a winner among repeated records.
    single = clinical.loc[~clinical.duplicated(KEY, keep=False), KEY + list(METRICS)].copy()

    for metric in METRICS:
        values = pd.to_numeric(single[metric], errors="coerce")
        if metric in MEAN_METRICS:
            # The export reports a mean in weeks, so decimal values are valid.
            valid = values.gt(0) & values.lt(float("inf"))
        else:
            valid = values.ge(0) & values.mod(1).eq(0)
    
        single[metric] = values.where(valid)

    return grid.merge(single, on=KEY, how="left", validate="one_to_one")


def period_rows(grid, period, facility_ids=None):
    if period in QUARTERS:
        quarter = pd.Period(period, freq="Q")
        months = pd.period_range(quarter.start_time, quarter.end_time, freq="M").astype(str)
    elif period in MONTHS:
        months = [period]
    else:
        raise ValueError("Select a 2024 month or quarter 2024Q2 / 2024Q3.")
    
    rows = grid[grid["reporting_month"].isin(months)]

    return rows if facility_ids is None else rows[rows["facility_id"].isin(facility_ids)]


def summarize(rows):
    expected = len(rows)
    usable = int(rows["status"].eq("Usable").sum())

    # Keep the existing 'totals' key. It contains a mean for gestational age.
    totals = {
        m: rows[m].mean() if m in MEAN_METRICS else rows[m].sum(min_count=1)
        for m in METRICS
    }

    return {
        "expected": expected,
        "usable": usable,
        "missing": int(rows["status"].eq("Missing").sum()),
        "repeated": int(rows["status"].eq("Repeated key").sum()),
        "coverage_pct": 100 * usable / expected if expected else None,
        "totals": totals,
        "valid_counts": {m: int(rows[m].count()) for m in METRICS},
    }


def monthly_trend(grid, facility_ids=None):
    cohort = None if facility_ids is None else list(facility_ids)

    records = []
    for month in MONTHS:
        summary = summarize(period_rows(grid, month, cohort))
        
        # Keep coverage visible, but leave a gap for any incomplete metric.
        totals = {metric: value if summary["expected"] and summary["valid_counts"][metric] == summary["expected"]
                  else None for metric, value in summary["totals"].items()}
        
        records.append({"month": month, "coverage_pct": summary["coverage_pct"], **totals})

    return pd.DataFrame(records)


def compare_periods(grid, baseline, current, facility_ids=None):
    same_grain = ((baseline in MONTHS and current in MONTHS) or
                  (baseline in QUARTERS and current in QUARTERS))

    if not same_grain or baseline == current:
        raise ValueError("Select two different months or the two supported quarters.")
    
    cohort = None if facility_ids is None else list(facility_ids)
    a = summarize(period_rows(grid, baseline, cohort))
    b = summarize(period_rows(grid, current, cohort))

    result = []
    for metric, label in METRICS.items():
        old, new = a["totals"][metric], b["totals"][metric]
        comparable = all(s["expected"] and s["valid_counts"][metric] == s["expected"] for s in (a, b))

        change = new - old if comparable else None
        pct = 100 * change / old if comparable and old != 0 else None

        note = ("Incomplete or invalid data" if not comparable else
                "Zero baseline: percent unavailable" if old == 0 else "Comparable")

        result.append(
            {"metric": label, "baseline": old, "current": new, "absolute_change": change, "change_pct": pct, "note": note}
        )
    
    return pd.DataFrame(result)


def top_facilities(rows, facilities, limit=10):
    groups = rows.groupby("facility_id")["total_deliveries"]
    totals = groups.sum(min_count=1)

    # Rank only facilities with a valid delivery count in every selected month.
    totals = totals[groups.count().eq(groups.size())].rename("total_deliveries")

    ranked = totals.reset_index().merge(
        facilities[["facility_id", "facility_name", "district"]], on="facility_id", validate="one_to_one"
    )

    return ranked.sort_values(["total_deliveries", "facility_id"], ascending=[False, True]).head(limit)


if __name__ == "__main__":
    # Testing above functions
    sources = load_sources()
    grid = reporting_grid(sources)
    q3 = summarize(period_rows(grid, "2024Q3"))
    print('-' * 100)
    print(f"Q3 coverage: {q3['usable']}/{q3['expected']}")
    print('-' * 100)
    print(compare_periods(grid, "2024Q2", "2024Q3").round(2).to_string(index=False))
    print('-' * 100)
    print(compare_periods(grid, "2024-08", "2024-09").round(2).to_string(index=False))
    print('-' * 100)
