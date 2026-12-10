"""Reconcile aggregate FRISM truck trips to Soundcast time periods."""

from __future__ import annotations

import argparse
from pathlib import Path

import h5py
import numpy as np


# Edit these model-specific settings here. Paths remain command-line arguments.
TARGET_TO_SOURCE_PERIOD = {
    "5to6": "am",
    "6to7": "am",
    "7to8": "am",
    "8to9": "am",
    "9to10": "md",
    "10to14": "md",
    "14to15": "md",
    "15to16": "pm",
    "16to17": "pm",
    "17to18": "pm",
    "18to20": "ev",
    "20to5": "ni",
}
TRUCK_TYPES = ("ligttrk", "medtrk", "hvytrk")
TEMPLATE_TRUCK_TYPE = "deltrk"


def split_aggregate_trips(
    source_data: np.ndarray,
    shares: list[float],
    output_dtype: np.dtype,
) -> list[np.ndarray]:
    """Split an aggregate trip matrix while conserving its total trips."""
    values = np.asarray(source_data, dtype=np.float64)
    if values.ndim != 2:
        raise ValueError(f"Expected a 2D trip matrix, got {values.ndim} dimensions")
    if not np.all(np.isfinite(values)) or np.any(values < 0):
        raise ValueError("FRISM trip tables must contain finite, nonnegative values")

    weights = np.asarray(shares, dtype=np.float64)
    if (
        weights.ndim != 1
        or weights.size == 0
        or not np.all(np.isfinite(weights))
        or np.any(weights < 0)
        or weights.sum() <= 0
    ):
        raise ValueError("Invalid Soundcast period shares")

    weights /= weights.sum()
    weights[-1] = 1.0 - weights[:-1].sum()
    rounded = np.rint(values)

    if np.allclose(values, rounded, rtol=0, atol=1e-9):
        if rounded.size and np.max(rounded) > np.iinfo(np.int64).max:
            raise OverflowError("FRISM trip counts exceed the supported integer range")

        counts = rounded.astype(np.int64)
        exact = weights[:, None, None] * counts[None, :, :]
        allocated = np.floor(exact).astype(np.int64)
        remainder = counts - allocated.sum(axis=0)

        if np.any(remainder < 0) or np.any(remainder >= len(weights)):
            raise ArithmeticError("Could not allocate integer trips across periods")

        flat_allocated = allocated.reshape(len(weights), -1)
        flat_remainder = remainder.ravel()
        order = np.argsort(
            -(exact - allocated).reshape(len(weights), -1),
            axis=0,
        )
        for rank in range(len(weights)):
            cells = np.flatnonzero(flat_remainder > rank)
            flat_allocated[order[rank, cells], cells] += 1

        if np.issubdtype(output_dtype, np.integer):
            limits = np.iinfo(output_dtype)
            if np.any(allocated < limits.min) or np.any(allocated > limits.max):
                raise OverflowError(f"Trip counts do not fit output dtype {output_dtype}")

        return [part.astype(output_dtype) for part in allocated]

    if not np.issubdtype(output_dtype, np.floating):
        raise ValueError("Fractional trip values require a floating-point output table")

    parts = []
    assigned = np.zeros_like(values)
    for weight in weights[:-1]:
        part = values * weight
        parts.append(part)
        assigned += part
    parts.append(values - assigned)
    return parts


