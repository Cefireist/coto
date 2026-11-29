import argparse
import os
from pathlib import Path

import pandas as pd


RAW_DB_DIR = Path(__file__).resolve().parents[2] / "raw_db"


def get_latest_local_parquet(raw_dir=RAW_DB_DIR):
    """Return the most recently modified Parquet file in the local raw_db directory."""
    parquet_files = sorted(
        raw_dir.glob("*.parquet"),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    if not parquet_files:
        raise FileNotFoundError(f"No Parquet files found in {raw_dir}")
    return parquet_files[0]


def get_b2_storage_options():
    """Build s3fs storage_options from Backblaze B2 environment variables."""
    required = {
        "B2_KEY_ID": os.getenv("B2_KEY_ID"),
        "B2_APPLICATION_KEY": os.getenv("B2_APPLICATION_KEY"),
        "B2_ENDPOINT_URL": os.getenv("B2_ENDPOINT_URL"),
        "B2_BUCKET_NAME": os.getenv("B2_BUCKET_NAME"),
    }
    missing = [name for name, value in required.items() if not value]
    if missing:
        raise RuntimeError(
            "Missing Backblaze B2 environment variables: " + ", ".join(missing)
        )
    return {
        "key": required["B2_KEY_ID"],
        "secret": required["B2_APPLICATION_KEY"],
        "client_kwargs": {"endpoint_url": required["B2_ENDPOINT_URL"]},
    }, required["B2_BUCKET_NAME"]


def load_raw_catalog(file_path=None, b2_key=None):
    """Load a raw Coto catalog Parquet file from local disk or Backblaze B2."""
    if b2_key:
        storage_options, bucket_name = get_b2_storage_options()
        source = f"s3://{bucket_name}/{b2_key.lstrip('/')}"
        return source, pd.read_parquet(source, storage_options=storage_options)

    target_path = Path(file_path) if file_path else get_latest_local_parquet()
    return str(target_path), pd.read_parquet(target_path)


def summarize_catalog(df, source):
    """Print basic health and schema diagnostics for a raw catalog DataFrame."""
    print(f"Source: {source}")
    print(f"Shape: {df.shape[0]} rows x {df.shape[1]} columns")

    if "sku_id" in df.columns:
        print(f"Unique SKUs (sku_id): {df['sku_id'].nunique()}")
    if "_queried_category_id" in df.columns:
        print(f"Unique categories: {df['_queried_category_id'].nunique()}")
    if "_capture_timestamp" in df.columns:
        timestamps = df["_capture_timestamp"].dropna().unique().tolist()
        print(f"Capture timestamps: {timestamps}")

    schema_summary = pd.DataFrame({
        "dtype": df.dtypes.astype(str),
        "non_null": df.notna().sum(),
        "nulls": df.isna().sum(),
    })
    print("\n=== SCHEMA SUMMARY ===")
    print(schema_summary.to_string())

    print("\n=== SAMPLE ROWS (HEAD 5) ===")
    print(df.head(5).to_string())


def main():
    parser = argparse.ArgumentParser(
        description="Read and inspect a raw Coto catalog Parquet file."
    )
    parser.add_argument(
        "--file",
        help="Path to a local Parquet file (defaults to the latest file in raw_db/).",
    )
    parser.add_argument(
        "--b2-key",
        help="Object key in Backblaze B2 (e.g. raw_db/coto_raw_catalog_....parquet).",
    )
    args = parser.parse_args()

    source, catalog_df = load_raw_catalog(file_path=args.file, b2_key=args.b2_key)
    summarize_catalog(catalog_df, source)


if __name__ == "__main__":
    main()
