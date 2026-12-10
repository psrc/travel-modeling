# Standalone FRISM trip reconciliation

This folder contains a standalone copy of the FRISM-to-SoundCast trip-table
reconciliation script. It only requires Python, NumPy, and h5py; it does not
import SoundCast modules.

## Setup

From this directory, create and populate a virtual environment:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
```

In VS Code, select `.venv` as the Python interpreter and run the
`Reconcile FRISM trip tables` launch configuration. Its arguments contain only
the source, target, and output HDF5 paths.

The period mapping, source vehicle classes, and SoundCast template class are
configured near the top of `reconcile_frism_trip_tables.py`. Edit those
constants if the HDF5 inputs change. The output path must not already exist;
choose a new filename for each run.

## Run from a terminal

```powershell
.\.venv\Scripts\python .\reconcile_frism_trip_tables.py `
  --source "<FRISM input .h5>" `
  --target "<SoundCast factor .h5>" `
  --output "<new reconciled output .h5>"
```

## Tests

```powershell
.\.venv\Scripts\python -m unittest discover -s tests -v
```
