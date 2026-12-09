"""Overview and exploration for the Quarterly Health Bulletin."""

from pathlib import Path

from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import (
    Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
)

import altair as alt
import pandas as pd
import streamlit as st

from bulletin import (
    FILES, METRICS, MONTHS, QUARTERS, 
    load_sources, facility_snapshot, reporting_grid, period_rows, summarize, top_facilities, monthly_trend, compare_periods
)


st.set_page_config(page_title="Quarterly Health Bulletin", layout="wide")
DATA = Path(__file__).parent / "data"
TEAL = "#087E83"

@st.cache_data
def load_report(file_versions):
    # The cache refreshes when an export is replaced.
    sources = load_sources(DATA)
    return sources["facilities"], facility_snapshot(sources), reporting_grid(sources)


def format_value(value, decimals=0):
    return "Unavailable" if pd.isna(value) else f"{value:,.{decimals}f}"


def overview(rows, facilities):
    """ Overview page """
    s = summarize(rows)

    st.subheader("Activity at a glance")
    
    cards = st.columns(4)
    for card, key in zip(cards, ["total_deliveries", "live_births", "stillbirths"]):
        n = s["valid_counts"][key]
        label = METRICS[key] + (" (partial)" if 0 < n < s["expected"] else "")
        card.metric(label, format_value(s["totals"][key]), border=True)

    cards[3].metric(
        "Sample coverage",
        f"{s['coverage_pct']:.1f}%" if s["coverage_pct"] is not None else "Unavailable",
        border=True,
        help="Expected slots with one source row, not official DHIS2 completeness."
    )

    st.caption(
        f"{s['usable']}/{s['expected']} slots have one source record. {s['missing']} missing; {s['repeated']} repeated."
    )

    if s["usable"] < s["expected"]:
        st.warning("Missing and repeated records are excluded, not counted as zero activity.")

    left, right = st.columns([3, 2])

    with left.container(border=True):
        st.subheader("Top facilities by reported deliveries")

        rank = top_facilities(rows, facilities)
        if rank.empty:
            st.info("No facility has a valid delivery count for every selected month.")
        else:
            rank["Facility"] = rank["facility_id"] + " - " + rank["facility_name"]
            chart = alt.Chart(rank).mark_bar(color=TEAL).encode(
                x=alt.X("total_deliveries:Q", title="Reported deliveries"),
                y=alt.Y("Facility:N", sort=rank["Facility"].tolist(), title=None),
                tooltip=["Facility:N", "district:N", "total_deliveries:Q"],
            ).properties(height=max(90, 29 * len(rank)))
            
            st.altair_chart(chart, width="stretch")

        st.caption("Ranks only facilities with valid counts in every selected month. Deliveries are not all-patient volume.")
    
    with right.container(border=True):
        st.subheader("Clinical indicators")

        st.dataframe(pd.DataFrame([
            {"Indicator": label, "Reported value": format_value(s["totals"][key], 2 if key == "avg_gestational_age" else 0),
             "Valid slots": f"{s['valid_counts'][key]}/{s['expected']}"}
            for key, label in METRICS.items()
        ]), hide_index=True, width="stretch", height=330)

        st.caption("Values with fewer valid slots are partial if shown. Gestational age is an unweighted mean in weeks.")


VIEWS = {
    "Facilities": ("tier_level", "radiant_warmers", "Radiant Warmers by facility tier"),
    "Governance": ("quality_improvement_active", "hmis_reporting_completeness", "Supplied HMIS completeness by quality-improvement status"),
    "Staffing": ("night_shift_coverage", "midwives", "Midwives by night-shift coverage"),
    "Operations": ("ambulance_available", "avg_referral_time_hrs", "Referral time (hours) by ambulance availability"),
}


