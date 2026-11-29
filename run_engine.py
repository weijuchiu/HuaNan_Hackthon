"""Run the transaction recognition engine and write deterministic outputs."""

import argparse
import csv
import json
from pathlib import Path
from datetime import date

from engine import config
from engine.full_pipeline import run_full_pipeline


def _json_default(value):
    if isinstance(value, date):
        return value.isoformat()
    raise TypeError("Unsupported JSON value: %r" % (type(value),))


def _write_json(path, value):
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, sort_keys=True,
                  default=_json_default)
        stream.write("\n")


def write_outputs(result, output_dir):
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    for filename, key in (
        ("groups.json", "groups"),
        ("unresolved_merchants.json", "unresolved_merchants"),
        ("subscriptions.json", "subscriptions"),
        ("overview.json", "overview"),
        ("savings.json", "savings"),
        ("reminders.json", "reminders"),
        ("upcoming_charges.json", "upcoming_charges"),
        ("cashflow_forecast.json", "cashflow_forecast"),
        ("anomalies.json", "anomalies"),
        ("knowledge_suggestions.json", "knowledge_suggestions"),
        ("regular_expenses.json", "regular_expenses"),
        ("classification_debug.json", "classification_debug"),
        ("renewal_firewall.json", "renewal_firewall"),
    ):
        _write_json(output_dir / filename, result[key])
    if "savings_plan" in result:
        _write_json(output_dir / "savings_plan.json", result["savings_plan"])

    fields = [
        "txn_id", "group_id", "canonical_name", "category",
        "is_subscription_hint", "alias_source", "source_id", "is_duplicate",
        "duplicate_of", "is_zero_amount", "is_refund", "raw_description",
    ]
    with (output_dir / "transactions_annotated.csv").open(
        "w", encoding="utf-8-sig", newline=""
    ) as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in sorted(result["transactions_annotated"], key=lambda item: item["txn_id"]):
            output = dict(row)
            for key in ("is_subscription_hint", "is_duplicate", "is_zero_amount", "is_refund"):
                if output[key] is None:
                    output[key] = ""
                else:
                    output[key] = str(output[key]).lower()
            writer.writerow(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    root = Path(__file__).resolve().parent
    data_dir = root / "mock_data" / "output"
    parser.add_argument("--input", default=str(data_dir / "transactions_mock.csv"))
    parser.add_argument("--alias", default=str(data_dir / "merchant_alias.csv"))
    parser.add_argument("--date-field", choices=("txn_date", "posted_date"))
    parser.add_argument("--minimal", action="store_true")
    parser.add_argument("--out", default=str(root / config.DEFAULT_OUTPUT))
    parser.add_argument("--as-of", default=config.AS_OF.isoformat())
    parser.add_argument("--rules-dir", default=str(data_dir))
    parser.add_argument("--firewall-options", type=Path, help="Optional renewal firewall options JSON")
    args = parser.parse_args()
    try:
        options = json.loads(args.firewall_options.read_text(encoding="utf-8-sig")) if args.firewall_options else None
    except (OSError, ValueError) as error:
        parser.error(str(error))
    reference = (
        Path(args.input).resolve() == data_dir / "transactions_mock.csv"
        and args.as_of == config.AS_OF.isoformat()
    )
    result = run_full_pipeline(
        args.input, args.alias, args.rules_dir,
        as_of=args.as_of, date_field=args.date_field, minimal=args.minimal,
        firewall_options=options, coverage="demo_reference" if reference else "limited",
    )
    write_outputs(result, args.out)
    print("Processed %d transactions into %d groups and %d subscriptions." %
          (len(result["transactions_annotated"]), len(result["groups"]),
           len(result["subscriptions"])))
    print("Output: %s" % Path(args.out).resolve())


if __name__ == "__main__":
    main()
