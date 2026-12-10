import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import h5py
import numpy as np

from reconcile_frism_trip_tables import (
    reconcile_trip_tables,
    split_aggregate_trips,
)


class SplitAggregateTripsTests(unittest.TestCase):
    def test_integer_split_conserves_each_cell(self):
        source = np.array([[3, 4], [5, 7]], dtype=np.int32)

        parts = split_aggregate_trips(source, [1, 2], np.dtype("int32"))

        np.testing.assert_array_equal(sum(parts), source)
        self.assertEqual(int(parts[0].sum()), 6)
        self.assertEqual(int(parts[1].sum()), 13)

    def test_fractional_split_conserves_total(self):
        source = np.array([[1.25, 2.75]], dtype=np.float64)

        parts = split_aggregate_trips(source, [1, 3], np.dtype("float64"))

        np.testing.assert_allclose(np.sum(parts, axis=0), source)


class ReconcileTripTablesTests(unittest.TestCase):
    def test_writes_periods_and_preserves_aggregate_and_daily_totals(self):
        periods = ["5to9", "9to15", "15to18"]
        mapping = {"5to9": "am", "9to15": "am", "15to18": "pm"}
        truck_types = ["ligttrk", "medtrk"]
        source_tables = {
            ("am", "ligttrk"): np.array([[3, 4], [5, 7]], dtype=np.int32),
            ("am", "medtrk"): np.array([[2, 5], [4, 8]], dtype=np.int32),
            ("pm", "ligttrk"): np.array([[9, 3], [2, 6]], dtype=np.int32),
            ("pm", "medtrk"): np.array([[4, 4], [7, 1]], dtype=np.int32),
        }

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source_path = root / "frism.h5"
            target_path = root / "soundcast.h5"
            output_path = root / "reconciled.h5"

            with h5py.File(source_path, "w") as source:
                for source_period in ("am", "pm"):
                    group = source.create_group(source_period)
                    for truck_type in truck_types:
                        group.create_dataset(
                            f"mf{source_period}_{truck_type}_trips",
                            data=source_tables[(source_period, truck_type)],
                        )

            with h5py.File(target_path, "w") as target:
                for index, period in enumerate(periods, start=1):
                    group = target.create_group(period)
                    group.attrs["period_attribute"] = period
                    group.create_dataset(
                        f"mf{period}_deltrk_trips",
                        data=np.full((2, 2), index, dtype=np.int32),
                    )
                    group.create_dataset(
                        f"mf{period}_medtrk_trips",
                        data=np.full((2, 2), index * 2, dtype=np.int32),
                    )

            summary = io.StringIO()
            with redirect_stdout(summary):
                reconcile_trip_tables(
                    source_path,
                    target_path,
                    output_path,
                    mapping,
                    truck_types,
                    "deltrk",
                )
            report = summary.getvalue()
            self.assertIn("Output totals by SoundCast period", report)
            self.assertIn("Aggregate FRISM totals", report)
            self.assertIn("Daily totals by vehicle class", report)

            with h5py.File(output_path, "r") as output:
                self.assertEqual(set(output.keys()), set(periods))
                for source_period in ("am", "pm"):
                    target_periods = [
                        period
                        for period in periods
                        if mapping[period] == source_period
                    ]
                    for truck_type in truck_types:
                        source_total = int(source_tables[(source_period, truck_type)].sum())
                        output_total = sum(
                            int(output[period][f"mf{period}_{truck_type}_trips"][:].sum())
                            for period in target_periods
                        )
                        self.assertEqual(output_total, source_total)

                for truck_type in truck_types:
                    source_daily_total = sum(
                        int(table.sum())
                        for (source_period, current_type), table in source_tables.items()
                        if current_type == truck_type
                    )
                    output_daily_total = sum(
                        int(output[period][f"mf{period}_{truck_type}_trips"][:].sum())
                        for period in periods
                    )
                    self.assertEqual(output_daily_total, source_daily_total)


if __name__ == "__main__":
    unittest.main()