def explore(rows, cohort, snapshot, facilities):
    view = st.segmented_control(
        "Explore", 
        ["Clinical", *VIEWS, "Relationships"], 
        default="Facilities",
        required=True, wrap=True,
        key="explore_view"
    )

    st.caption("Facility snapshots do not change with the period filter. Their dates may not match the clinical period.")

    if view == "Clinical":
        st.subheader("Where are the reporting gaps?")

        calendar = cohort.groupby(["reporting_month", "status"]).size().rename("slots").reset_index()
        
        chart = alt.Chart(calendar).mark_bar().encode(
            x=alt.X("reporting_month:O", sort=list(MONTHS), title="Month"),
            y=alt.Y("slots:Q", title="Facility-months"),
            color=alt.Color("status:N", title="Record status", scale=alt.Scale(
                domain=["Usable", "Missing", "Repeated key"], range=[TEAL, "#9AA8B5", "#C47928"])),
            tooltip=["reporting_month:O", "status:N", "slots:Q"],
        ).properties(height=290)

        st.altair_chart(chart, width="stretch")

        st.caption("Full calendar for the selected facilities. Usable means one source row, not that every metric is valid.")
        return

    if view == "Relationships":
        st.subheader("Reported deliveries and midwife staffing")

        activity = top_facilities(rows, facilities, limit=len(facilities))
        points = activity.merge(snapshot[["facility_id", "midwives", "tier_level"]], on="facility_id").dropna(subset=["midwives"])

        if points.empty:
            st.info("No facilities have both complete delivery counts and a staffing value for this selection.")
            return

        chart = alt.Chart(points).mark_circle(size=85, opacity=.75).encode(
            x=alt.X("midwives:Q", title="Midwives (snapshot)"),
            y=alt.Y("total_deliveries:Q", title="Reported deliveries (selected period)"),
            color=alt.Color("tier_level:N", title="Facility tier"),
            tooltip=["facility_name:N", "district:N", "midwives:Q", "total_deliveries:Q"],
        ).properties(height=320).interactive()

        st.altair_chart(chart, width="stretch")

        st.caption(f"{len(points)} facilities shown.")
        return

    category, field, title = VIEWS[view]
    st.subheader(title)
    data = snapshot[[category, field]].copy()

    if field == 'hmis_reporting_completeness':
        data[field] = data[field].str.replace('%', '').astype('int') / 100

    data[category] = data[category].astype("string").fillna("Not recorded")
    data[field] = pd.to_numeric(data[field], errors="coerce")

    groups = data.groupby(category)[field].agg(Facilities="size", Recorded="count", Median="median").reset_index()
    groups = groups.rename(columns={category: "Group"})

    if field == 'hmis_reporting_completeness':
        chart = alt.Chart(groups).mark_bar(color=TEAL).encode(
            x=alt.X("Group:N", title=None, axis=alt.Axis(labelAngle=0)), y=alt.Y("Median:Q"),
            tooltip=["Group:N", "Facilities:Q", "Recorded:Q", alt.Tooltip("Median:Q", format=".0%")],
        ).properties(height=240)
    else:
        chart = alt.Chart(groups).mark_bar(color=TEAL).encode(
            x=alt.X("Group:N", title=None, axis=alt.Axis(labelAngle=0)), y=alt.Y("Median:Q"),
            tooltip=["Group:N", "Facilities:Q", "Recorded:Q", alt.Tooltip("Median:Q", format=".2f")],
        ).properties(height=240)

    st.altair_chart(chart, width="stretch")
    
    st.dataframe(groups.round(2), hide_index=True, width="stretch")