def reconcile_trip_tables(
    source_path: Path,
    target_path: Path,
    output_path: Path,
    target_to_source_period: dict[str, str],
    truck_types: list[str],
    template_truck_type: str,
) -> None:
    """Write reconciled trip matrices and verify aggregate and daily totals."""
    if not target_to_source_period:
        raise ValueError("At least one target-to-source period mapping is required")
    if not truck_types or len(set(truck_types)) != len(truck_types):
        raise ValueError("Truck types must be a nonempty list without duplicates")
    if not template_truck_type:
        raise ValueError("The template truck type must be nonempty")

    source_path = source_path.resolve()
    target_path = target_path.resolve()
    output_path = output_path.resolve()
    if output_path in (source_path, target_path):
        raise ValueError("Output path must differ from both input paths")
    if not source_path.is_file():
        raise FileNotFoundError(f"FRISM source file not found: {source_path}")
    if not target_path.is_file():
        raise FileNotFoundError(f"Soundcast target file not found: {target_path}")
    if not output_path.parent.is_dir():
        raise FileNotFoundError(f"Output directory is unavailable: {output_path.parent}")

    with h5py.File(source_path, "r") as source, h5py.File(target_path, "r") as target:
        target_periods = list(target.keys())
        if set(target_periods) != set(target_to_source_period):
            missing = set(target_periods) - set(target_to_source_period)
            extra = set(target_to_source_period) - set(target_periods)
            raise ValueError(
                "Target TOD groups do not match the mapping; "
                f"unmapped={missing}, unknown={extra}"
            )

        target_period_shares = {}
        for source_period in dict.fromkeys(target_to_source_period.values()):
            periods = [
                period
                for period in target_periods
                if target_to_source_period[period] == source_period
            ]
            for truck_type in truck_types:
                factor_truck_type = (
                    truck_type
                    if truck_type in ("medtrk", "hvytrk")
                    else template_truck_type
                )
                period_totals = {}
                for period in periods:
                    factor_table_name = f"mf{period}_{factor_truck_type}_trips"
                    if factor_table_name not in target[period]:
                        raise KeyError(
                            f"Missing Soundcast factor table: "
                            f"{period}/{factor_table_name}"
                        )
                    period_totals[period] = float(
                        target[period][factor_table_name][:].sum(dtype=np.float64)
                    )

                factor_total = sum(period_totals.values())
                if not np.isfinite(factor_total) or factor_total <= 0:
                    raise ValueError(
                        f"Invalid Soundcast factor total for "
                        f"{source_period}/{truck_type}"
                    )
                for period, period_total in period_totals.items():
                    target_period_shares[(period, truck_type)] = (
                        period_total / factor_total
                    )

        daily_source_totals = {truck_type: 0.0 for truck_type in truck_types}
        daily_output_totals = {truck_type: 0.0 for truck_type in truck_types}
        aggregate_totals = {}
        period_output_totals = {}

        # All HDF5 reads and writes stay inside their open-file contexts.
        with h5py.File(output_path, "x") as output:
            output.attrs.update(target.attrs)
            output_groups = {}
            templates = {}

            for period in target_periods:
                output_groups[period] = output.create_group(period)
                output_groups[period].attrs.update(target[period].attrs)
                template_name = f"mf{period}_{template_truck_type}_trips"
                if template_name not in target[period]:
                    raise KeyError(f"Missing template table: {period}/{template_name}")
                templates[period] = target[period][template_name]

            for source_period in dict.fromkeys(target_to_source_period.values()):
                periods = [
                    period
                    for period in target_periods
                    if target_to_source_period[period] == source_period
                ]
                if source_period not in source:
                    raise KeyError(f"Missing FRISM time period: {source_period}")

                for truck_type in truck_types:
                    source_name = f"mf{source_period}_{truck_type}_trips"
                    if source_name not in source[source_period]:
                        raise KeyError(
                            f"Missing FRISM table: {source_period}/{source_name}"
                        )

                    source_data = source[source_period][source_name][:]
                    period_templates = [templates[period] for period in periods]
                    for period, template_table in zip(periods, period_templates):
                        if source_data.ndim != len(template_table.shape):
                            raise ValueError(
                                f"Dimension mismatch for {source_period}/{truck_type} "
                                f"and target period {period}"
                            )
                        if any(
                            source_size > template_size
                            for source_size, template_size in zip(
                                source_data.shape, template_table.shape
                            )
                        ):
                            raise ValueError(
                                f"FRISM table {source_period}/{source_name} is larger "
                                f"than the Soundcast template for {period}; refusing "
                                "to drop trips"
                            )
                        if template_table.dtype != period_templates[0].dtype:
                            raise ValueError(
                                f"Output template dtypes differ for "
                                f"{source_period}/{truck_type}"
                            )

                    shares = [
                        target_period_shares[(period, truck_type)]
                        for period in periods
                    ]
                    allocations = split_aggregate_trips(
                        source_data, shares, period_templates[0].dtype
                    )

                    expected_total = float(np.sum(source_data, dtype=np.float64))
                    allocated_total = 0.0
                    for period, allocation in zip(periods, allocations):
                        period_output_totals[(period, truck_type)] = float(
                            np.sum(allocation, dtype=np.float64)
                        )

                    for period, template_table, allocation in zip(
                        periods, period_templates, allocations
                    ):
                        output_data = np.zeros(
                            template_table.shape, dtype=template_table.dtype
                        )
                        overlap = tuple(
                            slice(0, size) for size in source_data.shape
                        )
                        output_data[overlap] = allocation

                        dataset_options = {}
                        if template_table.compression is not None:
                            dataset_options["compression"] = template_table.compression
                            if template_table.compression_opts is not None:
                                dataset_options["compression_opts"] = (
                                    template_table.compression_opts
                                )
                        if template_table.shuffle:
                            dataset_options["shuffle"] = True
                        if template_table.fletcher32:
                            dataset_options["fletcher32"] = True

                        output_table = output_groups[period].create_dataset(
                            f"mf{period}_{truck_type}_trips",
                            data=output_data,
                            **dataset_options,
                        )
                        output_table.attrs.update(template_table.attrs)
                        allocated_total += float(
                            np.sum(output_data, dtype=np.float64)
                        )

                    if not np.isclose(
                        expected_total, allocated_total, rtol=1e-10, atol=1e-6
                    ):
                        raise ArithmeticError(
                            f"Trip total changed for {source_period}/{truck_type}: "
                            f"source={expected_total}, output={allocated_total}"
                        )

                    aggregate_totals[(source_period, truck_type)] = (
                        expected_total,
                        allocated_total,
                    )
                    daily_source_totals[truck_type] += expected_total
                    daily_output_totals[truck_type] += allocated_total

        for truck_type in truck_types:
            if not np.isclose(
                daily_source_totals[truck_type],
                daily_output_totals[truck_type],
                rtol=1e-10,
                atol=1e-6,
            ):
                raise ArithmeticError(
                    f"Daily trip total changed for {truck_type}: "
                    f"source={daily_source_totals[truck_type]}, "
                    f"output={daily_output_totals[truck_type]}"
                )

        print(f"Reconciliation complete: {output_path}")
        print("\nOutput totals by SoundCast period and vehicle class:")
        print(f"{'Period':<12}{'Vehicle class':<18}{'Trips':>18}")
        for period in target_periods:
            for truck_type in truck_types:
                total = period_output_totals[(period, truck_type)]
                print(f"{period:<12}{truck_type:<18}{total:>18,.6f}")

        print("\nAggregate FRISM totals (source vs output):")
        print(f"{'Source period':<16}{'Vehicle class':<18}{'FRISM trips':>18}{'Output trips':>18}")
        for source_period in dict.fromkeys(target_to_source_period.values()):
            for truck_type in truck_types:
                source_total, output_total = aggregate_totals[
                    (source_period, truck_type)
                ]
                print(
                    f"{source_period:<16}{truck_type:<18}"
                    f"{source_total:>18,.6f}{output_total:>18,.6f}"
                )

        print("\nDaily totals by vehicle class:")
        print(f"{'Vehicle class':<18}{'FRISM trips':>18}{'Output trips':>18}")
        for truck_type in truck_types:
            print(
                f"{truck_type:<18}{daily_source_totals[truck_type]:>18,.6f}"
                f"{daily_output_totals[truck_type]:>18,.6f}"
            )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Split FRISM aggregate trip tables across Soundcast TODs."
    )
    parser.add_argument("--source", type=Path, required=True, help="FRISM input HDF5")
    parser.add_argument("--target", type=Path, required=True, help="Soundcast factor HDF5")
    parser.add_argument("--output", type=Path, required=True, help="New output HDF5 path")
    args = parser.parse_args()

    reconcile_trip_tables(
        args.source,
        args.target,
        args.output,
        TARGET_TO_SOURCE_PERIOD,
        list(TRUCK_TYPES),
        TEMPLATE_TRUCK_TYPE,
    )


if __name__ == "__main__":
    main()
