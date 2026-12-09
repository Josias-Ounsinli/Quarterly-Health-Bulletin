# Quarterly Health Bulletin

A Streamlit prototype for reviewing facility activity, checking reporting
coverage, comparing periods, and exporting a bulletin PDF. It uses the
assignment sample, not a live DHIS2 connection.

## Run locally

Use Python 3.12. Put the five assignment CSVs in `data/`, then run:

```bash
python -m pip install -r requirements.txt
python -m streamlit run app.py --server.address=0.0.0.0 --server.port=9999
```

## App URL

[Quarterly Health Bulletin](https://quarterly-health-bulletin-by-josias-ounsinli.streamlit.app/)

## How to review the results

Start with Q3 2024 in Overview. Then open Explore the data to see why some
months cannot be compared. The notebooks reproduce the source checks and
bulletin figures. The PDF is a downloadable review draft.