def show_trends(grid, ids):
    st.subheader("KPI trends")
    st.caption(
        "Full 2024 calendar for the selected facilities. "
        "The period filter above does not shorten this view."
    )

    key = st.selectbox(
        "Clinical indicator",
        list(METRICS),
        format_func=METRICS.__getitem__,
        key="trend_metric",
    )

    is_mean = key == "avg_gestational_age"
    decimals = 2 if is_mean else 0
    st.write(
        "Each point is the unweighted mean of the reported facility-month averages, in weeks." if is_mean
        else f"Each point is the monthly sum of **{METRICS[key].lower()}** for the selected facilities."
    )

    trend = monthly_trend(grid, ids)
    trend["segment"] = trend[key].isna().cumsum()
    valid = trend.dropna(subset=[key])

    if valid.empty:
        st.info("No month has a complete set of valid values for this indicator.")
    else:
        chart = alt.Chart(valid).mark_line(
            color=TEAL, point=True, strokeWidth=3
        ).encode(
            x=alt.X("month:O", sort=list(MONTHS), title="Reporting month"),
            y=alt.Y(
                field=key,
                type="quantitative",
                title="Weeks" if is_mean else "Reported count",
                scale=alt.Scale(zero=not is_mean),
            ),
            detail="segment:N",
            tooltip=[
                alt.Tooltip("month:O", title="Month"),
                alt.Tooltip(
                    field=key,
                    type="quantitative",
                    title=METRICS[key],
                    format=f",.{decimals}f",
                ),
            ],
        ).properties(height=310)

        # Keep all months on the axis, even when no point can be plotted.
        chart = chart.encode(
            x=alt.X(
                "month:O",
                title="Reporting month",
                scale=alt.Scale(domain=list(MONTHS)),
                axis=alt.Axis(labelAngle=-35),
            )
        )
        st.altair_chart(chart, width="stretch")

    st.caption(
        "A gap means the indicator did not have a valid value for every expected facility-month. It does not mean zero activity."
    )

    with st.expander("See monthly values and sample coverage"):
        table = trend[["month", key, "coverage_pct"]].rename(
            columns={
                "month": "Month",
                key: METRICS[key],
                "coverage_pct": "Sample coverage (%)",
            }
        )
        st.dataframe(table.round(2), hide_index=True, width="stretch")


def show_comparison(grid, ids, period):
    st.subheader("Compare periods")
    st.caption(
        "The period selected above is the period being assessed. "
        "Both sides use the same facilities."
    )

    periods = QUARTERS if period in QUARTERS else MONTHS
    options = [p for p in periods if p != period]
    position = periods.index(period)
    previous = periods[position - 1] if position > 0 else None

    baseline = st.selectbox(
        "Baseline period",
        options,
        index=options.index(previous) if previous is not None else None,
        placeholder="Choose a baseline",
        key=f"baseline_{period}",
    )

    if baseline is None:
        st.info(
            "There is no earlier supported period for this selection. Choose a baseline explicitly or select a later period above."
        )
        return

    result = compare_periods(grid, baseline, period, ids)
    before = summarize(period_rows(grid, baseline, ids))
    after = summarize(period_rows(grid, period, ids))

    left, right = st.columns(2)
    left.metric(
        f"{baseline} - sample coverage",
        f"{before['usable']}/{before['expected']}",
        border=True,
    )
    right.metric(
        f"{period} - sample coverage",
        f"{after['usable']}/{after['expected']}",
        border=True,
    )

    deliveries = result.iloc[0]
    if pd.isna(deliveries["absolute_change"]):
        st.warning(
            "Delivery change is withheld because at least one period does not have complete, valid delivery counts."
        )
    else:
        change = deliveries["absolute_change"]
        pct = deliveries["change_pct"]
        suffix = "" if pd.isna(pct) else f" ({pct:+.2f}%)"
        st.markdown(
            f"**Reported deliveries: {change:+,.0f}{suffix}** from {baseline} to {period}."
        )

    display_rows = []
    for row in result.itertuples(index=False):
        is_mean = row.metric == METRICS["avg_gestational_age"]
        decimals = 2 if is_mean else 0

        delta = (
            "Unavailable"
            if pd.isna(row.absolute_change)
            else f"{row.absolute_change:+,.{decimals}f}"
        )
        if is_mean and not pd.isna(row.absolute_change):
            delta += " weeks"

        display_rows.append({
            "Indicator": row.metric,
            f"Baseline ({baseline})": format_value(row.baseline, decimals),
            f"Selected ({period})": format_value(row.current, decimals),
            "Change": delta,
            "Change (%)": (
                "Not shown"
                if is_mean
                else "Unavailable"
                if pd.isna(row.change_pct)
                else f"{row.change_pct:+.2f}%"
            ),
            "Status": row.note,
        })

    st.dataframe(pd.DataFrame(display_rows), hide_index=True, width="stretch")
    st.caption(
        "A period value can be partial when the status says data is incomplete. "
        "In that case no change is calculated. A zero baseline permits an "
        "absolute change, but not a percentage. "
    )


def build_bulletin_pdf(period, scope, indicators, coverage_note, takeaway, ranked, limits):
    # Build the PDF in memory. Nothing is written to the server's disk.
    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        title=f"Quarterly Health Bulletin | {period}",
        leftMargin=42,
        rightMargin=42,
        topMargin=42,
        bottomMargin=42,
    )
    
    styles = getSampleStyleSheet()
    teal = colors.HexColor("#087E83")
    styles["Heading2"].textColor = teal

    def text(value, style="BodyText"):
        # Escape characters such as '&' in facility names.
        return Paragraph(escape(str(value)), styles[style])

    def report_table(headers, rows, fractions):
        table = Table(
            [[text(header, "Heading4") for header in headers]]
            + [[text(value) for value in row] for row in rows],
            colWidths=[doc.width * fraction for fraction in fractions],
            repeatRows=1,
            hAlign="LEFT",
        )
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E2F2F2")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [
                colors.white, colors.HexColor("#F5F8FA"),
            ]),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ]))
        return table

    story = [
        text("Quarterly Health Bulletin", "Title"),
        text(f"{period} | {scope}"),
        text("Assignment sample | Review draft"),
        Spacer(1, 10),
        text("Reported indicators", "Heading2"),
        report_table(
            ["Indicator", "Reported value", "Valid slots"],
            indicators[["Indicator", "Reported value", "Valid slots"]]
            .itertuples(index=False, name=None),
            [0.54, 0.26, 0.20],
        ),
        text("Reporting coverage", "Heading2"),
        text(coverage_note),
        text("Takeaway", "Heading2"),
        text(takeaway),
        text("Top facilities by reported deliveries", "Heading2"),
    ]

    if ranked.empty:
        story.append(text("No facilities qualify for the ranking in this selection."))
    else:
        ranking_rows = [
            (i, row.facility_name, row.district, f"{row.total_deliveries:,.0f}")
            for i, row in enumerate(ranked.itertuples(index=False), start=1)
        ]
        story.append(report_table(
            ["Rank", "Facility", "District", "Deliveries"],
            ranking_rows,
            [0.10, 0.45, 0.25, 0.20],
        ))

    story.extend([text("Data limitations", "Heading2"), text(limits)])
    doc.build(story)
    return buffer.getvalue()


def show_bulletin(grid, rows, facilities, ids, period):
    st.subheader("Bulletin")
    st.caption("Review draft for the selected facilities and period. Not an approved publication.")

    summary = summarize(rows)
    core = ["total_deliveries", "live_births", "stillbirths"]
    indicators = pd.DataFrame([
        {
            "Indicator": METRICS[key],
            "Reported value": format_value(summary["totals"][key]),
            "Valid slots": f"{summary['valid_counts'][key]}/{summary['expected']}",
        }
        for key in core
    ])
    st.dataframe(indicators, hide_index=True, width="stretch")

    coverage_note = (
        f"{summary['usable']} of {summary['expected']} expected facility-months "
        f"have exactly one source record. {summary['missing']} are missing "
        f"and {summary['repeated']} have repeated records."
    )
    st.write(coverage_note)

    if any(summary["valid_counts"][key] < summary["expected"] for key in core):
        st.warning("At least one indicator is partial or unavailable. Review the valid-slot counts.")

    periods = QUARTERS if period in QUARTERS else MONTHS
    position = periods.index(period)
    takeaway = "No earlier supported period is available for this bulletin."

    if position > 0:
        baseline = periods[position - 1]
        delivery = compare_periods(grid, baseline, period, ids).iloc[0]
        if pd.isna(delivery["absolute_change"]):
            takeaway = (
                f"Delivery change from {baseline} is withheld because at least one period lacks complete, valid delivery counts."
            )
        else:
            change = delivery["absolute_change"]
            pct = delivery["change_pct"]
            suffix = "" if pd.isna(pct) else f" ({pct:+.2f}%)"
            takeaway = (
                f"Reported deliveries changed by {change:+,.0f}{suffix} from {baseline} to {period}."
            )
    st.markdown(f"**Takeaway:** {takeaway}")

    st.markdown("#### Top facilities by reported deliveries")
    ranked = top_facilities(rows, facilities)

    if ranked.empty:
        st.info("No facilities qualify for the ranking in this selection.")
    else:
        st.dataframe(
            ranked[["facility_name", "district", "total_deliveries"]].rename(
                columns={
                    "facility_name": "Facility",
                    "district": "District",
                    "total_deliveries": "Reported deliveries",
                }
            ),
            hide_index=True,
            width="stretch",
        )

    limits = (
        "All-patient volume, ANC visits, maternal complications, and submission timeliness are unavailable in the supplied exports. "
        "Deliveries are the ranking measure, not a substitute for patient volume. "
        "Sample coverage is not official DHIS2 completeness."
    )
    st.info(limits)

    # Describe the selected facilities in the exported bulletin.
    selected = facilities.loc[facilities["facility_id"].isin(ids)]
    if len(selected) == 1:
        facility = selected.iloc[0]
        scope = f"({facility['facility_id']}) - {facility['facility_name']}"
    elif len(selected) == len(facilities):
        scope = f"All facilities ({len(selected)})"
    elif selected["district"].nunique() == 1:
        scope = f"{selected['district'].iloc[0]} district ({len(selected)} facilities)"
    else:
        scope = f"{len(selected)} facilities selected"

    pdf_bytes = build_bulletin_pdf(
        period, scope, indicators, coverage_note, takeaway, ranked, limits
    )
    st.download_button(
        "Download bulletin PDF",
        data=pdf_bytes,
        file_name=f"bulletin-{period}.pdf",
        mime="application/pdf",
    )

######################## App Content
st.caption("HEALTH INTELLIGENCE  /  ASSIGNMENT PROTOTYPE")
st.title("Quarterly Health Bulletin")
st.write("Review reported activity, check reporting coverage, and explore the facility context.")

versions = tuple((DATA / name).stat().st_mtime_ns for name in FILES.values())

facilities, snapshot, grid = load_report(versions)

section = st.segmented_control(
    "Report section", 
    ["Overview", "Explore the data", "KPI Trends", "Compare Periods", "Bulletin"],
    default="Overview",
    required=True, 
    wrap=True, 
    key="report_section"
)
        
with st.container(border=True):
    d, f, g, t = st.columns(4)
    district = d.selectbox("District", ["All districts", *sorted(facilities["district"].dropna().unique())])
    eligible = facilities if district == "All districts" else facilities[facilities["district"].eq(district)]

    names = eligible.set_index("facility_id")["facility_name"].to_dict()
    facility = f.selectbox(
        "Facility", 
        ["All facilities", *sorted(names)], 
        key=f"facility_{district}",
        format_func=lambda x: f"{x} - {names[x]}" if x in names else x)

    grain = g.selectbox("Period type", ["Quarter", "Month"])

    period = t.selectbox(
        "Period",
        QUARTERS if grain == "Quarter" else MONTHS,
        index=1 if grain == "Quarter" else 8, # by default, pick Q3 or September
        key=f"period_{grain}"
    )

ids = list(names) if facility == "All facilities" else [facility]

rows = period_rows(grid, period, ids)

st.caption(f"{len(ids)} facilities selected - {period} - Assignment sample files.")

if section == "Overview":
    overview(rows, facilities)
elif section == "Explore the data":
    explore(rows, grid[grid["facility_id"].isin(ids)], snapshot[snapshot["facility_id"].isin(ids)], facilities)
elif section == "KPI Trends":
    show_trends(grid, ids)
elif section == "Compare Periods":
    show_comparison(grid, ids, period)
elif section == "Bulletin":
    show_bulletin(grid, rows, facilities, ids, period)
